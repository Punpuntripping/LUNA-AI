#!/usr/bin/env python3
"""One-off email broadcast to Rayhan users. First campaign: ``app_launch``.

SAFE BY DEFAULT. With no mode flag this is a DRY RUN: it reads the audience from
prod in a READ-ONLY transaction, prints the counts per exclusion reason and three
MASKED samples, writes a rendered preview OUTSIDE the repo, and sends nothing.

Modes (pick one; --dry-run is the default)
  --dry-run                   counts + masked samples + preview files. No SMTP at all.
  --test-to EMAIL             ONE copy to EMAIL. No DB read, no sent-log entry.
  --send --expect-count N     the whole audience. Aborts before the first message
                              when the live audience size is not exactly N.

Audience (--audience)
  consented     (default) ``users.marketing_opt_in AND marketing_consent_at IS NOT
                NULL`` -- the "Stream B" rule written into migration 167: only a
                recorded, affirmative decision counts as consent to promotional mail
                (PDPL Art. 25). A TRUE without a timestamp is the pre-167 column
                default, not a decision.
  not-declined  everyone EXCEPT users who decided "no" (opt_in false WITH a recorded
                decision: unticked at signup, Settings toggle off, unsubscribe link).
                Adds the never-asked Google sign-ups and the pre-167 default-TRUE rows.
  An explicit "no" is never mailed, in either audience.

Always excluded: auth.users.deleted_at set / email not confirmed / anonymous (SQL),
users.deletion_requested_at set (account deletion in its grace window -- public.users
has no deleted_at), currently banned users, the --exclude list, duplicate emails.

Transport: the receipt mailbox (shared/config.py RECEIPTS_SMTP_*), same connect ->
STARTTLS -> login recipe as backend/app/services/receipt_service.py (mirrored, not
imported: those helpers need the full backend Settings). One connection, NOOP-checked
before every message and reopened when the server dropped it. Throttled
(--per-minute), capped per run (--max-sends: the Workspace mailbox allows ~2,000
messages/day and receipts share it), stops after 5 consecutive SMTP errors.

Resumable + idempotent: every recipient gets an "attempt" line, then "sent" or
"failed", in the JSONL --log (must be outside any git tree). A rerun skips "sent",
retries "failed", and SKIPS an "attempt" with no outcome (the run died mid-message, it
may have gone out) unless --resend-uncertain. A lock file next to the log blocks two
concurrent runs.

Secrets: SUPABASE_DB_URL and RECEIPTS_SMTP_PASSWORD come from the environment or
--env-file and are never printed. --test-to/--send prompt for the password (hidden)
when it is not set and a terminal is attached.

Python 3.11+, stdlib + psycopg (DB) + pydantic-settings (shared.config defaults).
"""
from __future__ import annotations

import argparse
import email.policy
import getpass
import json
import os
import re
import smtplib
import ssl
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
TEMPLATES_DIR = HERE / "templates"

# ─────────────────────────────────────────────────────────────── constants
DEFAULT_CAMPAIGN = "app_launch"
DEFAULT_EXCLUDES: tuple[str, ...] = (
    "@rayhanai.com",               # staff, test and reviewer aliases
    "@luna-legal.dev",             # old test accounts
    "@luna.ai",                    # old test accounts
    "monogataribreak@gmail.com",   # Google Play store-review login
)
FROM_DISPLAY = "ريحان"
REPLY_TO = "support@rayhanai.com"
LIST_UNSUBSCRIBE = "<mailto:support@rayhanai.com?subject=unsubscribe>"
SENDER_DOMAIN = "rayhanai.com"
PREVIEW_TO = "preview@example.invalid"

MAX_CONSECUTIVE_ERRORS = 5
DEFAULT_PER_MINUTE = 20.0
MAX_PER_MINUTE = 120.0
DEFAULT_MAX_SENDS = 1500
SMTP_TIMEOUT_S = 30.0
PROGRESS_EVERY = 10

AUDIENCES = ("consented", "not-declined")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_COUNT_MISMATCH = 3
EXIT_STOPPED = 4
EXIT_INTERRUPTED = 130

# Exclusion reasons. A row is counted under the FIRST reason that applies, in this order.
R_DELETION = "deletion_requested"
R_BANNED = "banned"
R_EXCLUDED = "excluded_address"
R_DECLINED = "marketing_declined"
R_NEVER_ASKED = "marketing_never_asked"
R_DEFAULT_ONLY = "marketing_default_only"
R_INVALID = "invalid_email"
R_DUPLICATE = "duplicate_email"
REASON_ORDER = (R_DELETION, R_BANNED, R_EXCLUDED, R_DECLINED, R_NEVER_ASKED,
                R_DEFAULT_ONLY, R_INVALID, R_DUPLICATE)
REASON_HELP = {
    R_DELETION: "account deletion requested (users.deletion_requested_at)",
    R_BANNED: "banned in Supabase Auth (banned_until in the future)",
    R_EXCLUDED: "matches the --exclude list",
    R_DECLINED: "decided NO to marketing email -- never mailed in any audience",
    R_NEVER_ASKED: "opt-in false, no decision on record (Google sign-ups since mig. 167)",
    R_DEFAULT_ONLY: "opt-in true only by the pre-167 column default, never decided",
    R_INVALID: "missing or malformed email address",
    R_DUPLICATE: "same email (lower-cased) as an earlier account",
}

CAMPAIGN_RE = re.compile(r"^[a-z0-9_]+$")
EMAIL_RE = re.compile(r"^[^\s@<>,;:\"()\[\]\\]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")
DOMAIN_ENTRY_RE = re.compile(r"^@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")

# The audience. Base filter in SQL (live, confirmed, non-anonymous auth users that
# have a public.users row); every exclusion that is counted happens in Python.
RECIPIENTS_SQL = """
SELECT pu.user_id::text,
       a.email,
       pu.deletion_requested_at IS NOT NULL,
       COALESCE(a.banned_until > now(), false),
       pu.marketing_opt_in,
       pu.marketing_consent_at IS NOT NULL,
       pu.marketing_consent_src
FROM auth.users a
JOIN public.users pu ON pu.auth_id = a.id
WHERE a.deleted_at IS NULL
  AND a.email_confirmed_at IS NOT NULL
  AND COALESCE(a.is_anonymous, false) = false
ORDER BY a.created_at, a.id
"""


class BroadcastError(RuntimeError):
    """A clean, operator-facing failure (printed without a traceback)."""


def setup_stdout() -> None:
    """Arabic is printed; the Windows console defaults to cp1252."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ─────────────────────────────────────────────────────────────── env (secrets never printed)
_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _ENV_LINE.match(line)
        if not m:
            continue
        key, val = m.group(1), m.group(2)
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        out[key] = val
    return out


class Env:
    """os.environ first, then the --env-file values."""

    def __init__(self, file_values: Mapping[str, str] | None = None,
                 environ: Mapping[str, str] | None = None) -> None:
        self._file = dict(file_values or {})
        self._environ = os.environ if environ is None else environ

    def get(self, name: str) -> str | None:
        for source in (self._environ, self._file):
            value = (source.get(name) or "").strip()
            if value:
                return value
        return None


# ─────────────────────────────────────────────────────────────── smtp config
@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    user: str
    password: str = field(repr=False)


def smtp_defaults() -> dict[str, Any]:
    """Defaults straight from shared/config.py, so this tool cannot drift from receipts."""
    if str(REPO) not in sys.path:
        sys.path.append(str(REPO))
    from shared.config import Settings  # noqa: PLC0415 -- pydantic only, no app wiring

    fields = Settings.model_fields
    return {k: fields[k].default for k in ("RECEIPTS_SMTP_HOST", "RECEIPTS_SMTP_PORT", "RECEIPTS_SMTP_USER")}


def smtp_identity(env: Env) -> tuple[str, int, str]:
    d = smtp_defaults()
    host = env.get("RECEIPTS_SMTP_HOST") or d["RECEIPTS_SMTP_HOST"]
    port = int(env.get("RECEIPTS_SMTP_PORT") or d["RECEIPTS_SMTP_PORT"])
    user = (env.get("RECEIPTS_SMTP_USER") or d["RECEIPTS_SMTP_USER"]).strip()
    if normalize_email(user) is None or not user.lower().endswith("@" + SENDER_DOMAIN):
        raise BroadcastError(
            f"RECEIPTS_SMTP_USER must be a mailbox on {SENDER_DOMAIN} (From: and DKIM/DMARC "
            f"alignment depend on it); got {user!r}")
    return host, port, user


def load_smtp_config(env: Env, *, prompt: bool) -> SmtpConfig:
    host, port, user = smtp_identity(env)
    password = env.get("RECEIPTS_SMTP_PASSWORD")
    if not password and prompt and sys.stdin.isatty():
        password = getpass.getpass("RECEIPTS_SMTP_PASSWORD (input hidden): ").strip()
    if not password:
        raise BroadcastError(
            "RECEIPTS_SMTP_PASSWORD is not set. Export it in this shell (the value lives in "
            "Railway, luna-backend variables) or run from a terminal to be prompted.")
    return SmtpConfig(host=host, port=port, user=user, password=password)


# ─────────────────────────────────────────────────────────────── recipients
@dataclass(frozen=True)
class Row:
    """One auth.users row joined to public.users (see RECIPIENTS_SQL for column order)."""
    user_id: str
    email: str | None
    deletion_requested: bool = False
    banned: bool = False
    marketing_opt_in: bool = False
    consent_recorded: bool = False
    consent_src: str | None = None

    @property
    def declined(self) -> bool:
        """An explicit, recorded "no": signup box unticked, Settings off, unsubscribe link."""
        return (not self.marketing_opt_in) and self.consent_recorded


@dataclass(frozen=True)
class Recipient:
    user_id: str
    email: str


@dataclass
class Selection:
    audience: str
    total_rows: int
    recipients: list[Recipient]
    reasons: Counter = field(default_factory=Counter)
    excluded_by_entry: Counter = field(default_factory=Counter)
    declined_by_src: Counter = field(default_factory=Counter)

    @property
    def count(self) -> int:
        return len(self.recipients)


def normalize_email(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    e = raw.strip().lower()
    if not e or len(e) > 254 or not e.isascii() or not EMAIL_RE.match(e):
        return None
    return e


def split_csv(value: str | None) -> list[str]:
    return [p for p in (value or "").split(",") if p.strip()]


def parse_excludes(entries: Iterable[str]) -> tuple[str, ...]:
    """'@domain' (that domain and its subdomains) or an exact address; lower-cased, deduped."""
    out: list[str] = []
    for raw in entries:
        e = raw.strip().lower()
        if not e:
            continue
        if e.startswith("@"):
            if not DOMAIN_ENTRY_RE.match(e):
                raise BroadcastError(f"bad --exclude entry {raw!r}: use @domain.tld or a full address")
        elif normalize_email(e) is None:
            raise BroadcastError(f"bad --exclude entry {raw!r}: use @domain.tld or a full address")
        if e not in out:
            out.append(e)
    return tuple(out)


def match_exclude(email: str, excludes: Sequence[str]) -> str | None:
    domain = email.rpartition("@")[2]
    for entry in excludes:
        if entry.startswith("@"):
            d = entry[1:]
            if domain == d or domain.endswith("." + d):
                return entry
        elif email == entry:
            return entry
    return None


def row_reason(row: Row, email: str, audience: str,
               excludes: Sequence[str]) -> tuple[str | None, str | None]:
    """(reason, detail) for one row; (None, None) = eligible."""
    if row.deletion_requested:
        return R_DELETION, None
    if row.banned:
        return R_BANNED, None
    entry = match_exclude(email, excludes)
    if entry:
        return R_EXCLUDED, entry
    if row.declined:
        return R_DECLINED, row.consent_src or "unknown"
    if audience == "consented":
        if not row.marketing_opt_in:
            return R_NEVER_ASKED, None
        if not row.consent_recorded:
            return R_DEFAULT_ONLY, None
    return None, None


def select_recipients(rows: Iterable[Row], *, audience: str,
                      excludes: Sequence[str]) -> Selection:
    """Filter + dedupe. Invariant: count + sum(reasons) == total_rows.

    Dedupe is per lower-cased email: the address is mailed once if ANY of its accounts
    is eligible and NONE of them declined (a "no" on one account is the person's "no").
    """
    if audience not in AUDIENCES:
        raise BroadcastError(f"unknown audience {audience!r}")
    sel = Selection(audience=audience, total_rows=0, recipients=[])
    groups: dict[str, list[tuple[Row, str | None, str | None]]] = {}
    for row in rows:
        sel.total_rows += 1
        email = normalize_email(row.email)
        if email is None:
            sel.reasons[R_INVALID] += 1
            continue
        reason, detail = row_reason(row, email, audience, excludes)
        groups.setdefault(email, []).append((row, reason, detail))

    for email, members in groups.items():
        if len(members) > 1:
            sel.reasons[R_DUPLICATE] += len(members) - 1
        eligible = next((m for m in members if m[1] is None), None)
        declined = next((m for m in members if m[0].declined), None)
        if eligible is not None and declined is None:
            sel.recipients.append(Recipient(user_id=eligible[0].user_id, email=email))
            continue
        if eligible is not None and declined is not None:
            reason, detail = R_DECLINED, declined[0].consent_src or "unknown"
        else:
            _, reason, detail = members[0]
        assert reason is not None
        sel.reasons[reason] += 1
        if reason == R_EXCLUDED:
            sel.excluded_by_entry[detail] += 1
        elif reason == R_DECLINED:
            sel.declined_by_src[detail] += 1
    return sel


def mask_email(email: str) -> str:
    """'abcdef@gmail.com' -> 'ab***@gmail.com' (one char kept for short local parts)."""
    local, _, domain = email.rpartition("@")
    keep = 2 if len(local) >= 4 else 1
    return f"{local[:keep]}***@{domain}"


def sample_indices(n: int) -> list[int]:
    """First, middle, last -- deterministic, spread over the send order."""
    return sorted({0, n // 2, n - 1}) if n > 0 else []


def fetch_rows_from_db(env: Env) -> list[Row]:
    """Read-only query of prod. The URL is never printed; errors show the class only."""
    url = env.get("SUPABASE_DB_URL")
    if not url:
        raise BroadcastError("SUPABASE_DB_URL is not set (environment or --env-file)")
    try:
        import psycopg  # noqa: PLC0415
    except ImportError:
        raise BroadcastError("psycopg is not installed: pip install 'psycopg[binary]'") from None
    try:
        conn = psycopg.connect(url, connect_timeout=15)
    except Exception as exc:
        raise BroadcastError(f"DB connection failed: {type(exc).__name__}") from None
    try:
        # The Supabase session pooler ignores startup options, so read-only is set
        # per transaction and verified before the query runs.
        conn.read_only = True
        with conn.cursor() as cur:
            cur.execute("SHOW transaction_read_only")
            if cur.fetchone()[0] != "on":
                raise BroadcastError("refusing to continue: the DB transaction is not read-only")
            cur.execute(RECIPIENTS_SQL)
            rows = [Row(*r) for r in cur.fetchall()]
        conn.rollback()
        return rows
    except BroadcastError:
        raise
    except Exception as exc:
        raise BroadcastError(f"DB query failed: {type(exc).__name__}") from None
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────── template
@dataclass(frozen=True)
class Template:
    campaign: str
    subject: str
    text: str
    html: str
    directory: Path


class _HtmlScan(HTMLParser):
    """Visible text + link/image targets (comments, incl. Outlook conditionals, skipped)."""

    _SKIP = {"head", "title", "style", "script"}
    _BLOCK = {"p", "div", "td", "tr", "br", "table"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hrefs: list[str] = []
        self.srcs: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: (v or "") for k, v in attrs}
        if tag in self._SKIP:
            self._skip += 1
        if tag in self._BLOCK:
            self.parts.append("\n")
        if tag == "a" and a.get("href"):
            self.hrefs.append(a["href"])
        if tag == "img":
            self.srcs.append(a.get("src", ""))

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        if tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _norm(text: str) -> str:
    text = text.replace("‌", "").replace(" ", " ")
    return re.sub(r"\s+", " ", text).strip()


def html_visible_text(html: str) -> str:
    """The text a reader sees (tags, comments and <head> dropped), whitespace collapsed."""
    scan = _HtmlScan()
    scan.feed(html)
    scan.close()
    return _norm("".join(scan.parts))


_FORBIDDEN_HTML = re.compile(r"<\s*(script|style|link|iframe|form|object|embed)\b|@import|javascript:", re.I)


def lint_template(tpl: Template) -> tuple[list[str], list[str]]:
    """(errors, warnings). Errors block every mode; warnings are printed."""
    errors: list[str] = []
    warnings: list[str] = []
    h = tpl.html
    html_tag = re.search(r"<html\b[^>]*>", h, re.I)
    if not html_tag or 'dir="rtl"' not in html_tag.group(0) or 'lang="ar"' not in html_tag.group(0):
        errors.append('body.html: <html> must carry dir="rtl" and lang="ar"')
    m = _FORBIDDEN_HTML.search(h)
    if m:
        errors.append(f"body.html: not allowed in email HTML: {m.group(0)!r} (inline styles only)")
    scan = _HtmlScan()
    scan.feed(h)
    scan.close()
    for src in scan.srcs:
        if not src.startswith("https://"):
            errors.append(f"body.html: image src must be an absolute https URL: {src!r}")
        elif src.lower().split("?")[0].endswith(".svg"):
            errors.append(f"body.html: SVG images do not render in Gmail: {src!r}")
    for href in scan.hrefs:
        if not href.startswith(("https://", "mailto:")):
            errors.append(f"body.html: link must be https:// or mailto: {href!r}")
    page = _norm("".join(scan.parts))
    for line in tpl.text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith(("http://", "https://")):
            if s not in scan.hrefs:
                warnings.append(f"body.txt link is not a link in body.html: {s}")
        elif _norm(s) not in page:
            warnings.append(f"body.txt line not found in body.html: {s}")
    size = len(h.encode("utf-8"))
    if size > 90_000:
        warnings.append(f"body.html is {size} bytes; Gmail clips messages over ~102 KB")
    return errors, warnings


def load_template(campaign: str, base: Path = TEMPLATES_DIR) -> Template:
    if not CAMPAIGN_RE.match(campaign):
        raise BroadcastError(f"campaign must match {CAMPAIGN_RE.pattern}: {campaign!r}")
    d = base / campaign
    if not d.is_dir():
        raise BroadcastError(f"template folder not found: {d}")

    def read(name: str) -> str:
        p = d / name
        if not p.is_file():
            raise BroadcastError(f"missing template file: {p}")
        return p.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")

    subject = read("subject.txt").strip()
    if not subject or "\n" in subject:
        raise BroadcastError("subject.txt must hold exactly one non-empty line")
    tpl = Template(campaign=campaign, subject=subject, text=read("body.txt").strip("\n") + "\n",
                   html=read("body.html"), directory=d)
    errors, _ = lint_template(tpl)
    if errors:
        raise BroadcastError("template problems:\n  " + "\n  ".join(errors))
    return tpl


# ─────────────────────────────────────────────────────────────── message
def build_message(tpl: Template, *, to: str, from_user: str) -> EmailMessage:
    """multipart/alternative (text + HTML), UTF-8, RFC 2047 From name and Subject."""
    local, _, domain = from_user.partition("@")
    msg = EmailMessage()
    msg["From"] = Address(display_name=FROM_DISPLAY, username=local, domain=domain)
    msg["To"] = to
    msg["Reply-To"] = REPLY_TO
    msg["Subject"] = tpl.subject
    msg["Date"] = formatdate(usegmt=True)
    msg["Message-ID"] = make_msgid(domain=SENDER_DOMAIN)
    msg["List-Unsubscribe"] = LIST_UNSUBSCRIBE
    # base64 explicitly: never 8bit (no 8BITMIME negotiation needed), and far smaller
    # than quoted-printable for Arabic.
    msg.set_content(tpl.text, subtype="plain", charset="utf-8", cte="base64")
    msg.add_alternative(tpl.html, subtype="html", charset="utf-8", cte="base64")
    # AFTER add_alternative: turning the message multipart moves every Content-* header
    # into the first sub-part, which would take Content-Language off the top level.
    msg["Content-Language"] = "ar"
    return msg


# ─────────────────────────────────────────────────────────────── sent-log + lock
@dataclass
class LogState:
    sent: set[str] = field(default_factory=set)
    failed: set[str] = field(default_factory=set)
    uncertain: set[str] = field(default_factory=set)
    unreadable_lines: int = 0


def read_log(path: Path, campaign: str) -> LogState:
    """Latest status per email for this campaign; "sent" is final."""
    state = LogState()
    if not path.exists():
        return state
    status: dict[str, str] = {}
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                state.unreadable_lines += 1   # e.g. a line cut short by a crash
                continue
            if not isinstance(rec, dict) or rec.get("campaign") != campaign:
                continue
            em = normalize_email(rec.get("email"))
            st = rec.get("status")
            if em is None or st not in ("attempt", "sent", "failed"):
                state.unreadable_lines += 1
                continue
            if status.get(em) != "sent":
                status[em] = st
    for em, st in status.items():
        {"sent": state.sent, "failed": state.failed, "attempt": state.uncertain}[st].add(em)
    return state


class SentLog:
    """Append-only JSONL; every line is flushed and fsynced before the next step."""

    def __init__(self, path: Path, campaign: str) -> None:
        self.path = path
        self.campaign = campaign
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = path.open("a", encoding="utf-8")

    def write(self, status: str, recipient: Recipient, **extra: Any) -> None:
        rec = {"ts": now_iso(), "campaign": self.campaign, "status": status,
               "email": recipient.email, "user_id": recipient.user_id, **extra}
        self._fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self._fh.flush()
        os.fsync(self._fh.fileno())

    def close(self) -> None:
        self._fh.close()


class RunLock:
    def __init__(self, log_path: Path) -> None:
        self.path = log_path.with_name(log_path.name + ".lock")

    def __enter__(self) -> "RunLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise BroadcastError(
                f"lock file exists: {self.path}\n  Another run may be sending. If none is "
                "(e.g. the last run crashed), delete that file and rerun.") from None
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"pid={os.getpid()} started={now_iso()}\n")
        return self

    def __exit__(self, *exc: Any) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def assert_outside_repo(path: Path, what: str) -> Path:
    """Logs and previews hold addresses / copies of the mail: never inside a git tree."""
    p = path.expanduser().resolve()
    for parent in (p, *p.parents):
        if parent == REPO or (parent / ".git").exists():
            raise BroadcastError(f"{what} must be outside any git working tree, got {p}")
    return p


def default_log_path(campaign: str) -> Path:
    return Path.home() / "rayhan_broadcast" / f"{campaign}.sent.jsonl"


def default_out_dir(campaign: str) -> Path:
    return Path(tempfile.gettempdir()) / "rayhan_broadcast" / campaign


# ─────────────────────────────────────────────────────────────── throttle + transport
def send_interval(per_minute: float) -> float:
    if not (0 < per_minute <= MAX_PER_MINUTE):
        raise BroadcastError(f"--per-minute must be in (0, {MAX_PER_MINUTE:g}]")
    return 60.0 / per_minute


def eta_seconds(n: int, per_minute: float) -> float:
    """The first message goes immediately, each later one waits one interval."""
    return max(0, n - 1) * send_interval(per_minute)


class Throttle:
    """At most one send per interval; the first call never waits."""

    def __init__(self, per_minute: float, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.interval = send_interval(per_minute)
        self._clock = clock
        self._sleep = sleep
        self._next: float | None = None

    def wait(self) -> float:
        now = self._clock()
        delay = 0.0
        if self._next is not None and now < self._next:
            delay = self._next - now
            self._sleep(delay)
        self._next = now + delay + self.interval
        return delay


def _quietly_close(smtp: Any) -> None:
    try:
        smtp.quit()
    except Exception:
        try:
            smtp.close()
        except Exception:
            pass


class SmtpSender:
    """One reused connection. NOOP-probed before each message and reopened if dropped.

    A message whose send raised is NOT retried here (it might have been accepted);
    it is logged "failed" and a rerun retries it.
    """

    def __init__(self, cfg: SmtpConfig, factory: Callable[..., Any] | None = None,
                 timeout: float = SMTP_TIMEOUT_S) -> None:
        self._cfg = cfg
        self._factory = factory or smtplib.SMTP
        self._timeout = timeout
        self._smtp: Any = None
        self.connects = 0

    def _connect(self) -> None:
        smtp = self._factory(self._cfg.host, self._cfg.port, timeout=self._timeout)
        try:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(self._cfg.user, self._cfg.password)
        except BaseException:
            _quietly_close(smtp)
            raise
        self._smtp = smtp
        self.connects += 1

    def _alive(self) -> bool:
        if self._smtp is None:
            return False
        try:
            return self._smtp.noop()[0] == 250
        except (smtplib.SMTPException, OSError):
            return False

    def send(self, msg: EmailMessage, to: str) -> None:
        if not self._alive():
            self.close()
            self._connect()
        try:
            refused = self._smtp.send_message(msg, from_addr=self._cfg.user, to_addrs=[to])
        except BaseException:
            self.close()
            raise
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)

    def close(self) -> None:
        if self._smtp is not None:
            _quietly_close(self._smtp)
            self._smtp = None


@dataclass
class SendResult:
    sent: int = 0
    failed: int = 0
    stopped: str | None = None   # None | "max_sends" | "errors" | "auth"


def run_send_loop(pending: Sequence[Recipient], tpl: Template, sender: SmtpSender,
                  log: SentLog, throttle: Throttle, *, from_user: str,
                  max_sends: int) -> SendResult:
    res = SendResult()
    consecutive = 0
    total = len(pending)
    for i, r in enumerate(pending, start=1):
        if res.sent >= max_sends:
            res.stopped = "max_sends"
            break
        throttle.wait()
        msg = build_message(tpl, to=r.email, from_user=from_user)
        log.write("attempt", r, message_id=msg["Message-ID"])
        try:
            sender.send(msg, r.email)
        except smtplib.SMTPAuthenticationError as exc:
            log.write("failed", r, error=type(exc).__name__)
            res.failed += 1
            res.stopped = "auth"
            print(f"  [{i}/{total}] FAIL {mask_email(r.email)}  {type(exc).__name__} -- stopping")
            break
        except Exception as exc:  # noqa: BLE001 -- every SMTP/socket failure is per-recipient
            log.write("failed", r, error=type(exc).__name__)
            res.failed += 1
            consecutive += 1
            print(f"  [{i}/{total}] FAIL {mask_email(r.email)}  {type(exc).__name__}")
            if consecutive >= MAX_CONSECUTIVE_ERRORS:
                res.stopped = "errors"
                print(f"  {MAX_CONSECUTIVE_ERRORS} consecutive SMTP errors -- stopping")
                break
            continue
        log.write("sent", r, message_id=msg["Message-ID"])
        res.sent += 1
        consecutive = 0
        if res.sent % PROGRESS_EVERY == 0 or i == total:
            print(f"  [{i}/{total}] sent {res.sent}, failed {res.failed}")
    return res


# ─────────────────────────────────────────────────────────────── commands
@dataclass
class Deps:
    """Seams for tests: no DB, no SMTP, no real clock."""
    fetch_rows: Callable[[Env], list[Row]] | None = None
    smtp_factory: Callable[..., Any] | None = None
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    environ: Mapping[str, str] | None = None


def _excludes(args: argparse.Namespace) -> tuple[str, ...]:
    return parse_excludes([*split_csv(args.exclude), *split_csv(args.also_exclude)])


def _env(args: argparse.Namespace, deps: Deps) -> Env:
    path = args.env_file
    if path is None and (REPO / ".env").is_file():
        path = REPO / ".env"
    if path is not None and not Path(path).is_file():
        raise BroadcastError(f"--env-file not found: {path}")
    return Env(read_env_file(Path(path)) if path else {}, environ=deps.environ)


def _print_selection(sel: Selection, excludes: Sequence[str], other: Selection | None) -> None:
    print(f"Base: live, confirmed auth.users joined to public.users ... {sel.total_rows}")
    print("Excluded (each row under its FIRST matching reason):")
    for reason in REASON_ORDER:
        n = sel.reasons.get(reason, 0)
        detail = ""
        if reason == R_EXCLUDED and sel.excluded_by_entry:
            detail = "  [" + " · ".join(f"{e} {c}" for e, c in sel.excluded_by_entry.most_common()) + "]"
        if reason == R_DECLINED and sel.declined_by_src:
            detail = "  [" + " · ".join(f"{s} {c}" for s, c in sel.declined_by_src.most_common()) + "]"
        print(f"  {reason:<24}{n:>6}   {REASON_HELP[reason]}{detail}")
    print(f"AUDIENCE ({sel.audience}) ... {sel.count}")
    assert sel.count + sum(sel.reasons.values()) == sel.total_rows
    if other is not None:
        print(f"  for comparison: --audience {other.audience} would be {other.count}")
    print(f"Exclude list: {', '.join(excludes) or '(none)'}")


def _select(args: argparse.Namespace, deps: Deps, env: Env) -> tuple[Selection, Selection, tuple[str, ...]]:
    excludes = _excludes(args)
    rows = (deps.fetch_rows or fetch_rows_from_db)(env)
    sel = select_recipients(rows, audience=args.audience, excludes=excludes)
    other_aud = next(a for a in AUDIENCES if a != args.audience)
    other = select_recipients(rows, audience=other_aud, excludes=excludes)
    return sel, other, excludes


def _pending(sel: Selection, state: LogState, resend_uncertain: bool) -> list[Recipient]:
    return [r for r in sel.recipients
            if r.email not in state.sent and (resend_uncertain or r.email not in state.uncertain)]


def _print_log_state(log_path: Path, sel: Selection, state: LogState, pending: list[Recipient]) -> None:
    emails = {r.email for r in sel.recipients}
    exists = "" if log_path.exists() else "  (not created yet)"
    print(f"Sent-log: {log_path}{exists}")
    print(f"  in this audience: already sent {len(state.sent & emails)} · "
          f"uncertain {len(state.uncertain & emails)} · failed earlier {len(state.failed & emails)} "
          f"-> pending {len(pending)}")
    if state.unreadable_lines:
        print(f"  WARNING: {state.unreadable_lines} unreadable log line(s) ignored")


def write_preview(out_dir: Path, tpl: Template, from_user: str, summary: dict[str, Any]) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "preview.html": tpl.html,
        "body.txt": tpl.text,
        "subject.txt": tpl.subject + "\n",
        "summary.json": json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
    }
    written = []
    for name, content in files.items():
        p = out_dir / name
        p.write_text(content, encoding="utf-8")
        written.append(p)
    eml = out_dir / "message.eml"
    eml.write_bytes(build_message(tpl, to=PREVIEW_TO, from_user=from_user).as_bytes(policy=email.policy.SMTP))
    written.append(eml)
    return written


def cmd_dry_run(args: argparse.Namespace, deps: Deps) -> int:
    tpl = load_template(args.campaign, args.templates_dir)
    out_dir = assert_outside_repo(args.out or default_out_dir(args.campaign), "--out")
    log_path = assert_outside_repo(args.log or default_log_path(args.campaign), "--log")
    env = _env(args, deps)
    _, _, from_user = smtp_identity(env)
    print("== Rayhan broadcast -- DRY RUN (nothing is sent, no SMTP connection) ==")
    print(f"campaign {tpl.campaign} · subject: {tpl.subject}")
    print(f"From: {FROM_DISPLAY} <{from_user}> · Reply-To: {REPLY_TO}")
    _, warnings = lint_template(tpl)
    for w in warnings:
        print(f"  TEMPLATE WARNING: {w}")
    sel, other, excludes = _select(args, deps, env)
    print()
    _print_selection(sel, excludes, other)
    state = read_log(log_path, tpl.campaign)
    pending = _pending(sel, state, args.resend_uncertain)
    _print_log_state(log_path, sel, state, pending)
    samples = [mask_email(sel.recipients[i].email) for i in sample_indices(sel.count)]
    print(f"Samples (masked): {', '.join(samples) or '(none)'}")
    eta = eta_seconds(min(len(pending), args.max_sends), args.per_minute)
    print(f"Pace: {args.per_minute:g}/min -> ~{eta / 60:.1f} min for {min(len(pending), args.max_sends)} "
          f"message(s); per-run cap --max-sends {args.max_sends}")
    if args.expect_count is not None:
        verdict = "MATCHES" if args.expect_count == sel.count else "DOES NOT MATCH"
        print(f"--expect-count {args.expect_count} {verdict} the live audience ({sel.count})")
    summary = {
        "generated_at": now_iso(), "campaign": tpl.campaign, "audience": sel.audience,
        "base_rows": sel.total_rows, "recipients": sel.count,
        "excluded": {r: sel.reasons.get(r, 0) for r in REASON_ORDER},
        "excluded_by_entry": dict(sel.excluded_by_entry),
        "declined_by_src": dict(sel.declined_by_src),
        "other_audience": {other.audience: other.count},
        "pending": len(pending), "samples_masked": samples,
    }
    files = write_preview(out_dir, tpl, from_user, summary)
    print(f"\nPreview written to {out_dir}")
    for p in files:
        print(f"  {p.name}")
    print("\nNext (not run by the dry run):")
    print("  one test copy: python scripts/email/broadcast.py --test-to YOU@rayhanai.com")
    print(f"  full send:     python scripts/email/broadcast.py --send --audience {sel.audience} "
          f"--expect-count {sel.count}")
    return EXIT_OK


def cmd_test_to(args: argparse.Namespace, deps: Deps) -> int:
    to = normalize_email(args.test_to)
    if to is None:
        raise BroadcastError("--test-to is not a valid email address")
    tpl = load_template(args.campaign, args.templates_dir)
    cfg = load_smtp_config(_env(args, deps), prompt=True)
    msg = build_message(tpl, to=to, from_user=cfg.user)
    print(f"Sending ONE test copy of '{tpl.campaign}' to {mask_email(to)} "
          f"via {cfg.host}:{cfg.port} as {cfg.user} (no sent-log entry)")
    sender = SmtpSender(cfg, deps.smtp_factory)
    try:
        sender.send(msg, to)
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: {type(exc).__name__}")
        return EXIT_ERROR
    finally:
        sender.close()
    print(f"sent. Message-ID {msg['Message-ID']}")
    return EXIT_OK


def cmd_send(args: argparse.Namespace, deps: Deps) -> int:
    tpl = load_template(args.campaign, args.templates_dir)
    log_path = assert_outside_repo(args.log or default_log_path(args.campaign), "--log")
    env = _env(args, deps)
    print("== Rayhan broadcast -- SEND ==")
    print(f"campaign {tpl.campaign} · subject: {tpl.subject}")
    sel, other, excludes = _select(args, deps, env)
    _print_selection(sel, excludes, other)
    if sel.count != args.expect_count:
        print(f"\nABORT: the live audience is {sel.count}, --expect-count is {args.expect_count}. "
              "Nothing was sent. Rerun the dry run and check the numbers.")
        return EXIT_COUNT_MISMATCH
    cfg = load_smtp_config(env, prompt=True)
    with RunLock(log_path):
        state = read_log(log_path, tpl.campaign)
        pending = _pending(sel, state, args.resend_uncertain)
        _print_log_state(log_path, sel, state, pending)
        if not pending:
            print("Nothing to send: everyone in the audience is already logged (sent or uncertain).")
            return EXIT_OK
        batch = min(len(pending), args.max_sends)
        print(f"Sending {batch} message(s) as {FROM_DISPLAY} <{cfg.user}> via {cfg.host}:{cfg.port}, "
              f"{args.per_minute:g}/min (~{eta_seconds(batch, args.per_minute) / 60:.1f} min). Ctrl-C stops.")
        log = SentLog(log_path, tpl.campaign)
        sender = SmtpSender(cfg, deps.smtp_factory)
        throttle = Throttle(args.per_minute, clock=deps.clock, sleep=deps.sleep)
        try:
            res = run_send_loop(pending, tpl, sender, log, throttle,
                                from_user=cfg.user, max_sends=args.max_sends)
        except KeyboardInterrupt:
            print("\nInterrupted. A message in flight is logged as 'attempt' (uncertain) and is "
                  "skipped on rerun unless --resend-uncertain.")
            return EXIT_INTERRUPTED
        finally:
            sender.close()
            log.close()
    print(f"\nDone: sent {res.sent}, failed {res.failed}, SMTP connections {sender.connects}.")
    if res.stopped == "max_sends":
        print(f"Stopped at --max-sends {args.max_sends} (daily mailbox budget). Rerun after 24h to continue.")
        return EXIT_OK
    if res.stopped:
        print(f"Stopped early ({res.stopped}). Fix the cause, then rerun: sent recipients are skipped.")
        return EXIT_STOPPED
    if res.failed:
        print("Some messages failed; a rerun retries them.")
    return EXIT_OK


# ─────────────────────────────────────────────────────────────── cli
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="broadcast.py",
        description="One-off Rayhan email broadcast. Default mode is a dry run that sends nothing.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("\n\n", 1)[1] if __doc__ else None,
    )
    p.add_argument("--campaign", default=DEFAULT_CAMPAIGN, help="template folder under templates/")
    p.add_argument("--templates-dir", type=Path, default=TEMPLATES_DIR, help=argparse.SUPPRESS)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="counts, masked samples, preview (DEFAULT)")
    mode.add_argument("--test-to", metavar="EMAIL", help="send ONE copy to EMAIL only")
    mode.add_argument("--send", action="store_true", help="send to the whole audience (needs --expect-count)")
    p.add_argument("--expect-count", type=int, metavar="N",
                   help="--send aborts before any message unless the live audience is exactly N")
    p.add_argument("--audience", choices=AUDIENCES, default="consented")
    p.add_argument("--exclude", default=",".join(DEFAULT_EXCLUDES),
                   help="comma list of @domain / full addresses; REPLACES the defaults (%(default)s)")
    p.add_argument("--also-exclude", default="", help="comma list added to --exclude")
    p.add_argument("--per-minute", type=float, default=DEFAULT_PER_MINUTE, help="send rate (default %(default)s)")
    p.add_argument("--max-sends", type=int, default=DEFAULT_MAX_SENDS,
                   help="cap per run, for the shared ~2,000/day mailbox budget (default %(default)s)")
    p.add_argument("--log", type=Path, help="JSONL sent-log (default ~/rayhan_broadcast/<campaign>.sent.jsonl)")
    p.add_argument("--out", type=Path, help="dry-run preview folder (default <temp>/rayhan_broadcast/<campaign>)")
    p.add_argument("--env-file", type=Path, help="KEY=VALUE file for SUPABASE_DB_URL / RECEIPTS_SMTP_* "
                   "(environment wins; default: repo .env if present)")
    p.add_argument("--resend-uncertain", action="store_true",
                   help="also send to recipients whose last log line is an 'attempt' with no outcome")
    return p


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    setup_stdout()
    deps = deps or Deps()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.send and args.expect_count is None:
        parser.error("--send requires --expect-count N (the audience size printed by the dry run)")
    if args.test_to and args.expect_count is not None:
        parser.error("--expect-count is only used with --send (or a dry run)")
    if args.max_sends < 1:
        parser.error("--max-sends must be >= 1")
    try:
        send_interval(args.per_minute)
        if args.test_to:
            return cmd_test_to(args, deps)
        if args.send:
            return cmd_send(args, deps)
        return cmd_dry_run(args, deps)
    except BroadcastError as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
