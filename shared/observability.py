"""Pydantic Logfire wiring for the Luna backend.

Single entry point: :func:`configure_logfire`. Idempotent — safe to call from
both ``backend/app/main.py`` and standalone scripts (``run_monitor.py``,
agent CLIs). When ``LOGFIRE_TOKEN`` is absent, Logfire degrades to a local
no-op so dev runs without a token still boot.

Tags / spans live in the call sites:

- ``router.classify`` — wraps ``run_router()`` (agents/router/router.py)
- ``task.run`` — wraps orchestrator task dispatch (agents/orchestrator.py)
- ``task.ended`` — info event on task completion
- ``deep_search.run_full_loop`` — top-level deep_search v4 span
- ``deep_search.phase.{reg,compliance,case}`` — per-executor phase spans
- ``deep_search.planner`` / ``deep_search.aggregator`` — sub-stage spans
"""
from __future__ import annotations

import logging
import os
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fastapi import FastAPI

logger = logging.getLogger(__name__)

# Module-level guard so repeat calls are cheap. Logfire itself is also
# idempotent on configure(), but instrument_*() helpers are not always.
_CONFIGURED = False
# Live wiring state, mutated by configure_logfire() and read by
# observability_status() for the /api/v1/_meta/observability endpoint.
_LOGFIRE_AVAILABLE = False
_BOOT_SPAN_EMITTED = False
_SERVICE_VERSION: str | None = None
_INSTRUMENTED: dict[str, bool] = {}


# ── PII patterns ──────────────────────────────────────────────────────────
# Run as additional regex patterns through Logfire's scrubber. Logfire's
# default patterns already cover password / api_key / authorization etc.
# These extras target Arabic legal documents and Saudi PII shapes.

_PII_EXTRA_PATTERNS = [
    # Field-name based (case-insensitive — Logfire lowers names before match)
    r"national[_ ]?id",
    r"id[_ ]?number",
    r"iqama",
    r"\bphone\b",
    r"mobile",
    r"\bemail\b",
    # Value-based — Saudi national ID is exactly 10 digits, starts with 1 or 2
    r"\b[12]\d{9}\b",
    # E.164-ish phone numbers
    r"\+?\d{1,3}[ \-]?\d{6,12}",
    # Email addresses
    r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}",
]

# Span attribute paths whose contents we never want to redact even if they
# happen to match a pattern. Conservative — extend only when a real false
# positive shows up in the dashboard.
_KEEP_PATHS: set[tuple[str, ...]] = {
    ("attributes", "task_type"),
    ("attributes", "agent_family"),
    ("attributes", "task_id"),
    ("attributes", "model"),
    # The phone pattern above matches a digit run inside about 1 UUID in 6, and
    # the per-user library alerts must group on this id. See guard_signals.py.
    ("attributes", "library_user_id"),
}


def _scrub_callback(match: Any) -> Any:
    """Return original value when path is in the allowlist."""
    try:
        if match.path in _KEEP_PATHS:
            return match.value
    except Exception:
        pass
    return None  # let logfire redact


def _resolve_environment() -> str:
    """Pick the environment label the way the prompt asked.

    Priority: explicit LOGFIRE_ENVIRONMENT → RAILWAY_ENVIRONMENT → APP_ENV → 'dev'.
    """
    return (
        os.getenv("LOGFIRE_ENVIRONMENT")
        or os.getenv("RAILWAY_ENVIRONMENT")
        or os.getenv("APP_ENV")
        or os.getenv("ENVIRONMENT")
        or "dev"
    )


def _is_production_env(env_label: str) -> bool:
    """The list of labels we treat as 'production' for fail-loud purposes."""
    return env_label.lower() in {"production", "prod"}


# ── Receipt-transport (SMTP) boot probe ───────────────────────────────────
# Written ONCE per process by backend.app.services.receipt_service
# .run_smtp_probe_once(), which the lifespan kicks off as a background task.
# Held here rather than in the service so integrations_status() stays a pure
# read and shared/ never has to import backend/.
#
# ``not_run`` is the honest answer for a curl that lands before the boot task
# finished — deliberately NOT the same value as "skipped because unconfigured".
_SMTP_PROBE: dict[str, Any] = {"attempted": False, "reason": "not_run"}


def record_smtp_probe(result: dict[str, Any]) -> None:
    """Publish the one-shot SMTP probe outcome. Copies — caller keeps its dict."""
    global _SMTP_PROBE
    _SMTP_PROBE = dict(result)


def smtp_probe_result() -> dict[str, Any]:
    """Current probe outcome. A copy, so callers cannot mutate module state."""
    return dict(_SMTP_PROBE)


# ── LOGFIRE_TOKEN validity probe ──────────────────────────────────────────
# Why this exists: span export is asynchronous and non-fatal. When the token
# is revoked, `logfire.configure()` still succeeds, `logfire.info()` still
# returns cleanly, and the batch exporter fails in a background thread with
# `Failed to export span batch code: 401`. So `configured`, `token_present`
# and `boot_span_emitted` are ALL true while not a single span reaches
# Logfire — which is exactly how prod ran dark from 2026-08-11 to 08-17
# without this endpoint noticing. Presence of a token is not validity of a
# token; only an authenticated round-trip can tell them apart.
#
# Same one-shot, fire-and-forget, cached shape as the SMTP probe above, and
# for the same reason: /api/v1/_meta/observability is public, so the endpoint
# must only ever READ this. See run_logfire_token_probe_once().
_TOKEN_PROBE: dict[str, Any] = {"attempted": False, "reason": "not_run"}

_PROBE_TIMEOUT_S = 5.0

# Region is encoded in the write-token prefix; the SDK routes on it the same
# way. An explicit LOGFIRE_BASE_URL (self-hosted) always wins.
_REGION_BASE_URLS = {
    "eu": "https://logfire-eu.pydantic.dev",
    "us": "https://logfire-us.pydantic.dev",
}
_DEFAULT_BASE_URL = "https://logfire-api.pydantic.dev"


def _logfire_base_url(token: str) -> str:
    explicit = (os.getenv("LOGFIRE_BASE_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    for region, url in _REGION_BASE_URLS.items():
        if token.startswith(f"pylf_v1_{region}_"):
            return url
    return _DEFAULT_BASE_URL


def token_probe_result() -> dict[str, Any]:
    """Current LOGFIRE_TOKEN probe outcome. A copy — callers cannot mutate."""
    return dict(_TOKEN_PROBE)


async def run_logfire_token_probe_once() -> dict[str, Any]:
    """One-shot check that LOGFIRE_TOKEN is actually accepted. Never raises.

    Fire-and-forget from the lifespan in ``backend/app/main.py``; the result
    surfaces at ``/api/v1/_meta/observability`` under ``token_probe`` and
    collapses into the top-level ``telemetry_ok``.

    ``rejected`` (401/403) is the load-bearing outcome: it is definitive proof
    the token is revoked/wrong, as opposed to ``unreachable``, which may just
    be a transient network fault and must not be read as a bad token.

    Deliberately does NOT raise or block boot. A revoked observability token
    must never take the API down — the escalation path is the loud ERROR log
    plus ``scripts/check_tracking.py``, not a crash loop on every redeploy.
    """
    global _TOKEN_PROBE
    if _TOKEN_PROBE.get("attempted"):
        return token_probe_result()

    token = (os.getenv("LOGFIRE_TOKEN") or "").strip()
    if not token:
        _TOKEN_PROBE = {"attempted": False, "reason": "no_token"}
        return token_probe_result()

    base = _logfire_base_url(token)
    result: dict[str, Any]
    try:
        import httpx

        async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_S) as client:
            resp = await client.get(f"{base}/v1/info", headers={"Authorization": token})
        if resp.status_code == 200:
            result = {"attempted": True, "ok": True, "status_code": 200, "base_url": base}
        elif resp.status_code in (401, 403):
            result = {
                "attempted": True,
                "ok": False,
                "reason": "rejected",
                "status_code": resp.status_code,
                "base_url": base,
            }
        else:
            result = {
                "attempted": True,
                "ok": False,
                "reason": f"http_{resp.status_code}",
                "status_code": resp.status_code,
                "base_url": base,
            }
    except Exception as exc:  # noqa: BLE001 — probe must never break startup
        result = {
            "attempted": True,
            "ok": False,
            "reason": "unreachable",
            "error_class": type(exc).__name__,
            "base_url": base,
        }

    _TOKEN_PROBE = result

    if result.get("ok"):
        logger.info("LOGFIRE_TOKEN accepted by %s — telemetry is live", base)
    elif result.get("reason") == "rejected":
        # ERROR, not warning, and spelled out: the whole point is that this
        # failure is otherwise invisible from the outside.
        logger.error(
            "LOGFIRE_TOKEN REJECTED (%s %s) — telemetry is DARK. Spans are being "
            "created and dropped; every trace-based report is reading an empty "
            "dataset. Reissue a write token for the Logfire project and set "
            "LOGFIRE_TOKEN on this service.",
            result.get("status_code"), base,
        )
    else:
        logger.warning(
            "LOGFIRE_TOKEN probe inconclusive (%s, base=%s) — cannot confirm "
            "telemetry is reaching Logfire.", result.get("reason"), base,
        )
    return token_probe_result()


def _key_mode(value: str | None, prefix: str) -> str | None:
    """``sk_test_…`` → ``'test'``, ``sk_live_…`` → ``'live'``. Never the value."""
    v = (value or "").strip()
    if not v:
        return None
    for mode in ("test", "live"):
        if v.startswith(f"{prefix}{mode}_"):
            return mode
    return "unrecognized"


def integrations_status() -> dict[str, Any]:
    """Which optional integrations this PROCESS can actually see.

    Presence booleans and key MODES only — never a secret, never a fragment of
    one. Lengths are included because the failure we keep hitting is a value
    that is present but truncated or space-padded, which a bare boolean cannot
    distinguish.

    This exists because config problems are otherwise invisible: an unset
    webhook secret and a wrong one both return 401, an unset SMTP password
    just logs a warning, and a Railway variable saved-but-not-applied looks
    identical to one that was never added. Pair it with ``railway_git_sha``
    below to answer "is the variable live?" and "on which build?" in one curl.
    """
    # Read through Settings, not os.getenv: pydantic-settings also loads the
    # repo .env, so os.getenv would report "missing" locally for values the
    # app can actually see. Imported lazily — shared.config imports this module.
    try:
        from shared.config import get_settings

        s = get_settings()
        sk = s.MOYASAR_SECRET_KEY
        pk = s.MOYASAR_PUBLISHABLE_KEY
        wh = (s.MOYASAR_WEBHOOK_SECRET or "").strip()
        smtp_pw = (s.RECEIPTS_SMTP_PASSWORD or "").strip()
        smtp_user, smtp_from = s.RECEIPTS_SMTP_USER, s.RECEIPTS_FROM_EMAIL
    except Exception:  # config unavailable — report unknown rather than crash
        return {"error": "settings_unavailable"}

    return {
        "moyasar": {
            "secret_key_mode": _key_mode(sk, "sk_"),
            "publishable_key_mode": _key_mode(pk, "pk_"),
            "webhook_secret_present": bool(wh),
            "webhook_secret_length": len(wh),
        },
        "receipts_smtp": {
            "password_present": bool(smtp_pw),
            "password_length": len(smtp_pw),
            "user": smtp_user,
            "from": smtp_from,
            # Config presence above says the password EXISTS; the probe says
            # whether Gmail accepts it — and, when it doesn't, at which stage.
            # Read once per boot, never per request. See receipt_service.
            "probe": smtp_probe_result(),
        },
    }


def observability_status() -> dict[str, Any]:
    """Full ops snapshot of the current Logfire wiring and integrations.

    Served by ``/api/v1/_meta/observability`` only to a caller holding the
    internal secret (or in DEBUG); anonymous callers get
    :func:`public_observability_status`. It holds no secret values, but it
    says which monitoring is dark and which integrations are failing, and
    that is worth hiding from a scanner.

    Read ``telemetry_ok`` first — it is the only field that answers "are spans
    actually landing in Logfire?". ``configured`` / ``token_present`` /
    ``boot_span_emitted`` describe THIS PROCESS only and stay true even when
    every export is being rejected; see the token-probe note above.
    """
    probe = token_probe_result()
    # Tri-state on purpose. False = proven broken, None = not yet known (probe
    # hasn't run, or the network was down). Never claim health we can't show.
    telemetry_ok: bool | None
    if not _CONFIGURED or not _LOGFIRE_AVAILABLE or not os.getenv("LOGFIRE_TOKEN"):
        telemetry_ok = False
    elif probe.get("ok"):
        telemetry_ok = True
    elif probe.get("reason") == "rejected":
        telemetry_ok = False
    else:
        telemetry_ok = None

    return {
        "telemetry_ok": telemetry_ok,
        "configured": _CONFIGURED,
        "sdk_installed": _LOGFIRE_AVAILABLE,
        "token_present": bool(os.getenv("LOGFIRE_TOKEN")),
        # Whether the token is ACCEPTED, which token_present cannot tell you.
        "token_probe": probe,
        "environment": _resolve_environment(),
        "service_name": os.getenv("LOGFIRE_SERVICE_NAME", "luna-backend"),
        "service_version": _SERVICE_VERSION,
        "boot_span_emitted": _BOOT_SPAN_EMITTED,
        "instrumented": dict(_INSTRUMENTED),
        "railway_env": os.getenv("RAILWAY_ENVIRONMENT"),
        "railway_service": os.getenv("RAILWAY_SERVICE_NAME"),
        "railway_deployment_id": os.getenv("RAILWAY_DEPLOYMENT_ID"),
        "railway_git_sha": os.getenv("RAILWAY_GIT_COMMIT_SHA"),
        # Presence/mode of the payment + receipt integrations, so a missing or
        # unapplied Railway variable is visible without reading container logs.
        "integrations": integrations_status(),
    }


# What an anonymous caller may read: the labels /api/v1/health already returns,
# plus the deployed commit so a rollout can be verified without a secret.
_PUBLIC_STATUS_FIELDS = (
    "environment",
    "service_name",
    "service_version",
    "railway_git_sha",
)


def public_observability_status() -> dict[str, Any]:
    """The anonymous view of :func:`observability_status`.

    ``restricted: true`` tells a caller it is looking at the short view, so a
    script never mistakes the missing fields for a broken deploy.
    """
    full = observability_status()
    return {"restricted": True, **{k: full[k] for k in _PUBLIC_STATUS_FIELDS}}


def configure_logfire(service_version: str | None = None) -> bool:
    """Configure Logfire and instrument SDKs that are already imported.

    Returns ``True`` once configured (or when Logfire is genuinely active),
    ``False`` when the SDK is missing or configuration failed. ``main.py``
    does not gate on the return value — failures must never block startup.

    Side effects beyond `logfire.configure`:
    - Emits a one-shot ``luna.boot`` span so the deploy is always visible in
      Logfire even before the first request, with env/version/has_token. If
      the boot span never appears in the dashboard, observability is broken.
    - In production (``RAILWAY_ENVIRONMENT=production`` or
      ``LOGFIRE_ENVIRONMENT=production``) without a token, raises ``RuntimeError``
      unless ``LUNA_ALLOW_PROD_NO_LOGFIRE=1`` — silent telemetry loss in prod
      is the failure mode we are explicitly trying to prevent.
    """
    global _CONFIGURED, _LOGFIRE_AVAILABLE, _BOOT_SPAN_EMITTED, _SERVICE_VERSION
    if _CONFIGURED:
        return True

    _SERVICE_VERSION = service_version
    env_label = _resolve_environment()
    has_token = bool(os.getenv("LOGFIRE_TOKEN"))

    if _is_production_env(env_label) and not has_token:
        if os.getenv("LUNA_ALLOW_PROD_NO_LOGFIRE") != "1":
            raise RuntimeError(
                "LOGFIRE_TOKEN missing in production environment "
                f"(resolved env={env_label!r}). Telemetry would silently drop. "
                "Set LOGFIRE_TOKEN or LUNA_ALLOW_PROD_NO_LOGFIRE=1 to override."
            )
        logger.error(
            "Production boot WITHOUT LOGFIRE_TOKEN — observability disabled by override."
        )

    try:
        import logfire
        _LOGFIRE_AVAILABLE = True
    except ImportError:
        logger.info("logfire not installed — observability disabled")
        return False

    try:
        # ``send_to_logfire='if-token-present'`` means: when LOGFIRE_TOKEN is
        # missing, do not phone home. Spans are still created locally (no-op
        # exporter), so wrapping code keeps working.
        logfire.configure(
            service_name=os.getenv("LOGFIRE_SERVICE_NAME", "luna-backend"),
            service_version=service_version,
            environment=env_label,
            send_to_logfire="if-token-present",
            scrubbing=logfire.ScrubbingOptions(
                extra_patterns=_PII_EXTRA_PATTERNS,
                callback=_scrub_callback,
            ),
        )
    except Exception as exc:
        logger.warning("logfire.configure failed: %s — observability disabled", exc)
        return False

    # Instrument SDKs we actually use. Each instrument_* call is wrapped so
    # one failure does not block the others. Result recorded for the status
    # endpoint so we can spot a partial wiring (e.g. httpx OK but redis dead).
    _INSTRUMENTED["pydantic_ai"] = _safe_instrument(logfire, "instrument_pydantic_ai")
    _INSTRUMENTED["httpx"] = _safe_instrument(logfire, "instrument_httpx")
    _INSTRUMENTED["redis"] = _safe_instrument(logfire, "instrument_redis")

    _CONFIGURED = True
    logger.info(
        "logfire configured (token_present=%s, environment=%s)",
        has_token, env_label,
    )

    # Emit the boot sentinel. Without this, a misconfigured deploy looks
    # identical to an idle deploy in the Logfire dashboard.
    try:
        logfire.info(
            "luna.boot",
            environment=env_label,
            service_version=service_version,
            token_present=has_token,
            railway_env=os.getenv("RAILWAY_ENVIRONMENT"),
            railway_service=os.getenv("RAILWAY_SERVICE_NAME"),
            railway_deployment_id=os.getenv("RAILWAY_DEPLOYMENT_ID"),
            railway_git_sha=os.getenv("RAILWAY_GIT_COMMIT_SHA"),
            instrumented=dict(_INSTRUMENTED),
        )
        # NOTE: this flag means the span was CREATED locally, not that it was
        # accepted by Logfire — export happens later, on a background thread,
        # and a 401 there is silent. `telemetry_ok` is the field that answers
        # delivery; see run_logfire_token_probe_once().
        _BOOT_SPAN_EMITTED = True
    except Exception as exc:
        logger.warning("luna.boot sentinel span failed: %s", exc)

    return True


def instrument_fastapi_app(app: "FastAPI") -> None:
    """Instrument a FastAPI app — separated so it runs after the app exists."""
    try:
        import logfire
    except ImportError:
        return
    try:
        logfire.instrument_fastapi(app)
    except Exception as exc:
        logger.warning("logfire.instrument_fastapi failed: %s", exc)


def _safe_instrument(logfire_mod: Any, name: str) -> bool:
    fn = getattr(logfire_mod, name, None)
    if fn is None:
        return False
    try:
        fn()
        return True
    except Exception as exc:
        # Surfaced at WARNING — a silently-dead instrument_*() call (e.g. a
        # logfire/pydantic-ai version skew) otherwise drops whole span
        # families with no visible signal. instrument_redis raising because
        # redis isn't installed is the one benign case in dev.
        logger.warning("logfire.%s failed: %s — spans from this SDK disabled", name, exc)
        return False


# ── Lazy-imported logfire helper for non-critical call sites ──────────────
# Call sites use ``with get_logfire().span(...)`` so a missing/broken SDK
# turns into a cheap no-op span via _NoopLogfire.


class _NoopSpan:
    def __enter__(self) -> "_NoopSpan":
        return self

    def __exit__(self, *_: Any) -> None:
        return None

    def set_attribute(self, *_: Any, **__: Any) -> None:
        return None

    def set_attributes(self, *_: Any, **__: Any) -> None:
        return None


class _NoopLogfire:
    def span(self, *_: Any, **__: Any) -> _NoopSpan:
        return _NoopSpan()

    def info(self, *_: Any, **__: Any) -> None:
        return None

    def warning(self, *_: Any, **__: Any) -> None:
        return None

    def error(self, *_: Any, **__: Any) -> None:
        return None


_NOOP = _NoopLogfire()


def get_logfire() -> Any:
    """Return the real ``logfire`` module if importable, else a no-op shim."""
    try:
        import logfire
        return logfire
    except ImportError:
        return _NOOP


__all__ = [
    "configure_logfire",
    "instrument_fastapi_app",
    "get_logfire",
    "observability_status",
    "public_observability_status",
    "record_smtp_probe",
    "smtp_probe_result",
    "run_logfire_token_probe_once",
    "token_probe_result",
]


# Sanity check: keep the regex list valid at import time so a typo fails
# loudly during dev rather than silently disabling scrubbing in prod.
for _p in _PII_EXTRA_PATTERNS:
    re.compile(_p)
