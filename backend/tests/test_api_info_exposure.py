"""The API must not hand its own map or its ops status to anonymous callers.

Site attack review 2026-12-09 found two leaks in production:

* ``/openapi.json`` was public. FastAPI keeps serving the schema when only
  ``docs_url`` / ``redoc_url`` are turned off, and scanners were downloading it.
* ``/api/v1/_meta/observability`` told anyone that telemetry was dark, which
  payment-key mode was live and that the SMTP login was failing.

Exercised through the REAL app factory, so the tests also prove the routes are
wired the way production serves them.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import backend.app.main as main_mod
from backend.app.api import internal_webhooks as hooks_mod
from backend.app.errors import LunaHTTPException
from shared.config import get_settings

SECRET = "s3cret-for-tests"
STATUS_URL = "/api/v1/_meta/observability"
PUBLIC_KEYS = {
    "restricted",
    "environment",
    "service_name",
    "service_version",
    "railway_git_sha",
}


def _set_secret(monkeypatch, secret: str | None) -> None:
    patched = get_settings().model_copy(update={"INTERNAL_WEBHOOK_SECRET": secret})
    monkeypatch.setattr(hooks_mod, "get_settings", lambda: patched)


def _client(monkeypatch, *, debug: bool, secret: str | None) -> TestClient:
    patched = get_settings().model_copy(update={"DEBUG": debug})
    monkeypatch.setattr(main_mod, "get_settings", lambda: patched)
    _set_secret(monkeypatch, secret)
    return TestClient(main_mod.create_app())


# ---------------------------------------------------------------------------
# The schema and its viewers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/openapi.json", "/docs", "/redoc"])
def test_schema_and_viewers_are_closed_outside_debug(monkeypatch, path) -> None:
    client = _client(monkeypatch, debug=False, secret=SECRET)
    assert client.get(path).status_code == 404
    # The secret opens the status view, never the schema.
    assert client.get(path, headers={"X-Webhook-Secret": SECRET}).status_code == 404


def test_schema_is_served_in_debug(monkeypatch) -> None:
    client = _client(monkeypatch, debug=True, secret=None)
    res = client.get("/openapi.json")
    assert res.status_code == 200
    assert "/api/v1/health" in res.json()["paths"]


# ---------------------------------------------------------------------------
# The status endpoint
# ---------------------------------------------------------------------------


def test_anonymous_caller_gets_the_short_view(monkeypatch) -> None:
    client = _client(monkeypatch, debug=False, secret=SECRET)
    res = client.get(STATUS_URL)
    assert res.status_code == 200
    body = res.json()
    assert set(body) == PUBLIC_KEYS
    assert body["restricted"] is True
    assert res.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "supplied",
    [
        "wrong",
        "",
        SECRET + "x",
        # Arrives latin-1 decoded as non-ASCII str: must be a refusal, not a 500.
        "سرّ".encode("utf-8"),
    ],
)
def test_wrong_secret_gets_the_short_view(monkeypatch, supplied) -> None:
    client = _client(monkeypatch, debug=False, secret=SECRET)
    res = client.get(STATUS_URL, headers={"X-Webhook-Secret": supplied})
    assert res.status_code == 200
    assert set(res.json()) == PUBLIC_KEYS


@pytest.mark.parametrize("unset", [None, "", "   "])
@pytest.mark.parametrize("supplied", [None, "", "anything"])
def test_unset_secret_never_opens_the_full_view(monkeypatch, unset, supplied) -> None:
    """Fail-closed: an empty header must not match an empty secret."""
    client = _client(monkeypatch, debug=False, secret=unset)
    headers = {} if supplied is None else {"X-Webhook-Secret": supplied}
    assert set(client.get(STATUS_URL, headers=headers).json()) == PUBLIC_KEYS


def test_right_secret_gets_the_full_view(monkeypatch) -> None:
    client = _client(monkeypatch, debug=False, secret=SECRET)
    res = client.get(STATUS_URL, headers={"X-Webhook-Secret": SECRET})
    assert res.status_code == 200
    body = res.json()
    assert "restricted" not in body
    for key in ("telemetry_ok", "token_probe", "instrumented", "integrations"):
        assert key in body
    assert res.headers["cache-control"] == "no-store"


def test_debug_opens_the_full_view(monkeypatch) -> None:
    client = _client(monkeypatch, debug=True, secret=None)
    body = client.get(STATUS_URL).json()
    assert "restricted" not in body
    assert "integrations" in body


# ---------------------------------------------------------------------------
# The trigger's own auth shares the comparison — pin that it did not move
# ---------------------------------------------------------------------------


def test_internal_webhook_auth_is_unchanged(monkeypatch) -> None:
    _set_secret(monkeypatch, None)
    with pytest.raises(LunaHTTPException) as unset:
        hooks_mod._verify_webhook_secret(SECRET)
    assert unset.value.status_code == 401
    assert unset.value.detail == "webhook auth not configured"

    _set_secret(monkeypatch, SECRET)
    for bad in (None, "", "wrong"):
        with pytest.raises(LunaHTTPException) as wrong:
            hooks_mod._verify_webhook_secret(bad)
        assert wrong.value.status_code == 401
        assert wrong.value.detail == "invalid webhook secret"

    assert hooks_mod._verify_webhook_secret(SECRET) is None
    assert hooks_mod._verify_webhook_secret(f"  {SECRET}  ") is None
