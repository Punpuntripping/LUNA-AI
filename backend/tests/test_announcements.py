"""«رسائل ريحان» — /api/v1/announcements routes + announcement_service.

No live DB: the Supabase client is an in-memory fake whose
``rpc("get_user_announcements_v2")`` applies the same rules as migration 251
(published, 'all' or 'paid' for a paying user, AND the caller's surface in
``surfaces``), whose single-argument ``rpc("get_user_announcements")`` returns
only messages shown on every surface (251's narrowed fallback), and whose
``announcement_reads`` upsert records receipts. ``get_user_id`` is patched to
map auth ids straight to user ids.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError
from pydantic import ValidationError

from backend.app.api import announcements as api
from backend.app.deps import get_current_user, get_supabase
from backend.app.errors import LunaHTTPException
from backend.app.services import announcement_service as service
from shared.auth.jwt import AuthUser

PAID = "aaaaaaaa-0000-0000-0000-000000000001"
FREE = "bbbbbbbb-0000-0000-0000-000000000002"

A_ALL = "11111111-0000-0000-0000-000000000001"
A_PAID = "22222222-0000-0000-0000-000000000002"
A_FUTURE = "33333333-0000-0000-0000-000000000003"
A_WEB = "55555555-0000-0000-0000-000000000005"   # surfaces {web}: "download the app"
A_APP = "66666666-0000-0000-0000-000000000006"   # surfaces {app}

EVERYWHERE = ["web", "app"]
REPO = Path(__file__).resolve().parents[2]

NOW = datetime.now(timezone.utc)


class _Exec:
    def __init__(self, data: Any = None, on_execute=None) -> None:
        self._data = data
        self._on_execute = on_execute

    def execute(self) -> SimpleNamespace:
        if self._on_execute:
            self._on_execute()
        return SimpleNamespace(data=self._data)


class FakeSupabase:
    def __init__(self) -> None:
        self.announcements = [
            {"announcement_id": A_ALL, "title": "للجميع", "body_md": "نص",
             "audience": "all", "link_label": None, "link_url": None,
             "published_at": (NOW - timedelta(days=2)).isoformat()},
            {"announcement_id": A_PAID, "title": "للمشتركين", "body_md": "نص",
             "audience": "paid", "link_label": "سياسة حد الاستخدام",
             "link_url": "/learn/usage-limits",
             "published_at": (NOW - timedelta(days=1)).isoformat()},
            {"announcement_id": A_FUTURE, "title": "مجدولة", "body_md": "نص",
             "audience": "all", "link_label": None, "link_url": None,
             "published_at": (NOW + timedelta(days=1)).isoformat()},
        ]
        self.paid_users = {PAID}
        self.reads: set[tuple[str, str]] = set()
        self.upserts: list[list[dict]] = []
        self.rpc_calls: list[tuple[str, dict]] = []
        self.fail = False
        self.v2_error: Exception | None = None  # e.g. PGRST202 = 251 not applied

    def add_surface_messages(self) -> "FakeSupabase":
        """A web-only and an app-only message for everyone, both unread."""
        self.announcements += [
            {"announcement_id": A_WEB, "title": "حمّل التطبيق", "body_md": "نص",
             "audience": "all", "link_label": None, "link_url": None,
             "surfaces": ["web"],
             "published_at": (NOW - timedelta(hours=3)).isoformat()},
            {"announcement_id": A_APP, "title": "للتطبيق فقط", "body_md": "نص",
             "audience": "all", "link_label": None, "link_url": None,
             "surfaces": ["app"],
             "published_at": (NOW - timedelta(hours=2)).isoformat()},
        ]
        return self

    def rpc(self, name: str, params: dict) -> _Exec:
        self.rpc_calls.append((name, params))
        if self.fail:
            raise RuntimeError("db down")
        uid = params["p_user_id"]
        if name == "get_user_announcements_v2":
            assert set(params) == {"p_user_id", "p_surface"}
            if self.v2_error is not None:
                raise self.v2_error
            shown_on = lambda surfaces: params["p_surface"] in surfaces  # noqa: E731
        else:
            # 251: the single-argument RPC returns everywhere-messages only.
            assert name == "get_user_announcements" and set(params) == {"p_user_id"}
            shown_on = lambda surfaces: set(surfaces) >= {"web", "app"}  # noqa: E731
        rows = [
            {k: v for k, v in a.items() if k not in ("audience", "surfaces")}
            | {"is_read": (uid, a["announcement_id"]) in self.reads}
            for a in self.announcements
            if datetime.fromisoformat(a["published_at"]) <= NOW
            and (a["audience"] == "all" or uid in self.paid_users)
            and shown_on(a.get("surfaces", EVERYWHERE))
        ]
        rows.sort(key=lambda r: r["published_at"], reverse=True)
        return _Exec(rows)

    def table(self, name: str) -> "FakeSupabase":
        assert name == "announcement_reads"
        return self

    def upsert(self, rows: list[dict], on_conflict: str, ignore_duplicates: bool) -> _Exec:
        assert on_conflict == "user_id,announcement_id" and ignore_duplicates

        def apply() -> None:
            self.upserts.append(rows)
            for r in rows:
                self.reads.add((r["user_id"], r["announcement_id"]))

        return _Exec(on_execute=apply)


@pytest.fixture(autouse=True)
def _identity_user_id(monkeypatch) -> None:
    monkeypatch.setattr(api, "get_user_id", lambda _sb, auth_id: auth_id)


def _user(uid: str) -> AuthUser:
    return AuthUser(auth_id=uid, email="u@example.com", role="authenticated")


def _run(coro):
    return asyncio.run(coro)


def _list(db: FakeSupabase, uid: str, platform: str | None = None) -> dict:
    return _run(api.list_announcements(
        current_user=_user(uid), supabase=db, x_app_platform=platform,
    ))


def _read(db: FakeSupabase, uid: str, ids: list[str], platform: str | None = None):
    body = api.MarkReadRequest(ids=ids)
    return _run(api.mark_announcements_read(
        body=body, current_user=_user(uid), supabase=db, x_app_platform=platform,
    ))


def _ids(out: dict) -> list[str]:
    return [i["announcement_id"] for i in out["items"]]


# ---------------------------------------------------------------------------


def test_paid_user_sees_all_and_paid_newest_first_with_contract_shape() -> None:
    out = _list(FakeSupabase(), PAID)
    assert [i["announcement_id"] for i in out["items"]] == [A_PAID, A_ALL]
    assert out["unread_count"] == 2
    assert set(out["items"][0]) == {
        "announcement_id", "title", "body_md", "link_label", "link_url",
        "published_at", "read",
    }
    assert out["items"][0]["link_url"] == "/learn/usage-limits"
    assert out["items"][0]["read"] is False


def test_free_user_never_sees_paid_and_scheduled_is_hidden() -> None:
    out = _list(FakeSupabase(), FREE)
    assert [i["announcement_id"] for i in out["items"]] == [A_ALL]
    assert out["unread_count"] == 1


def test_mark_read_flips_read_and_drops_unread_count() -> None:
    db = FakeSupabase()
    resp = _read(db, PAID, [A_PAID])
    assert resp.status_code == 204
    out = _list(db, PAID)
    assert {i["announcement_id"]: i["read"] for i in out["items"]} == {A_PAID: True, A_ALL: False}
    assert out["unread_count"] == 1


def test_mark_read_is_idempotent() -> None:
    db = FakeSupabase()
    _read(db, PAID, [A_PAID])
    _read(db, PAID, [A_PAID])
    assert len(db.upserts) == 1  # the second call found nothing unread to write


def test_mark_read_ignores_messages_the_caller_cannot_see() -> None:
    db = FakeSupabase()
    # A free user targeting a paid message, a scheduled one, and an unknown id.
    resp = _read(db, FREE, [A_PAID, A_FUTURE, "44444444-0000-0000-0000-000000000004"])
    assert resp.status_code == 204
    assert db.reads == set() and db.upserts == []


def test_mark_read_is_scoped_to_the_caller() -> None:
    db = FakeSupabase()
    _read(db, PAID, [A_ALL])
    assert _list(db, FREE)["unread_count"] == 1
    assert db.reads == {(PAID, A_ALL)}


def test_mark_read_matches_ids_case_insensitively() -> None:
    db = FakeSupabase()
    assert service.mark_read(db, PAID, [A_PAID.upper()], "web") == 1


def test_mark_read_body_validation() -> None:
    with pytest.raises(ValidationError):
        api.MarkReadRequest(ids=[])
    with pytest.raises(ValidationError):
        api.MarkReadRequest(ids=["not-a-uuid"])
    with pytest.raises(ValidationError):
        api.MarkReadRequest(ids=[A_ALL] * 51)


def test_db_failure_is_an_arabic_500() -> None:
    db = FakeSupabase()
    db.fail = True
    with pytest.raises(LunaHTTPException) as ei:
        _list(db, PAID)
    assert ei.value.status_code == 500
    assert ei.value.detail == api.MSG_LIST_FAILED
    assert any("؀" <= ch <= "ۿ" for ch in ei.value.detail)


# ---------------------------------------------------------------------------
# Surfaces (migration 251): web-only messages never reach the app
# ---------------------------------------------------------------------------

APP_HEADERS = ["ios", "android", "iOS", "ANDROID", " android "]
WEB_HEADERS = [None, "", "web", "desktop", "iphone"]


@pytest.mark.parametrize("platform", WEB_HEADERS)
def test_web_request_sees_web_only_and_everywhere_but_not_app_only(platform) -> None:
    db = FakeSupabase().add_surface_messages()
    out = _list(db, FREE, platform)
    assert _ids(out) == [A_WEB, A_ALL]
    assert out["unread_count"] == 2
    assert db.rpc_calls == [
        ("get_user_announcements_v2", {"p_user_id": FREE, "p_surface": "web"}),
    ]


@pytest.mark.parametrize("platform", APP_HEADERS)
def test_app_request_never_sees_web_only(platform) -> None:
    db = FakeSupabase().add_surface_messages()
    out = _list(db, PAID, platform)
    assert A_WEB not in _ids(out)
    assert _ids(out) == [A_APP, A_PAID, A_ALL]
    assert out["unread_count"] == 3
    assert db.rpc_calls == [
        ("get_user_announcements_v2", {"p_user_id": PAID, "p_surface": "app"}),
    ]


@pytest.mark.parametrize("platform", [None, "ios", "android"])
def test_unread_count_matches_the_list_on_each_surface(platform) -> None:
    db = FakeSupabase().add_surface_messages()
    for uid in (PAID, FREE):
        out = _list(db, uid, platform)
        assert out["unread_count"] == sum(1 for i in out["items"] if not i["read"])
    # Reading everything this surface lists brings its count to zero...
    _read(db, PAID, _ids(_list(db, PAID, platform)), platform)
    out = _list(db, PAID, platform)
    assert out["unread_count"] == 0 and all(i["read"] for i in out["items"])
    # ...and the other surface still counts only its own unread messages.
    other = "ios" if platform is None else None
    out = _list(db, PAID, other)
    assert out["unread_count"] == sum(1 for i in out["items"] if not i["read"]) == 1


def test_app_cannot_mark_a_web_only_message_read_but_the_web_can() -> None:
    db = FakeSupabase().add_surface_messages()
    assert _read(db, FREE, [A_WEB], "ios").status_code == 204
    assert db.reads == set() and db.upserts == []
    _read(db, FREE, [A_WEB])
    assert db.reads == {(FREE, A_WEB)}
    assert _list(db, FREE)["unread_count"] == 1  # only A_ALL left on the web


def test_header_reaches_the_route_through_fastapi() -> None:
    """The direct calls above pass x_app_platform by hand; this proves the real
    ``X-App-Platform`` request header is what binds to it."""
    db = FakeSupabase().add_surface_messages()
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: _user(FREE)
    app.dependency_overrides[get_supabase] = lambda: db
    with TestClient(app) as client:
        web = client.get("/api/v1/announcements").json()
        ios = client.get("/api/v1/announcements", headers={"X-App-Platform": "ios"}).json()
        android = client.get("/api/v1/announcements", headers={"x-app-platform": "Android"}).json()
        assert client.post(
            "/api/v1/announcements/read", json={"ids": [A_WEB]},
            headers={"X-App-Platform": "ios"},
        ).status_code == 204
    assert _ids(web) == [A_WEB, A_ALL]
    assert _ids(ios) == _ids(android) == [A_APP, A_ALL]
    assert db.reads == set()


@pytest.mark.parametrize("platform", [None, "ios"])
def test_falls_back_to_the_everywhere_rpc_when_v2_is_missing(platform) -> None:
    """New backend before migration 251: v2 is not in PostgREST's schema cache.
    The single-argument RPC returns everywhere-messages only — safe for both."""
    db = FakeSupabase().add_surface_messages()
    db.v2_error = APIError({
        "code": "PGRST202",
        "message": "Could not find the function public.get_user_announcements_v2"
                   "(p_surface, p_user_id) in the schema cache",
    })
    out = _list(db, FREE, platform)
    assert _ids(out) == [A_ALL]
    assert out["unread_count"] == 1
    assert [name for name, _ in db.rpc_calls] == [
        "get_user_announcements_v2", "get_user_announcements",
    ]


def test_other_v2_errors_are_an_arabic_500_not_a_fallback() -> None:
    db = FakeSupabase().add_surface_messages()
    db.v2_error = APIError({"code": "57014", "message": "canceling statement due to statement timeout"})
    with pytest.raises(LunaHTTPException) as ei:
        _list(db, FREE, "ios")
    assert ei.value.status_code == 500 and ei.value.detail == api.MSG_LIST_FAILED
    assert [name for name, _ in db.rpc_calls] == ["get_user_announcements_v2"]
    with pytest.raises(LunaHTTPException) as ei:
        _read(db, FREE, [A_ALL], "ios")
    assert ei.value.status_code == 500 and ei.value.detail == api.MSG_READ_FAILED
    assert any("؀" <= ch <= "ۿ" for ch in ei.value.detail)


def test_surface_for() -> None:
    for h in APP_HEADERS:
        assert service.surface_for(h) == "app"
    for h in WEB_HEADERS:
        assert service.surface_for(h) == "web"


def test_migration_251_matches_the_service() -> None:
    sql = (REPO / "shared/db/migrations/251_announcement_surfaces.sql").read_text(encoding="utf-8")
    flat = " ".join(sql.split())
    # The column: default = everywhere, CHECK = non-empty subset of {web, app}.
    assert "ADD COLUMN IF NOT EXISTS surfaces text[] NOT NULL DEFAULT '{web,app}'" in flat
    assert "cardinality(surfaces) >= 1 AND surfaces <@ ARRAY['web', 'app']::text[]" in flat
    # v2's parameter names are the ones the service sends (else PGRST202 → fallback).
    assert ("CREATE OR REPLACE FUNCTION public.get_user_announcements_v2"
            "(p_user_id uuid, p_surface text)") in flat
    assert "p_surface = ANY (a.surfaces)" in flat
    # The deployed backend's function keeps its signature, narrowed to everywhere-messages.
    assert "CREATE OR REPLACE FUNCTION public.get_user_announcements(p_user_id uuid)" in flat
    assert "a.surfaces @> ARRAY['web', 'app']::text[]" in flat
    # Both functions service_role only.
    for sig in ("get_user_announcements(uuid)", "get_user_announcements_v2(uuid, text)"):
        assert f"REVOKE EXECUTE ON FUNCTION public.{sig} FROM PUBLIC, anon, authenticated;" in flat
        assert f"GRANT EXECUTE ON FUNCTION public.{sig} TO service_role;" in flat
    assert flat.count("BEGIN;") == 1 and flat.rstrip().count("COMMIT;") == 1
