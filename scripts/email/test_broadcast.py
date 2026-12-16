"""Tests for scripts/email/broadcast.py. No DB, no network, never a real SMTP connection.

Run from the repo root:  python -m pytest scripts/email/test_broadcast.py -q
"""
from __future__ import annotations

import email
import email.policy
import json
import re
import smtplib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import broadcast as bc  # noqa: E402

CAMPAIGN = "app_launch"
SECRET = "app-password-not-real"
ENV = {"RECEIPTS_SMTP_PASSWORD": SECRET}


# ─────────────────────────────────────────────────────────────── guards + fakes
@pytest.fixture(autouse=True)
def _never_real_io(monkeypatch):
    def no_smtp(*_a, **_k):
        raise AssertionError("a real SMTP connection was attempted")

    def no_db(_env):
        raise AssertionError("the real database was queried")

    monkeypatch.setattr(smtplib, "SMTP", no_smtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", no_smtp)
    monkeypatch.setattr(bc, "fetch_rows_from_db", no_db)


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


class FakeServer:
    """Scripted SMTP: `pattern` is consumed per send ('S' ok, 'F' SMTPDataError)."""

    def __init__(self, pattern: str = "", auth_error: bool = False, drop_after: int | None = None) -> None:
        self.pattern = list(pattern)
        self.auth_error = auth_error
        self.drop_after = drop_after
        self.connections: list[FakeConn] = []
        self.delivered: list[tuple[str, email.message.EmailMessage]] = []

    def factory(self, host, port, timeout=None):
        conn = FakeConn(self, host, port)
        self.connections.append(conn)
        return conn

    @property
    def to(self) -> list[str]:
        return [t for t, _ in self.delivered]


class FakeConn:
    def __init__(self, server: FakeServer, host: str, port: int) -> None:
        self.server, self.host, self.port = server, host, port
        self.tls = self.logged_in = self.closed = False
        self.sent_here = 0

    def starttls(self, context=None):
        assert context is not None, "STARTTLS must verify the certificate"
        self.tls = True

    def login(self, user, password):
        assert password == SECRET
        if self.server.auth_error:
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 bad credentials")
        self.logged_in = True

    def noop(self):
        if self.closed or (self.server.drop_after is not None and self.sent_here >= self.server.drop_after):
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
        return (250, b"2.0.0 OK")

    def send_message(self, msg, from_addr=None, to_addrs=None):
        assert self.tls and self.logged_in and not self.closed
        assert from_addr == "noreply@rayhanai.com" and len(to_addrs) == 1
        step = self.server.pattern.pop(0) if self.server.pattern else "S"
        if step == "F":
            raise smtplib.SMTPDataError(451, b"4.3.0 try again later")
        self.sent_here += 1
        self.server.delivered.append((to_addrs[0], msg))
        return {}

    def quit(self):
        self.closed = True

    def close(self):
        self.closed = True


def R(uid: str, addr: str | None, **kw) -> bc.Row:
    base = dict(marketing_opt_in=True, consent_recorded=True, consent_src="signup_checkbox")
    base.update(kw)
    return bc.Row(user_id=uid, email=addr, **base)


NO_DECISION = dict(consent_recorded=False, consent_src=None)
ROWS = [
    R("u1", "Alice@Gmail.com"),                                   # eligible
    R("u2", "bob@example.sa", deletion_requested=True),           # deletion requested
    R("u3", "carol@example.sa", banned=True),                     # banned
    R("u4", "mohammed+x@rayhanai.com"),                           # @rayhanai.com
    R("u5", "ops@mail.rayhanai.com"),                             # subdomain of rayhanai.com
    R("u6", "MonogatariBreak@gmail.com"),                         # store reviewer (case-insensitive)
    R("u7", "t@luna-legal.dev"),                                  # @luna-legal.dev
    R("u8", "t@luna.ai"),                                         # @luna.ai
    R("u9", "dave@example.sa", marketing_opt_in=False),           # declined at signup
    R("u10", "erin@example.sa", marketing_opt_in=False, consent_src="unsubscribe"),
    R("u11", "frank@example.sa", marketing_opt_in=False, **NO_DECISION),  # never asked
    R("u12", "grace@example.sa", marketing_opt_in=True, **NO_DECISION),   # pre-167 default
    R("u13", None),                                               # invalid
    R("u14", "not-an-email"),                                     # invalid
    R("u15", " alice@gmail.com "),                                # duplicate of u1
    R("u16", "heidi@example.sa"),                                 # eligible, but ...
    R("u17", "HEIDI@example.sa", marketing_opt_in=False, consent_src="settings_toggle"),  # ... said no here
    R("u18", "ivan@luna.ai.example.com"),                         # NOT @luna.ai
    R("u19", "x@notrayhanai.com"),                                # NOT @rayhanai.com
]
CONSENTED = ["alice@gmail.com", "ivan@luna.ai.example.com", "x@notrayhanai.com"]


def make_deps(server: FakeServer | None = None, rows=ROWS, environ=ENV, clock: FakeClock | None = None) -> bc.Deps:
    clock = clock or FakeClock()
    return bc.Deps(fetch_rows=lambda _env: list(rows),
                   smtp_factory=(server or FakeServer()).factory,
                   clock=clock.now, sleep=clock.sleep, environ=environ)


def base_args(tmp_path: Path) -> list[str]:
    env_file = tmp_path / "empty.env"
    env_file.write_text("", encoding="utf-8")
    return ["--env-file", str(env_file), "--log", str(tmp_path / "log.jsonl"), "--out", str(tmp_path / "out")]


def log_records(tmp_path: Path) -> list[dict]:
    p = tmp_path / "log.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


# ─────────────────────────────────────────────────────────────── recipients
def test_select_consented_filters_excludes_and_dedupes():
    sel = bc.select_recipients(ROWS, audience="consented", excludes=bc.DEFAULT_EXCLUDES)
    assert [r.email for r in sel.recipients] == CONSENTED
    assert sel.recipients[0].user_id == "u1"
    assert dict(sel.reasons) == {
        bc.R_DELETION: 1, bc.R_BANNED: 1, bc.R_EXCLUDED: 5, bc.R_DECLINED: 3,
        bc.R_NEVER_ASKED: 1, bc.R_DEFAULT_ONLY: 1, bc.R_INVALID: 2, bc.R_DUPLICATE: 2,
    }
    assert dict(sel.excluded_by_entry) == {"@rayhanai.com": 2, "monogataribreak@gmail.com": 1,
                                           "@luna-legal.dev": 1, "@luna.ai": 1}
    assert dict(sel.declined_by_src) == {"signup_checkbox": 1, "unsubscribe": 1, "settings_toggle": 1}
    assert sel.count + sum(sel.reasons.values()) == sel.total_rows == len(ROWS)


def test_select_not_declined_adds_undecided_but_never_a_no():
    sel = bc.select_recipients(ROWS, audience="not-declined", excludes=bc.DEFAULT_EXCLUDES)
    assert [r.email for r in sel.recipients] == [
        "alice@gmail.com", "frank@example.sa", "grace@example.sa", "ivan@luna.ai.example.com", "x@notrayhanai.com"]
    assert sel.reasons[bc.R_DECLINED] == 3          # dave, erin, heidi stay out
    assert sel.reasons[bc.R_NEVER_ASKED] == sel.reasons[bc.R_DEFAULT_ONLY] == 0
    assert sel.count + sum(sel.reasons.values()) == sel.total_rows


def test_exclude_list_is_configurable_and_validated():
    custom = bc.parse_excludes(["@Example.SA", "Alice@gmail.com", "@example.sa"])
    assert custom == ("@example.sa", "alice@gmail.com")
    sel = bc.select_recipients(ROWS, audience="consented", excludes=custom)
    assert "mohammed+x@rayhanai.com" in [r.email for r in sel.recipients]   # defaults replaced
    assert "alice@gmail.com" not in [r.email for r in sel.recipients]
    for bad in ("rayhanai.com", "@", "@bad domain.com", "a@b"):
        with pytest.raises(bc.BroadcastError):
            bc.parse_excludes([bad])


def test_mask_and_samples():
    assert bc.mask_email("abcdef@gmail.com") == "ab***@gmail.com"
    assert bc.mask_email("abc@x.sa") == "a***@x.sa"
    assert bc.sample_indices(0) == [] and bc.sample_indices(1) == [0]
    assert bc.sample_indices(267) == [0, 133, 266]


# ─────────────────────────────────────────────────────────────── template + message
@pytest.fixture
def tpl() -> bc.Template:
    return bc.load_template(CAMPAIGN)


def test_shipped_template_is_clean_and_carries_the_draft_copy(tpl):
    assert bc.lint_template(tpl) == ([], [])
    assert tpl.subject == "تطبيق ريحان متاح الآن على آيفون وأندرويد"
    for line in (
        "مرحباً،",
        "يسعدنا نبلغك إن ريحان صار تطبيقاً على جوالك، ومتاح الآن على App Store وGoogle Play.",
        "حرصنا على أن تجربة ريحان في التطبيق ما تقل جودتها عن تجربة الموقع.",
        "ادخل بحسابك نفسه، وتلقى محادثاتك وملفاتك وباقتك مثل ما هي.",
        "وفعّل التنبيهات عشان يوصلك إشعار أول ما يجهز بحثك.",
        "فريق ريحان",
        "وصلتك هذه الرسالة لأن لديك حساباً في ريحان. إذا ما تبغى رسائل مثل هذي، رد على هذه الرسالة بكلمة «إيقاف».",
    ):
        assert line in tpl.text.splitlines()
        assert line in bc.html_visible_text(tpl.html)
    text = tpl.text.splitlines()
    # The new paragraph sits between the announcement and «ادخل بحسابك نفسه…», blank lines around it.
    i = text.index("حرصنا على أن تجربة ريحان في التطبيق ما تقل جودتها عن تجربة الموقع.")
    assert text[i - 2].startswith("يسعدنا") and text[i - 1] == "" and text[i + 1] == ""
    assert text[i + 2].startswith("ادخل بحسابك")
    # Badges become the two store URLs on their own lines in the text part.
    assert "https://apps.apple.com/sa/app/id6835106802" in text
    assert "https://play.google.com/store/apps/details?id=com.rayhanai.app" in text
    assert "ادخل بحسابك نفسه، وتلقى محادثاتك وباقتك مثل ما هي." in tpl.html   # preheader
    srcs = re.findall(r'<img[^>]+src="([^"]+)"', tpl.html)
    assert srcs and all(s.startswith("https://rayhanai.com/") and s.endswith(".png") for s in srcs)


def test_lint_rejects_unsafe_html(tpl):
    bad = bc.Template(CAMPAIGN, tpl.subject, tpl.text, directory=tpl.directory, html=(
        '<html dir="rtl" lang="ar"><style>p{}</style>'
        '<img src="https://rayhanai.com/a.svg"><a href="http://x.com">x</a></html>'))
    errors, warnings = bc.lint_template(bad)
    assert any("not allowed" in e for e in errors)
    assert any("SVG" in e for e in errors)
    assert any("https:// or mailto:" in e for e in errors)
    assert warnings  # the text lines are missing from that HTML


def test_message_headers_and_encoding(tpl):
    msg = bc.build_message(tpl, to="someone@example.sa", from_user="noreply@rayhanai.com")
    raw = msg.as_bytes(policy=email.policy.SMTP)
    head = raw.split(b"\r\n\r\n", 1)[0]
    head.decode("ascii")                                   # every header is 7-bit
    from_line = next(h for h in head.split(b"\r\n") if h.startswith(b"From:"))
    assert b"=?utf-8?" in from_line.lower()                # RFC 2047 display name
    subj = head.split(b"Subject:", 1)[1].split(b"\r\n")[0]
    assert b"=?utf-8?" in subj.lower()

    parsed = email.message_from_bytes(raw, policy=email.policy.default)
    sender = parsed["From"].addresses[0]
    assert (sender.display_name, sender.addr_spec) == ("ريحان", "noreply@rayhanai.com")
    assert str(parsed["Subject"]) == tpl.subject
    assert str(parsed["To"]) == "someone@example.sa"
    assert str(parsed["Reply-To"]) == "support@rayhanai.com"
    assert str(parsed["List-Unsubscribe"]) == "<mailto:support@rayhanai.com?subject=unsubscribe>"
    assert str(parsed["Content-Language"]) == "ar"
    assert re.fullmatch(r"<[^<>@\s]+@rayhanai\.com>", str(parsed["Message-ID"]))
    assert parsed["Date"]
    assert parsed.get_content_type() == "multipart/alternative"
    parts = list(parsed.iter_parts())
    assert [p.get_content_type() for p in parts] == ["text/plain", "text/html"]
    for p in parts:
        assert p.get_content_charset() == "utf-8"
        assert p["Content-Transfer-Encoding"] == "base64"
    assert parts[0].get_content().replace("\r\n", "\n") == tpl.text
    assert parts[1].get_content().replace("\r\n", "\n") == tpl.html
    other = bc.build_message(tpl, to="someone@example.sa", from_user="noreply@rayhanai.com")
    assert other["Message-ID"] != msg["Message-ID"]


# ─────────────────────────────────────────────────────────────── send safety
def test_send_requires_expect_count(tmp_path):
    with pytest.raises(SystemExit) as exc:
        bc.main([*base_args(tmp_path), "--send"], deps=make_deps())
    assert exc.value.code == 2


def test_expect_count_mismatch_aborts_before_any_send(tmp_path, capsys):
    server = FakeServer()
    code = bc.main([*base_args(tmp_path), "--send", "--expect-count", str(len(CONSENTED) + 1)],
                   deps=make_deps(server))
    assert code == bc.EXIT_COUNT_MISMATCH
    assert server.connections == [] and server.delivered == []
    assert not (tmp_path / "log.jsonl").exists()
    assert "Nothing was sent" in capsys.readouterr().out


def test_send_without_password_aborts_before_connecting(tmp_path):
    server = FakeServer()
    code = bc.main([*base_args(tmp_path), "--send", "--expect-count", str(len(CONSENTED))],
                   deps=make_deps(server, environ={}))
    assert code == bc.EXIT_ERROR
    assert server.connections == []


def test_full_send_then_rerun_is_idempotent(tmp_path, capsys):
    server = FakeServer()
    clock = FakeClock()
    args = [*base_args(tmp_path), "--send", "--expect-count", str(len(CONSENTED))]
    assert bc.main(args, deps=make_deps(server, clock=clock)) == bc.EXIT_OK
    assert server.to == CONSENTED
    assert len(server.connections) == 1                       # one reused connection
    assert clock.sleeps == pytest.approx([3.0, 3.0])          # 20/min default
    statuses = [(r["email"], r["status"]) for r in log_records(tmp_path)]
    assert statuses == [(e, s) for e in CONSENTED for s in ("attempt", "sent")]
    out = capsys.readouterr().out
    assert SECRET not in out and "alice@gmail.com" not in out

    again = FakeServer()
    assert bc.main(args, deps=make_deps(again)) == bc.EXIT_OK
    assert again.connections == [] and again.delivered == []


def test_rerun_skips_sent_and_uncertain_retries_failed(tmp_path):
    log = tmp_path / "log.jsonl"
    lines = [
        {"campaign": CAMPAIGN, "status": "attempt", "email": "alice@gmail.com"},
        {"campaign": CAMPAIGN, "status": "sent", "email": "alice@gmail.com"},
        {"campaign": CAMPAIGN, "status": "attempt", "email": "ivan@luna.ai.example.com"},   # died mid-send
        {"campaign": CAMPAIGN, "status": "attempt", "email": "x@notrayhanai.com"},
        {"campaign": CAMPAIGN, "status": "failed", "email": "x@notrayhanai.com", "error": "SMTPDataError"},
        {"campaign": "another_campaign", "status": "sent", "email": "ivan@luna.ai.example.com"},
    ]
    log.write_text("\n".join(json.dumps(x) for x in lines) + "\n{cut short by a cra", encoding="utf-8")
    state = bc.read_log(log, CAMPAIGN)
    assert state.sent == {"alice@gmail.com"}
    assert state.uncertain == {"ivan@luna.ai.example.com"}
    assert state.failed == {"x@notrayhanai.com"}
    assert state.unreadable_lines == 1

    args = [*base_args(tmp_path), "--send", "--expect-count", str(len(CONSENTED))]
    server = FakeServer()
    assert bc.main(args, deps=make_deps(server)) == bc.EXIT_OK
    assert server.to == ["x@notrayhanai.com"]

    server = FakeServer()
    assert bc.main([*args, "--resend-uncertain"], deps=make_deps(server)) == bc.EXIT_OK
    assert server.to == ["ivan@luna.ai.example.com"]


def test_failures_log_the_error_class_only_and_rerun_retries(tmp_path):
    args = [*base_args(tmp_path), "--send", "--expect-count", str(len(CONSENTED))]
    server = FakeServer(pattern="SFS")
    assert bc.main(args, deps=make_deps(server)) == bc.EXIT_OK
    assert server.to == [CONSENTED[0], CONSENTED[2]]
    failed = [r for r in log_records(tmp_path) if r["status"] == "failed"]
    assert len(failed) == 1
    assert set(failed[0]) == {"ts", "campaign", "status", "email", "user_id", "error"}
    assert failed[0]["error"] == "SMTPDataError"
    assert len(server.connections) == 2       # the failed send dropped the connection; reopened

    retry = FakeServer()
    assert bc.main(args, deps=make_deps(retry)) == bc.EXIT_OK
    assert retry.to == [CONSENTED[1]]


def _many(n: int) -> list[bc.Row]:
    return [R(f"m{i}", f"user{i:02d}@example.sa") for i in range(n)]


def test_stops_after_five_consecutive_errors(tmp_path):
    rows = _many(8)
    server = FakeServer(pattern="FFFFFFFF")
    code = bc.main([*base_args(tmp_path), "--send", "--expect-count", "8"], deps=make_deps(server, rows=rows))
    assert code == bc.EXIT_STOPPED
    recs = log_records(tmp_path)
    assert [r["status"] for r in recs].count("failed") == 5
    assert {r["email"] for r in recs} == {f"user{i:02d}@example.sa" for i in range(5)}   # 6-8 untouched


def test_error_streak_resets_on_success(tmp_path):
    rows = _many(10)
    server = FakeServer(pattern="FFFFSFFFFS")
    code = bc.main([*base_args(tmp_path), "--send", "--expect-count", "10"], deps=make_deps(server, rows=rows))
    assert code == bc.EXIT_OK
    assert len(server.delivered) == 2


def test_auth_error_stops_immediately(tmp_path):
    rows = _many(4)
    server = FakeServer(auth_error=True)
    code = bc.main([*base_args(tmp_path), "--send", "--expect-count", "4"], deps=make_deps(server, rows=rows))
    assert code == bc.EXIT_STOPPED
    recs = log_records(tmp_path)
    assert [(r["status"], r.get("error")) for r in recs] == [("attempt", None), ("failed", "SMTPAuthenticationError")]


def test_reconnects_when_the_server_drops_the_connection(tmp_path):
    rows = _many(5)
    server = FakeServer(drop_after=2)
    code = bc.main([*base_args(tmp_path), "--send", "--expect-count", "5"], deps=make_deps(server, rows=rows))
    assert code == bc.EXIT_OK
    assert len(server.delivered) == 5
    assert len(server.connections) == 3
    assert all(c.tls and c.logged_in for c in server.connections)


def test_max_sends_caps_a_run_and_the_next_run_continues(tmp_path):
    rows = _many(5)
    args = [*base_args(tmp_path), "--send", "--expect-count", "5", "--max-sends", "2"]
    first, second, third = FakeServer(), FakeServer(), FakeServer()
    assert bc.main(args, deps=make_deps(first, rows=rows)) == bc.EXIT_OK
    assert bc.main(args, deps=make_deps(second, rows=rows)) == bc.EXIT_OK
    assert bc.main(args, deps=make_deps(third, rows=rows)) == bc.EXIT_OK
    assert first.to + second.to + third.to == [f"user{i:02d}@example.sa" for i in range(5)]


def test_lock_file_blocks_a_second_run(tmp_path, capsys):
    (tmp_path / "log.jsonl.lock").write_text("pid=1\n", encoding="utf-8")
    server = FakeServer()
    code = bc.main([*base_args(tmp_path), "--send", "--expect-count", str(len(CONSENTED))],
                   deps=make_deps(server))
    assert code == bc.EXIT_ERROR
    assert server.connections == []
    assert "lock file exists" in capsys.readouterr().err


def test_throttle_math():
    assert bc.send_interval(20) == 3.0
    assert bc.send_interval(30) == 2.0
    assert bc.eta_seconds(267, 20) == pytest.approx(798.0)
    assert bc.eta_seconds(1, 20) == 0 and bc.eta_seconds(0, 20) == 0
    clock = FakeClock()
    t = bc.Throttle(20, clock=clock.now, sleep=clock.sleep)
    assert t.wait() == 0
    assert t.wait() == pytest.approx(3.0)
    clock.t += 1.0                       # 1 s of work since the last send
    assert t.wait() == pytest.approx(2.0)
    clock.t += 10.0                      # idle longer than the interval: no wait
    assert t.wait() == 0
    assert clock.sleeps == pytest.approx([3.0, 2.0])
    for bad in (0, -1, 121):
        with pytest.raises(bc.BroadcastError):
            bc.send_interval(bad)


# ─────────────────────────────────────────────────────────────── dry run + test-to
def test_dry_run_counts_masks_and_writes_preview_without_smtp(tmp_path, capsys):
    server = FakeServer()
    assert bc.main(base_args(tmp_path), deps=make_deps(server)) == bc.EXIT_OK
    assert server.connections == []
    out = capsys.readouterr().out
    assert "DRY RUN" in out and f"AUDIENCE (consented) ... {len(CONSENTED)}" in out
    assert "--audience not-declined would be 5" in out
    for full in CONSENTED:
        assert full not in out
    assert "al***@gmail.com" in out
    assert SECRET not in out
    files = {p.name for p in (tmp_path / "out").iterdir()}
    assert files == {"preview.html", "body.txt", "subject.txt", "summary.json", "message.eml"}
    summary = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert summary["recipients"] == len(CONSENTED) and summary["base_rows"] == len(ROWS)
    assert "alice@gmail.com" not in json.dumps(summary)
    eml = email.message_from_bytes((tmp_path / "out" / "message.eml").read_bytes(), policy=email.policy.default)
    assert str(eml["To"]) == bc.PREVIEW_TO
    assert not (tmp_path / "log.jsonl").exists()


def test_preview_and_log_refused_inside_the_repo(tmp_path, capsys):
    args = base_args(tmp_path) + ["--out", str(bc.REPO / "scripts" / "email" / "_preview")]
    assert bc.main(args, deps=make_deps()) == bc.EXIT_ERROR
    assert "outside any git working tree" in capsys.readouterr().err
    assert not (bc.REPO / "scripts" / "email" / "_preview").exists()


def test_test_to_sends_exactly_one_copy_and_logs_nothing(tmp_path):
    server = FakeServer()

    def no_rows(_env):
        raise AssertionError("--test-to must not read the audience")

    deps = make_deps(server)
    deps.fetch_rows = no_rows
    code = bc.main([*base_args(tmp_path), "--test-to", "Owner@RayhanAI.com"], deps=deps)
    assert code == bc.EXIT_OK
    assert server.to == ["owner@rayhanai.com"]
    assert not (tmp_path / "log.jsonl").exists()


def test_test_to_without_password_never_connects(tmp_path):
    server = FakeServer()
    code = bc.main([*base_args(tmp_path), "--test-to", "owner@rayhanai.com"], deps=make_deps(server, environ={}))
    assert code == bc.EXIT_ERROR
    assert server.connections == []
