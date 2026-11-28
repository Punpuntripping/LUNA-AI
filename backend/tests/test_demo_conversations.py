"""The shared demo conversations — «محادثة تجريبية» and «البحث الشامل»
(.claude/plans/shamil_demo_tour.md, demo_service).

Durable because every invariant here is a SECURITY boundary that fails silently:

* the allowance is keyed on the hardcoded ids, read off the STORED row — a caller
  cannot make anything a demo (no flag, header or query param is ever read);
* it is READ-only — every write path still refuses a non-owner on a demo row
  (update, visibility, feedback — one shared column —, delete, finalize, cancel,
  blog share, «حذف من الملفات», conversation update / delete / end-session);
* the free source reveal applies to a demo row only, and every other request
  takes exactly the path it took before (the paid refusal first, response for
  response) — the metering bypass migration 104 closed stays closed;
* the plan gates are lifted in the «البحث الشامل» demo ONLY — the original demo
  keeps its paid-only sources for a free plan, exactly as before;
* the «البحث الشامل» demo is behind its rollout switch (SHAMIL_DEMO_ENABLED /
  SHAMIL_DEMO_USERS): off, no non-owner reaches any of it, by any route;
* a demo is built with its OWNER's id (file text, sections, pins, angle maps) and
  never leaks the owner's other conversations (no carried angle maps).

No live DB: the shared in-memory PostgREST fake (shared/files/tests/user_files_fake.py).
All text is invented sample text.
"""
from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.deps import get_current_user, get_supabase
from backend.app.errors import ErrorCode, LunaHTTPException, luna_exception_handler
from backend.app.services import angle_maps_service as ams
from backend.app.services import conversation_service as cs
from backend.app.services import demo_service as ds
from backend.app.services import files_service as fs
from backend.app.services import wi_preview_service
from backend.app.services import workspace_service as ws
from shared.auth.jwt import AuthUser
from shared.files import flags as files_flags
from shared.files import store as files_store
from shared.files.tests.user_files_fake import FakeSupabase as _Fake
from shared.files.tests.user_files_fake import Query as _Query
from shared.quota import PAID_FEATURE_MESSAGE_AR, PaidFeatureAccess

# ---------------------------------------------------------------------------
# ids
# ---------------------------------------------------------------------------

OWNER = "32c10d30-9d2a-4d50-966a-f397c1e3efae"        # the «البحث الشامل» demo's owner
OLD_OWNER = "0f0f0f0f-0000-0000-0000-00000000000f"    # the original demo's owner
VIEWER = "11111111-1111-1111-1111-111111111111"
STRANGER = "22222222-2222-2222-2222-222222222222"

SHAMIL = ds.SHAMIL_DEMO_CONVERSATION_ID
OLD = ds.DEMO_CONVERSATION_ID
OLD_ITEM = ds.DEMO_ITEM_ID
OWNER_PRIVATE_CONV = "cccccccc-0000-0000-0000-0000000000bb"
STRANGER_CONV = "cccccccc-0000-0000-0000-0000000000aa"
VIEWER_CONV = "cccccccc-0000-0000-0000-0000000000cc"
VIEWER_CONV_2 = "cccccccc-0000-0000-0000-0000000000cd"

WI_PDF = "a3ca999c-ee69-4104-b544-8f6ac4e15b3b"         # the demo's attachment (its own file id)
WI_REPORT = "64929c4d-7d0f-4cba-a4eb-b5858eef60b0"
WI_OWNER_PRIVATE = "dddddddd-0000-0000-0000-0000000000b1"   # the owner's report, NOT in a demo
WI_OWNER_COPY = "dddddddd-0000-0000-0000-0000000000b2"      # the demo file, attached in the owner's private convo
WI_STRANGER = "dddddddd-0000-0000-0000-0000000000a1"
WI_STRANGER_PDF = "dddddddd-0000-0000-0000-0000000000a2"
WI_VIEWER = "dddddddd-0000-0000-0000-0000000000c1"

MAP_DEMO = "eeeeeeee-0000-0000-0000-00000000000d"
MAP_OWNER_PRIVATE = "eeeeeeee-0000-0000-0000-0000000000b0"
MAP_STRANGER = "eeeeeeee-0000-0000-0000-0000000000a0"

PDF_TEXT = "نص القرار الكامل كما استخرج من الملف."
STALE_TEXT = "نص قديم على العنصر"
TS = "2026-11-28T10:00:00+00:00"


# ---------------------------------------------------------------------------
# The fake + the world
# ---------------------------------------------------------------------------


class _Q(_Query):
    def order(self, col: str, desc: bool = False, **_kw: Any) -> "_Q":   # nullsfirst=…
        return super().order(col, desc)


class FakeSupabase(_Fake):
    def table(self, name: str) -> _Q:
        return _Q(self, name)


def _conv(cid: str, user: str, title: str, *, updated: str = TS, deleted: Any = None,
          starred: Any = None, case_id: Any = None) -> dict:
    return {
        "conversation_id": cid, "user_id": user, "title_ar": title, "case_id": case_id,
        "ended_at": None, "starred_at": starred, "deleted_at": deleted, "message_count": 0,
        "created_at": "2026-11-01T10:00:00+00:00", "updated_at": updated,
    }


_PDF_META = {"filename": "قرار.pdf", "mime_type": "application/pdf", "file_size_bytes": 10,
             "upload_status": "ready", "ocr_status": "done", "ocr_pages": 8, "page_count": 8}


def _item(item_id: str, conv: str, user: str, *, kind: str = "agent_search", content: str = "نص التقرير",
          wi_seq: int = 1, file_id: Any = None, metadata: Any = None, deleted: Any = None) -> dict:
    return {
        "item_id": item_id, "user_id": user, "conversation_id": conv, "case_id": None, "message_id": None,
        "wi_seq": wi_seq, "agent_family": None, "kind": kind,
        "created_by": "user" if kind in ("attachment", "note") else "agent",
        "title": "قرار.pdf" if kind == "attachment" else "تقرير", "content_md": content, "summary": None,
        "storage_path": "general/o/convos/s/qarar.pdf" if kind == "attachment" else None,
        "document_id": None, "is_visible": True, "feedback": None,
        "metadata": copy.deepcopy(metadata if metadata is not None else (_PDF_META if kind == "attachment" else {})),
        "file_id": file_id, "locked_by_agent_until": None, "created_at": TS, "updated_at": TS, "deleted_at": deleted,
    }


def world(**extra: list[dict]) -> FakeSupabase:
    convs = [
        _conv(SHAMIL, OWNER, "محادثة تجريبية — البحث الشامل"),
        _conv(OLD, OLD_OWNER, "محادثة تجريبية"),
        _conv(OWNER_PRIVATE_CONV, OWNER, "قضية خاصة بالمالك"),
        _conv(STRANGER_CONV, STRANGER, "محادثة غريب"),
        _conv(VIEWER_CONV, VIEWER, "محادثتي", updated="2026-11-27T10:00:00+00:00"),
    ]
    items = [
        _item(WI_PDF, SHAMIL, OWNER, kind="attachment", content=STALE_TEXT, file_id=WI_PDF),
        _item(WI_REPORT, SHAMIL, OWNER, wi_seq=3),
        _item(OLD_ITEM, OLD, OLD_OWNER),
        _item(WI_OWNER_PRIVATE, OWNER_PRIVATE_CONV, OWNER),
        _item(WI_OWNER_COPY, OWNER_PRIVATE_CONV, OWNER, kind="attachment", content=STALE_TEXT, file_id=WI_PDF, wi_seq=2),
        _item(WI_STRANGER, STRANGER_CONV, STRANGER),
        _item(WI_STRANGER_PDF, STRANGER_CONV, STRANGER, kind="attachment", wi_seq=2),
        _item(WI_VIEWER, VIEWER_CONV, VIEWER, kind="note", content="ملاحظتي"),
    ]
    files = [{
        "file_id": WI_PDF, "user_id": OWNER, "title": "قرار.pdf", "content_md": PDF_TEXT, "summary": None,
        "summary_source_length": None, "summary_updated_at": None, "metadata": copy.deepcopy(_PDF_META),
        "storage_path": "general/o/convos/s/qarar.pdf", "document_id": None, "origin": "chat",
        "library_hidden_at": None, "created_at": TS, "updated_at": TS, "deleted_at": None,
    }]
    tables: dict[str, list[dict]] = {"conversations": convs, "workspace_items": items, "user_files": files}
    for name, rows in extra.items():
        tables[name] = tables.get(name, []) + rows
    return FakeSupabase(**tables)


@pytest.fixture(autouse=True)
def _switches():
    files_flags.reset_probe()
    with files_flags.override(read=False, write=False):
        yield
    files_flags.reset_probe()


@pytest.fixture(autouse=True)
def shamil_switch(monkeypatch):
    """The «البحث الشامل» rollout switch. ON for everybody by default here (the
    tests of what a shared demo serves); the switch tests set it."""
    state: dict[str, Any] = {"on": True, "users": None}

    def settings():
        return SimpleNamespace(SHAMIL_DEMO_ENABLED=state["on"], SHAMIL_DEMO_USERS=state["users"])

    monkeypatch.setattr(ds, "get_settings", settings)
    return state


@pytest.fixture
def who(monkeypatch):
    """The signed-in caller's ``users.user_id`` — one lookup for every module."""
    from backend.app.api import blog as blog_api
    from backend.app.api import files as files_api
    from backend.app.api import workspace as workspace_api
    from backend.app.services import paid_features

    state = {"user": VIEWER}

    def lookup(_sb, _auth):
        return state["user"]

    for mod in (ws, cs, workspace_api, files_api, blog_api, paid_features):
        monkeypatch.setattr(mod, "get_user_id", lookup)
    return state


@pytest.fixture
def plan(monkeypatch, who):
    """The caller's plan: ``plan["paid"] = True`` for a priced plan."""
    from backend.app.services import paid_features

    state = {"paid": False}

    async def access(_sb, _user_id):
        return PaidFeatureAccess(allowed=state["paid"], plan_id="pro" if state["paid"] else "free")

    monkeypatch.setattr(paid_features, "paid_feature_access", access)
    return state


def _client(sb: FakeSupabase, *routers: Any) -> TestClient:
    app = FastAPI()
    for r in routers:
        app.include_router(r, prefix="/api/v1")
    app.add_exception_handler(LunaHTTPException, luna_exception_handler)
    app.dependency_overrides[get_current_user] = lambda: AuthUser(
        auth_id="auth-caller", email="a@b.com", role="authenticated"
    )
    app.dependency_overrides[get_supabase] = lambda: sb
    return TestClient(app)


def _snapshot(sb: FakeSupabase) -> dict:
    """Every stored row (a read of an unknown table adds an empty list — not a write)."""
    return {name: copy.deepcopy(rows) for name, rows in sb.tables.items() if rows}


# ===========================================================================
# 1. The predicates
# ===========================================================================


def test_the_map_holds_both_demos_in_sidebar_order():
    assert list(ds.DEMO_CONVERSATIONS.items()) == [(SHAMIL, "shamil"), (OLD, "workspace")]
    assert SHAMIL == "eec19452-5efc-4953-9587-322c12194342"
    assert OLD == "f4804262-da8c-45eb-87c2-911025377d13"
    assert OLD_ITEM == "ac478719-4897-48ee-a844-30bbb482da27"
    with pytest.raises(TypeError):
        ds.DEMO_CONVERSATIONS[VIEWER_CONV] = "shamil"   # read-only at runtime


@pytest.mark.parametrize("value, key", [
    (SHAMIL, "shamil"), (SHAMIL.upper(), "shamil"), (f"  {SHAMIL} ", "shamil"),
    (OLD, "workspace"), (OLD.upper(), "workspace"),
    (VIEWER_CONV, None), (OLD_ITEM, None), ("", None), (None, None), ("shamil", None), ("workspace", None),
])
def test_demo_key_and_is_demo_conversation(value, key):
    assert ds.demo_key(value) == key
    assert ds.is_demo_conversation(value) is (key is not None)


def test_is_demo_item_is_the_old_fixture_only():
    assert ds.is_demo_item(OLD_ITEM) and ds.is_demo_item(OLD_ITEM.upper())
    assert not ds.is_demo_item(WI_REPORT) and not ds.is_demo_item(None) and not ds.is_demo_item("")


def test_is_demo_row_reads_only_the_rows_own_ids():
    assert ds.is_demo_row({"item_id": WI_REPORT, "conversation_id": SHAMIL})
    assert ds.is_demo_row({"item_id": WI_PDF, "conversation_id": SHAMIL.upper()})
    assert ds.is_demo_row({"item_id": "x", "conversation_id": OLD})
    assert ds.is_demo_row({"item_id": OLD_ITEM, "conversation_id": None})      # the old fixture
    assert not ds.is_demo_row({"item_id": WI_STRANGER, "conversation_id": STRANGER_CONV})
    assert not ds.is_demo_row(None) and not ds.is_demo_row({})
    # Nothing but the two ids is ever read — a row that "says" it is a demo is not.
    assert not ds.is_demo_row({
        "item_id": WI_VIEWER, "conversation_id": VIEWER_CONV,
        "is_demo": True, "demo_key": "shamil", "demo": True, "metadata": {"demo": True},
    })


def test_the_preview_lock_exemption_is_the_same_rule():
    for row in ({"item_id": WI_REPORT, "conversation_id": SHAMIL}, {"item_id": OLD_ITEM},
                {"item_id": WI_STRANGER, "conversation_id": STRANGER_CONV}):
        assert wi_preview_service._is_demo(row) is ds.is_demo_row(row)


# ===========================================================================
# 2. Conversations — the sidebar list, the detail, the writes
# ===========================================================================


def test_a_non_owner_gets_every_demo_first_in_the_fixed_order(who):
    out = cs.list_conversations(world(), "auth-caller")
    convs = out["conversations"]
    assert [c["conversation_id"] for c in convs] == [SHAMIL, OLD, VIEWER_CONV]
    assert [c["demo_key"] for c in convs] == ["shamil", "workspace", None]
    assert [c["is_demo"] for c in convs] == [True, True, False]
    assert out["total"] == 3 and out["has_more"] is False


def test_has_more_comes_from_the_raw_count(who):
    sb = world(conversations=[_conv(VIEWER_CONV_2, VIEWER, "ثانية", updated="2026-11-26T10:00:00+00:00")])
    out = cs.list_conversations(sb, "auth-caller", limit=1)
    assert [c["conversation_id"] for c in out["conversations"]] == [SHAMIL, OLD, VIEWER_CONV]
    assert out["total"] == 2 + 2 and out["has_more"] is True


def test_a_demo_owner_sees_their_demo_once_as_their_own(who):
    who["user"] = OWNER
    convs = cs.list_conversations(world(), "auth-caller")["conversations"]
    ids = [c["conversation_id"] for c in convs]
    assert ids[0] == OLD and ids.count(SHAMIL) == 1        # only the OTHER demo is prepended
    own = next(c for c in convs if c["conversation_id"] == SHAMIL)
    assert own["demo_key"] == "shamil" and own["is_demo"] is True


def test_demos_ride_only_the_plain_first_page(who):
    sb = world()
    assert all(not c["is_demo"] for c in cs.list_conversations(sb, "a", offset=1)["conversations"])
    assert all(not c["is_demo"] for c in cs.list_conversations(sb, "a", starred=True)["conversations"])
    assert cs.list_conversations(sb, "a", case_id="99999999-0000-0000-0000-000000000000")["conversations"] == []


def test_a_deleted_demo_is_not_prepended_and_a_failed_lookup_is_no_demo(who):
    sb = world()
    sb.tables["conversations"][0]["deleted_at"] = TS                 # the shamil demo
    assert [c["conversation_id"] for c in cs.list_conversations(sb, "a")["conversations"]] == [OLD, VIEWER_CONV]

    class _Boom:
        def table(self, _name):
            raise RuntimeError("down")

    assert cs._fetch_demo_conversations(_Boom()) == []


def test_the_detail_reads_both_demos_for_anyone_but_nothing_else(who):
    sb = world()
    assert cs.get_conversation(sb, "a", SHAMIL)["demo_key"] == "shamil"
    assert cs.get_conversation(sb, "a", OLD)["demo_key"] == "workspace"
    with pytest.raises(LunaHTTPException) as e:
        cs.get_conversation(sb, "a", STRANGER_CONV)
    assert e.value.status_code == 404


def test_conversation_writes_refuse_a_non_owner_of_a_demo(who):
    sb = world()
    before = _snapshot(sb)
    for call in (
        lambda: cs.update_conversation(sb, "a", SHAMIL, title_ar="عنوان مخترق"),
        lambda: cs.update_conversation(sb, "a", SHAMIL, starred=True),
        lambda: cs.delete_conversation(sb, "a", SHAMIL),
        lambda: cs.end_session(sb, "a", SHAMIL),
        lambda: cs.delete_conversation(sb, "a", OLD),
    ):
        with pytest.raises(LunaHTTPException) as e:
            call()
        assert e.value.status_code == 404
    assert _snapshot(sb) == before and sb.updates == []


def test_the_payloads_carry_demo_key():
    from backend.app.api import conversations as conv_api

    base = {"conversation_id": SHAMIL, "created_at": TS, "updated_at": TS}
    summary = conv_api._to_conversation_summary(cs._enrich_conversation(dict(base)))
    detail = conv_api._to_conversation_detail(cs._enrich_conversation(dict(base)))
    assert summary.demo_key == detail.demo_key == "shamil" and summary.is_demo and detail.is_demo
    plain = conv_api._to_conversation_summary(cs._enrich_conversation({**base, "conversation_id": VIEWER_CONV}))
    assert plain.demo_key is None and plain.is_demo is False
    assert plain.model_dump(mode="json")["demo_key"] is None             # always present on the wire


# ===========================================================================
# 3. Workspace items — read for anyone, write for the owner only
# ===========================================================================


def test_a_non_owner_reads_every_demo_row_and_nothing_else(who):
    sb = world()
    for iid in (WI_PDF, WI_REPORT, OLD_ITEM):
        assert ws.get_workspace_item(sb, "a", iid)["item_id"] == iid
    for iid in (WI_STRANGER, WI_STRANGER_PDF, WI_OWNER_PRIVATE, WI_OWNER_COPY):
        with pytest.raises(LunaHTTPException) as e:
            ws.get_workspace_item(sb, "a", iid)
        assert e.value.status_code == 404
    assert ws.get_workspace_item(sb, "a", WI_VIEWER)["item_id"] == WI_VIEWER   # own row as before


def test_the_owner_path_is_one_owner_scoped_read(who):
    sb = world()
    ws.get_workspace_item(sb, "a", WI_VIEWER)
    assert [t for t, _c in sb.selects] == ["workspace_items"]          # no demo lookup for a found row


def test_a_demo_row_and_list_are_overlaid_with_the_owners_file(who):
    sb = world()
    with files_flags.override(read=True):
        one = ws.get_workspace_item(sb, "a", WI_PDF, text_corrections=True)
        items, total = ws.list_workspace_items_by_conversation(sb, "a", SHAMIL)
    assert one["content_md"] == PDF_TEXT                                 # the owner's file, not the stale copy
    assert {i["item_id"] for i in items} == {WI_PDF, WI_REPORT} and total == 2
    assert next(i for i in items if i["item_id"] == WI_PDF)["content_md"] == PDF_TEXT


def test_the_demo_list_is_the_owners_items_only(who):
    planted = _item("ffffffff-0000-0000-0000-0000000000ff", SHAMIL, STRANGER, wi_seq=9)
    items, total = ws.list_workspace_items_by_conversation(world(workspace_items=[planted]), "a", SHAMIL)
    assert {i["item_id"] for i in items} == {WI_PDF, WI_REPORT} and total == 2


def test_a_non_demo_conversation_list_is_unchanged(who):
    items, _ = ws.list_workspace_items_by_conversation(world(), "a", STRANGER_CONV)
    assert items == []                                                    # somebody else's: nothing
    items, _ = ws.list_workspace_items_by_conversation(world(), "a", VIEWER_CONV)
    assert [i["item_id"] for i in items] == [WI_VIEWER]


@pytest.mark.parametrize("write_on", [False, True], ids=["write-off", "write-on"])
def test_every_workspace_write_refuses_a_non_owner_on_a_demo_row(who, monkeypatch, write_on):
    from backend.app.services import upload_session_service

    # Make the refusal the GATE's, not a side effect: storage "verifies", the demo
    # attachment is mid-upload (so finalize would have written), settings resolve.
    monkeypatch.setattr(upload_session_service, "verify_finalize", lambda *_a, **_k: None)
    monkeypatch.setattr(upload_session_service, "cancel_storage_object", lambda *_a, **_k: None)
    monkeypatch.setattr(ws, "get_settings", lambda: SimpleNamespace(STORAGE_BUCKET_DOCUMENTS="documents"))
    sb = world()
    pdf = next(r for r in sb.tables["workspace_items"] if r["item_id"] == WI_PDF)
    pdf["metadata"] = {**_PDF_META, "upload_status": "uploading", "declared_size_bytes": 10,
                       "declared_mime_type": "application/pdf"}
    before = _snapshot(sb)

    with files_flags.override(read=write_on, write=write_on):
        for iid in (WI_PDF, WI_REPORT, OLD_ITEM):
            for call in (
                lambda: ws.update_workspace_item(sb, "a", iid, title="عنوان"),
                lambda: ws.update_workspace_item(sb, "a", iid, content_md="نص بديل"),
                lambda: ws.update_visibility(sb, "a", iid, is_visible=False),
                lambda: ws.update_feedback(sb, "a", iid, feedback="up"),
                lambda: ws.delete_workspace_item(sb, "a", iid),
                lambda: ws.finalize_attachment_upload(sb, "a", iid),
            ):
                with pytest.raises(LunaHTTPException) as e:
                    call()
                assert e.value.status_code == 404, (iid, e.value.detail)
            assert ws.cancel_attachment_upload(sb, "a", iid) is None     # "already gone" — idempotent no-op

    assert _snapshot(sb) == before
    assert sb.updates == [] and sb.rpcs == []


def test_the_owner_still_writes_their_demo(who, monkeypatch):
    who["user"] = OWNER
    sb = world()
    assert ws.update_visibility(sb, "a", WI_REPORT, is_visible=False)["is_visible"] is False
    assert ws.update_feedback(sb, "a", WI_REPORT, feedback="down")["feedback"] == "down"


def test_the_demo_probe_never_raises_and_answers_only_demo_rows():
    sb = world()
    assert ws.demo_item_row(sb, WI_REPORT, VIEWER)["item_id"] == WI_REPORT
    assert ws.demo_item_row(sb, OLD_ITEM, VIEWER)["item_id"] == OLD_ITEM
    assert ws.demo_item_row(sb, WI_STRANGER, VIEWER) is None
    assert ws.demo_item_row(sb, WI_OWNER_PRIVATE, VIEWER) is None
    assert ws.demo_item_row(sb, "not-a-uuid", VIEWER) is None and ws.demo_item_row(sb, None, VIEWER) is None
    sb.fail_tables.add("workspace_items")
    assert ws.demo_item_row(sb, WI_REPORT, VIEWER) is None
    gone = world()
    next(r for r in gone.tables["workspace_items"] if r["item_id"] == WI_REPORT)["deleted_at"] = TS
    assert ws.demo_item_row(gone, WI_REPORT, VIEWER) is None


# ===========================================================================
# 4. The workspace routes — references, the reveal, file refs, /file, share
# ===========================================================================


def _no_preview(monkeypatch):
    from backend.app.api import workspace as workspace_api

    async def none(_sb, _row):
        return None

    monkeypatch.setattr(workspace_api.wi_preview_service, "preview_for", none)


REFS = [{"n": 1, "ref_id": "reg:aaaa", "title": "نظام العمل", "has_source": True}]


def test_references_are_full_on_a_demo_row_for_a_free_plan(monkeypatch, plan):
    from backend.app.api import workspace as workspace_api

    async def refs(_sb, _iid, used_only=False):
        return copy.deepcopy(REFS)

    monkeypatch.setattr(workspace_api, "fetch_item_references_payload", refs)
    _no_preview(monkeypatch)
    sb = world()
    c = _client(sb, workspace_api.router)
    res = c.get(f"/api/v1/workspace/{WI_REPORT}/references")
    assert res.status_code == 200 and res.json() == {"references": REFS}
    # The original demo keeps the paid lock, as before (open in «البحث الشامل» only).
    assert c.get(f"/api/v1/workspace/{OLD_ITEM}/references").json() == {"references": [], "paid_locked_count": 1}
    # Unchanged elsewhere: a free plan on its own item sees the count only…
    sb.tables["workspace_items"].append(_item("dddddddd-0000-0000-0000-0000000000c2", VIEWER_CONV, VIEWER))
    res = c.get("/api/v1/workspace/dddddddd-0000-0000-0000-0000000000c2/references")
    assert res.json() == {"references": [], "paid_locked_count": 1}
    # …and somebody else's item is the same 404 as ever.
    assert c.get(f"/api/v1/workspace/{WI_STRANGER}/references").status_code == 404
    plan["paid"] = True
    assert c.get("/api/v1/workspace/dddddddd-0000-0000-0000-0000000000c2/references").json() == {"references": REFS}


@pytest.fixture
def reveal(monkeypatch, plan):
    """The reveal route on the fake DB, with the corpus side stubbed and every
    meter / shelf call recorded."""
    from agents.deep_search_v4.source_viewer import ChunkSourceView
    from backend.app.api import workspace as workspace_api
    from backend.app.middleware.route_limits import library_rate_limit
    from backend.app.services.library_service import AccessDecision
    from backend.app.services.reference_resolver import ResolvedRef

    calls: dict[str, list] = {"resolve_access": [], "record_use": []}

    async def ref_row(_sb, item_id, n):
        return {"n": n, "ref_id": "reg:aaaa", "domain": "regulations", "item_id": "aaaa", "wi_id": item_id}

    async def resolve(_sb, _ref_id, **_kw):
        return ResolvedRef(content_type="regulation", content_id="reg-1", title="نظام العمل")

    async def build(_sb, _row):
        return ChunkSourceView(title="نظام العمل", content="النص الكامل", regulation_title="نظام العمل")

    async def resolve_access(_sb, user_id, ctype, cid, **kw):
        calls["resolve_access"].append((user_id, ctype, cid, kw.get("surface")))
        return AccessDecision(may_unlock=True, charged=True, reason="granted", cost=1, used=1, limit=10)

    async def record_use(_sb, user_id, ctype, cid):
        calls["record_use"].append((user_id, ctype, cid))

    async def no_page(_sb, _resolved):
        return None

    monkeypatch.setattr(workspace_api, "fetch_reference_row", ref_row)
    monkeypatch.setattr(workspace_api, "resolve_ref", resolve)
    monkeypatch.setattr(workspace_api, "build_reference_source_view", build)
    monkeypatch.setattr(workspace_api.library_service, "resolve_access", resolve_access)
    monkeypatch.setattr(workspace_api, "_record_library_use", record_use)
    monkeypatch.setattr(workspace_api, "_library_page_url", no_page)
    _no_preview(monkeypatch)

    def make(sb: FakeSupabase) -> TestClient:
        c = _client(sb, workspace_api.router)
        c.app.dependency_overrides[library_rate_limit] = lambda: None
        return c

    return SimpleNamespace(make=make, calls=calls, plan=plan)


def _src(iid: str) -> str:
    return f"/api/v1/workspace/{iid}/references/1/source"


def test_a_free_plan_reveals_a_shamil_source_free_unmetered_unshelved(reveal):
    c = reveal.make(world())
    res = c.get(_src(WI_REPORT))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["source_view"]["content"] == "النص الكامل"
    assert body["unlocked"]["charged"] is False and body["unlocked"]["reason"] == "open"
    assert body["balance"] is None and res.headers["cache-control"] == "private, no-store"
    assert reveal.calls == {"resolve_access": [], "record_use": []}


def test_the_original_demo_keeps_the_paid_gate_for_a_free_plan(reveal):
    res = reveal.make(world()).get(_src(OLD_ITEM))
    assert res.status_code == 403, res.text
    assert res.json()["error"]["code"] == ErrorCode.PAID_PLAN_REQUIRED.value
    assert reveal.calls == {"resolve_access": [], "record_use": []}


@pytest.mark.parametrize("iid", [WI_REPORT, OLD_ITEM])
def test_a_paid_plan_on_a_demo_row_is_free_too(reveal, iid):
    reveal.plan["paid"] = True
    res = reveal.make(world()).get(_src(iid))
    assert res.status_code == 200 and res.json()["unlocked"]["reason"] == "open"
    assert reveal.calls == {"resolve_access": [], "record_use": []}


@pytest.mark.parametrize("iid", [WI_VIEWER, WI_STRANGER, WI_OWNER_PRIVATE, "not-a-uuid"])
def test_a_free_plan_off_the_demo_gets_the_very_same_paid_refusal(reveal, iid):
    """The paid gate is still FIRST for every non-demo request: own item, somebody
    else's (403, not 404 — as before), even a malformed id. A request flag can't help."""
    c = reveal.make(world())
    for res in (
        c.get(_src(iid)),
        c.get(_src(iid) + "?demo=true&demo_key=shamil", headers={"X-Demo": "1", "X-Demo-Key": "shamil"}),
    ):
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == PAID_FEATURE_MESSAGE_AR["sources"]
        assert res.json()["error"]["code"] == ErrorCode.PAID_PLAN_REQUIRED.value
    assert reveal.calls == {"resolve_access": [], "record_use": []}


def test_a_paid_plan_off_the_demo_is_metered_and_shelved_as_before(reveal):
    reveal.plan["paid"] = True
    c = reveal.make(world())
    res = c.get(_src(WI_VIEWER))
    assert res.status_code == 200 and res.json()["unlocked"]["charged"] is True
    assert reveal.calls["resolve_access"] == [(VIEWER, "regulation", "reg-1", "reference")]
    assert reveal.calls["record_use"] == [(VIEWER, "regulation", "reg-1")]
    assert c.get(_src(WI_STRANGER)).status_code == 404                    # IDOR guard unchanged


def test_file_refs_of_a_demo_report_read_with_the_owners_id(monkeypatch, who):
    from backend.app.api import workspace as workspace_api

    seen: dict[str, Any] = {}

    def list_refs(_sb, item_id, owner):
        seen["list"] = (item_id, owner)
        return [{"n": 1, "ref_id": "F1·S19"}]

    def section(_sb, item_id, ref_id, *, owner_user_id, caller_user_id):
        seen["section"] = (item_id, ref_id, owner_user_id, caller_user_id)
        return {"ref_id": ref_id, "content_md": "نص القسم", "files_item_id": None}

    monkeypatch.setattr(workspace_api.file_refs_service, "list_file_refs", list_refs)
    monkeypatch.setattr(workspace_api.file_refs_service, "file_ref_section", section)
    c = _client(world(), workspace_api.router)
    assert c.get(f"/api/v1/workspace/{WI_REPORT}/file-refs").status_code == 200
    assert seen["list"] == (WI_REPORT, OWNER)
    assert c.get(f"/api/v1/workspace/{WI_REPORT}/file-refs/F1S19/section").status_code == 200
    assert seen["section"] == (WI_REPORT, "F1S19", OWNER, VIEWER)       # «افتح الملف» stays owner-only
    seen.clear()
    assert c.get(f"/api/v1/workspace/{WI_STRANGER}/file-refs").status_code == 404
    assert seen == {}


def test_the_original_pdf_of_a_demo_attachment_opens_for_anyone(monkeypatch, who):
    from backend.app.api import workspace as workspace_api

    signed: list = []

    def sign(_bucket, path, **_kw):
        signed.append(path)
        return "https://signed.example/qarar.pdf"

    monkeypatch.setattr(workspace_api, "get_signed_url", sign)
    monkeypatch.setattr(workspace_api, "get_settings", lambda: SimpleNamespace(STORAGE_BUCKET_DOCUMENTS="documents"))
    c = _client(world(), workspace_api.router)
    res = c.get(f"/api/v1/workspace/{WI_PDF}/file")
    assert res.status_code == 200 and res.json()["url"] == "https://signed.example/qarar.pdf"
    assert c.get(f"/api/v1/workspace/{WI_STRANGER_PDF}/file").status_code == 404
    assert c.get(f"/api/v1/workspace/{WI_OWNER_COPY}/file").status_code == 404   # the owner's private copy
    assert signed == ["general/o/convos/s/qarar.pdf"]


def test_a_non_owner_cannot_publish_a_demo_item(monkeypatch, who):
    from backend.app.api import blog as blog_api

    async def not_locked(*_a, **_k):
        return None

    async def past_the_guard(*_a, **_k):
        raise RuntimeError("past the demo guard")

    monkeypatch.setattr(blog_api.wi_preview_service, "refuse_if_locked", not_locked)
    monkeypatch.setattr(blog_api, "fetch_item_references_payload", past_the_guard)
    sb = world()
    before = _snapshot(sb)
    c = _client(sb, blog_api.router)
    for iid in (WI_REPORT, OLD_ITEM):
        res = c.post(f"/api/v1/workspace/{iid}/share", json={"question_text": "ما هو البحث الشامل؟"})
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == "لا يمكن نشر عنصر من المحادثة التجريبية"
    assert _snapshot(sb) == before
    # The owner is not turned away by the demo guard.
    who["user"] = OWNER
    with pytest.raises(RuntimeError, match="past the demo guard"):
        c.post(f"/api/v1/workspace/{WI_REPORT}/share", json={"question_text": "سؤال"})


# ===========================================================================
# 5. Messages — no free-plan strip inside a demo
# ===========================================================================


@pytest.mark.parametrize("conv, kept", [(SHAMIL, True), (OLD, False), (VIEWER_CONV, False)])
def test_message_sources_are_not_stripped_in_a_demo(monkeypatch, conv, kept):
    from backend.app.api import messages as messages_api

    def list_messages(_sb, _auth, conversation_id, **_kw):
        return {"messages": [{"message_id": "m1", "conversation_id": conversation_id,
                              "metadata": {"quote_refs": [{"n": 1}], "library_links": [{"n": 1}], "x": 1}}],
                "has_more": False}

    async def free(_sb, _auth):
        return PaidFeatureAccess(allowed=False, plan_id="free")

    monkeypatch.setattr(messages_api.message_service, "list_messages", list_messages)
    monkeypatch.setattr(messages_api.message_service, "conversation_run_active", lambda _c: False)
    monkeypatch.setattr(messages_api, "access_for_auth_id", free)
    out = asyncio.run(messages_api.list_messages(
        conversation_id=conv, limit=50, before=None,
        user=AuthUser(auth_id="a", email="a@b.com", role="authenticated"), supabase=object(),
    ))
    meta = out["messages"][0]["metadata"]
    assert ("quote_refs" in meta and "library_links" in meta) is kept and meta["x"] == 1


# ===========================================================================
# 6. Files — GET /files/{item_id} for a demo attachment
# ===========================================================================


def _seg(seq: int, value: str, what: str, start: int, end: int) -> dict:
    return {"item_id": WI_PDF, "seq": seq, "from_p": seq, "to_p": seq, "page_from": seq, "page_to": seq,
            "char_start": start, "char_end": end, "label": "x", "value": value, "what": what,
            "content_md": f"نص القسم {seq}", "owner_class": "court", "owner": "الدائرة", "brought_by": None}


def _files_world(text: str, *, item_text: str | None = None) -> FakeSupabase:
    """The demo attachment with a fresh 3-section map of ``text`` (the owner's).
    ``item_text`` — the item's own (stale) copy, when the file is read from
    ``user_files``; else the item carries ``text`` (the items path reads it)."""
    sb = world(
        attachment_segment_maps=[{"item_id": WI_PDF, "user_id": OWNER, "content_chars": len(text),
                                  "documents_in_file": []}],
        attachment_segments=[_seg(1, "boilerplate", "ترويسة", 0, 5), _seg(2, "core", "الوقائع", 5, 20),
                             _seg(3, "core", "المنطوق", 20, len(text))],
    )
    for r in sb.tables["workspace_items"]:
        if r["item_id"] == WI_PDF:
            r["content_md"] = text if item_text is None else item_text
    for f in sb.tables["user_files"]:
        f["content_md"] = text
    return sb


@pytest.fixture
def files_switches(monkeypatch):
    """«الملفات» / «الخيوط» / pinned texts switches: OFF for everybody but the
    demo OWNER (who is on the pinned-texts list) — the viewer has nothing on."""
    state = {"my_files": False, "angle": False}

    def settings():
        return SimpleNamespace(
            MY_FILES_ENABLED=state["my_files"], MY_FILES_USERS=None,
            ANGLE_MAP_UI_ENABLED=state["angle"], ANGLE_MAP_UI_USERS=None,
            FILE_PINNED_TEXTS_UI_ENABLED=True, FILE_PINNED_TEXTS_UI_USERS=OWNER,
        )

    monkeypatch.setattr(fs, "get_settings", settings)
    monkeypatch.setattr(ams, "get_settings", settings)
    monkeypatch.setattr(fs, "edits_enabled", lambda _u: False)
    return state


@pytest.fixture
def pins(monkeypatch):
    from agents.memory.citation_pins import store as pins_store

    calls: list = []

    def load_pins(_sb, item_ids, *, user_id=None):
        ids = [str(i) for i in item_ids]
        calls.append((ids, user_id))
        pin = SimpleNamespace(article_id="art-1", char_start=10, char_end=19,
                              title="المادة 1 من نظام المرافعات", text="النص الرسمي.")
        return {ids[0]: [pin]}

    monkeypatch.setattr(pins_store, "load_pins", load_pins)
    return calls


@pytest.mark.parametrize("read_on", [False, True], ids=["items", "files-read"])
def test_a_demo_attachment_is_built_with_the_owners_id(files_switches, pins, read_on):
    text = PDF_TEXT if read_on else STALE_TEXT * 3
    # files-read: the item keeps a stale copy — the text must come from the OWNER's file.
    sb = _files_world(text, item_text=STALE_TEXT if read_on else None)
    with files_flags.override(read=read_on):
        detail = fs.get_demo_library_file(sb, VIEWER, WI_PDF)
    assert detail is not None and detail["item_id"] == WI_PDF and detail["conversation_id"] == SHAMIL
    assert detail["content_md"] == text
    assert [s["what"] for s in detail["sections"]] == ["الوقائع", "المنطوق"]
    # The owner's pins, under the OWNER's switch (the viewer is on no list).
    assert pins == [([WI_PDF], OWNER)]
    assert detail["sections"][0]["pinned_texts"][0]["article_id"] == "art-1"
    # Owner-only fields dropped.
    assert detail["copies"] == 1 and detail["reattach_advised"] is False and "file_id" not in detail
    from backend.app.models.responses import LibraryFileDetail

    assert "file_id" not in LibraryFileDetail.model_validate(detail).model_dump(mode="json")


def test_the_demo_file_probe_answers_nothing_else(files_switches, pins):
    sb = _files_world(STALE_TEXT * 3)
    assert fs.get_demo_library_file(sb, VIEWER, WI_STRANGER_PDF) is None   # somebody else's file
    assert fs.get_demo_library_file(sb, VIEWER, WI_OWNER_COPY) is None     # the owner's private copy
    assert fs.get_demo_library_file(sb, VIEWER, WI_REPORT) is None         # a demo row, not an attachment
    assert fs.get_demo_library_file(sb, OWNER, WI_PDF) is None             # the owner reads it as their own
    assert fs.get_demo_library_file(sb, VIEWER, "not-a-uuid") is None
    next(r for r in sb.tables["workspace_items"] if r["item_id"] == WI_PDF)["deleted_at"] = TS
    assert fs.get_demo_library_file(sb, VIEWER, WI_PDF) is None
    assert pins == []


@pytest.mark.parametrize("my_files", [False, True], ids=["files-off", "files-on"])
def test_the_files_routes_serve_the_demo_attachment_only(files_switches, pins, who, my_files):
    from backend.app.api import files as files_api

    files_switches["my_files"] = my_files
    sb = _files_world(STALE_TEXT * 3)
    c = _client(sb, files_api.router)
    res = c.get(f"/api/v1/files/{WI_PDF}")
    assert res.status_code == 200, res.text
    assert res.headers["Cache-Control"] == "private, no-store" and res.json()["sections"]
    for iid in (WI_STRANGER_PDF, WI_OWNER_COPY):
        res = c.get(f"/api/v1/files/{iid}")
        assert res.status_code == 404
        assert res.json()["error"]["code"] == ("DOC_NOT_FOUND" if my_files else "FEATURE_OFF")
    # «حذف من الملفات» is a write: never on somebody else's demo file.
    before = _snapshot(sb)
    assert c.delete(f"/api/v1/files/{WI_PDF}").status_code == 404
    assert _snapshot(sb) == before and sb.updates == [] and sb.rpcs == []


# ===========================================================================
# 7. Angle maps («الخيوط») of the demo
# ===========================================================================

SEGMENTED_AT = "2026-11-20T10:00:00+00:00"


def _member(map_id: str, item_id: str) -> dict:
    return {"map_id": map_id, "item_id": item_id, "doc_index": 1, "content_chars": 1000,
            "segment_prompt_version": "seg-v5.2", "paragraph_rule_version": "v2-sentence-500j-1200",
            "segmented_at": SEGMENTED_AT}


def _maps_world() -> FakeSupabase:
    return world(
        attachment_angle_maps=[
            {"map_id": MAP_DEMO, "user_id": OWNER, "conversation_id": SHAMIL, "message_id": None,
             "created_at": "2026-11-28T09:00:00+00:00"},
            {"map_id": MAP_OWNER_PRIVATE, "user_id": OWNER, "conversation_id": OWNER_PRIVATE_CONV,
             "message_id": None, "created_at": "2026-11-28T11:00:00+00:00"},
            {"map_id": MAP_STRANGER, "user_id": STRANGER, "conversation_id": STRANGER_CONV, "message_id": None,
             "created_at": "2026-11-28T08:00:00+00:00"},
        ],
        attachment_angle_map_items=[_member(MAP_DEMO, WI_PDF), _member(MAP_OWNER_PRIVATE, WI_OWNER_COPY),
                                    _member(MAP_STRANGER, WI_STRANGER_PDF)],
        attachment_angles=[{"map_id": MAP_DEMO, "seq": i, "kind": "strengthen"} for i in range(1, 8)]
        + [{"map_id": MAP_OWNER_PRIVATE, "seq": 1, "kind": "attack"}],
    )


@pytest.fixture
def maps(monkeypatch, files_switches, pins):
    seen: dict[str, list] = {"headers": [], "segments": [], "fresh": []}

    def headers(_sb, ids, user_id=None):
        seen["headers"].append(user_id)
        return {i: {"item_id": i, "prompt_version": "seg-v5.2", "paragraph_rule_version": "v2-sentence-500j-1200",
                    "content_chars": 1000, "created_at": SEGMENTED_AT} for i in ids}

    def segment_maps(_sb, ids, user_id=None):
        seen["segments"].append(user_id)
        return {i: {"segments": [{"seq": 1, "from_p": 1, "to_p": 1, "page_from": 1, "page_to": 1,
                                  "char_start": 0, "char_end": 9, "label": "x", "value": "core",
                                  "what": "منطوق القرار", "content_md": "نص المنطوق", "owner_class": "court",
                                  "owner": "الدائرة", "brought_by": None}]} for i in ids}

    def stored_for(head: dict, member: str) -> dict:
        return {"map": {**head, "prompt_version": "angles-v5", "client": {"side": "claimant", "party": "المدعي",
                                                                          "confidence": "clear"},
                        "gaps": [], "left_out": []},
                "items": [{"map_id": head["map_id"], "item_id": member, "doc_index": 1}],
                "angles": [{"seq": 1, "kind": "strengthen", "strength": "strong", "for_side": "claimant",
                            "title": "وجه", "argument": "حجة", "sections": ["D1.S1"]}]}

    def fresh(sb, item_id):
        seen["fresh"].append(item_id)
        link = next(m for m in sb.tables["attachment_angle_map_items"] if m["item_id"] == item_id)
        head = next(h for h in sb.tables["attachment_angle_maps"] if h["map_id"] == link["map_id"])
        return stored_for(dict(head), item_id)

    monkeypatch.setattr(ams, "segment_headers", headers)
    monkeypatch.setattr(ams, "load_segment_maps", segment_maps)
    monkeypatch.setattr(ams, "load_fresh_angle_map_for_item", fresh)
    monkeypatch.setattr(files_store, "content_chars_for_items", lambda _sb, ids, user_id=None: {})
    return seen


def test_the_demo_lists_only_its_own_maps_never_the_owners_carried_ones(maps, monkeypatch):
    from agents.utils import angle_map_flags

    monkeypatch.setattr(angle_map_flags, "library_file_maps_enabled", lambda _u: True)
    sb = _maps_world()
    with files_flags.override(read=True):
        owners_view = [m["map_id"] for m in ams.list_angle_maps(sb, OWNER, SHAMIL)]
        demo = ams.list_demo_angle_maps(sb, VIEWER, SHAMIL)
    # The owner's own list of the demo carries a map of their PRIVATE conversation…
    assert MAP_OWNER_PRIVATE in owners_view and MAP_DEMO in owners_view
    # …the demo never does: only the maps made in the demo conversation.
    assert [m["map_id"] for m in demo] == [MAP_DEMO]
    assert demo[0]["angle_count"] == 7 and demo[0]["conversation_title"] == "محادثة تجريبية — البحث الشامل"
    assert set(maps["headers"]) == {OWNER}                                   # built with the owner's id


def test_the_demo_map_list_is_none_off_the_demo_or_for_its_owner(maps):
    sb = _maps_world()
    assert ams.list_demo_angle_maps(sb, VIEWER, STRANGER_CONV) is None
    assert ams.list_demo_angle_maps(sb, VIEWER, OWNER_PRIVATE_CONV) is None
    assert ams.list_demo_angle_maps(sb, OWNER, SHAMIL) is None
    assert ams.list_demo_angle_maps(sb, VIEWER, OLD) == []                   # a demo with no maps
    sb.tables["conversations"][0]["deleted_at"] = TS
    assert ams.list_demo_angle_maps(sb, VIEWER, SHAMIL) is None


def test_a_demo_map_reads_for_anyone_with_the_owners_id(maps):
    sb = _maps_world()
    m = ams.get_angle_map(sb, VIEWER, MAP_DEMO)
    assert m is not None and m["map_id"] == MAP_DEMO and m["conversation_id"] == SHAMIL
    assert m["sections"][0]["content_md"] == "نص المنطوق"
    assert maps["segments"] == [OWNER]
    assert ams.get_angle_map(sb, VIEWER, MAP_STRANGER) is None
    assert ams.get_angle_map(sb, VIEWER, MAP_OWNER_PRIVATE) is None          # the owner's private map
    # demo_only: a demo map of somebody else, nothing else.
    assert ams.get_angle_map(sb, VIEWER, MAP_DEMO, demo_only=True)["map_id"] == MAP_DEMO
    assert ams.get_angle_map(sb, OWNER, MAP_DEMO, demo_only=True) is None
    maps["fresh"].clear()
    assert ams.get_angle_map(sb, VIEWER, MAP_OWNER_PRIVATE, demo_only=True) is None
    assert maps["fresh"] == []                                              # refused by the light probe


def test_the_angle_map_routes_serve_the_demo_whatever_the_viewers_switches(maps, who):
    from backend.app.api import files as files_api

    sb = _maps_world()
    c = _client(sb, files_api.router)
    res = c.get(f"/api/v1/files/angle-maps?conversation_id={SHAMIL}")
    assert res.status_code == 200 and [m["map_id"] for m in res.json()["maps"]] == [MAP_DEMO]
    assert res.headers["Cache-Control"] == "private, no-store"
    res = c.get(f"/api/v1/files/angle-maps/{MAP_DEMO}")
    assert res.status_code == 200 and res.json()["map_id"] == MAP_DEMO
    for path in ("/api/v1/files/angle-maps", f"/api/v1/files/angle-maps?conversation_id={STRANGER_CONV}",
                 f"/api/v1/files/angle-maps/{MAP_STRANGER}", f"/api/v1/files/angle-maps/{MAP_OWNER_PRIVATE}",
                 "/api/v1/files/angle-maps/not-a-uuid"):
        res = c.get(path)
        assert res.status_code == 404 and res.json()["error"]["code"] == "FEATURE_OFF", path


# ===========================================================================
# 8. The rollout switch — «البحث الشامل» shared with nobody until it is on
# ===========================================================================


def test_the_switch_is_off_by_default():
    from shared.config import Settings

    assert Settings.model_fields["SHAMIL_DEMO_ENABLED"].default is False
    assert Settings.model_fields["SHAMIL_DEMO_USERS"].default is None


@pytest.mark.parametrize("on, users, viewer, shared", [
    (False, None, VIEWER, False),
    (False, VIEWER, VIEWER, False),                    # a list without the flag shares nothing
    (True, None, VIEWER, True),                        # empty list = everyone
    (True, f" {VIEWER.upper()} , {STRANGER}", VIEWER, True),
    (True, STRANGER, VIEWER, False),
    (True, STRANGER, None, False),
])
def test_demo_shared_with_follows_the_switch(shamil_switch, on, users, viewer, shared):
    shamil_switch.update(on=on, users=users)
    assert ds.demo_shared_with(SHAMIL, viewer) is shared
    assert ds.demo_shared_with(OLD, viewer) is True             # the original demo is not switched
    assert ds.demo_shared_with(VIEWER_CONV, viewer) is False
    assert ds.is_demo_row_for({"item_id": WI_REPORT, "conversation_id": SHAMIL}, viewer) is shared
    assert ds.is_demo_row_for({"item_id": OLD_ITEM}, viewer) is True


def test_a_broken_settings_read_shares_nothing(monkeypatch):
    def boom():
        raise RuntimeError("settings down")

    monkeypatch.setattr(ds, "get_settings", boom)
    assert ds.demo_shared_with(SHAMIL, VIEWER) is False and ds.demo_shared_with(OLD, VIEWER) is True


def test_only_the_shamil_demo_lifts_the_plan_gates():
    assert ds.is_open_demo_conversation(SHAMIL) and ds.is_open_demo_conversation(SHAMIL.upper())
    assert not ds.is_open_demo_conversation(OLD) and not ds.is_open_demo_conversation(VIEWER_CONV)
    assert ds.is_open_demo_row({"item_id": WI_REPORT, "conversation_id": SHAMIL})
    assert not ds.is_open_demo_row({"item_id": OLD_ITEM, "conversation_id": OLD})
    assert not ds.is_open_demo_row({"item_id": OLD_ITEM}) and not ds.is_open_demo_row(None)


def test_switch_off_a_non_owner_reaches_nothing_of_the_shamil_demo(shamil_switch, who):
    from backend.app.services import message_service

    shamil_switch["on"] = False
    sb = world()
    before = _snapshot(sb)
    out = cs.list_conversations(sb, "a")
    assert [c["conversation_id"] for c in out["conversations"]] == [OLD, VIEWER_CONV] and out["total"] == 2
    with pytest.raises(LunaHTTPException) as e:
        cs.get_conversation(sb, "a", SHAMIL)
    assert e.value.status_code == 404
    with pytest.raises(LunaHTTPException) as e:
        message_service.verify_conversation_read_access(sb, SHAMIL, VIEWER)
    assert e.value.status_code == 404
    for iid in (WI_PDF, WI_REPORT):
        with pytest.raises(LunaHTTPException) as e:
            ws.get_workspace_item(sb, "a", iid)
        assert e.value.status_code == 404
        assert ws.demo_item_row(sb, iid, VIEWER) is None
    items, total = ws.list_workspace_items_by_conversation(sb, "a", SHAMIL)
    assert items == [] and total == 0
    # The original demo is untouched by the switch.
    assert cs.get_conversation(sb, "a", OLD)["demo_key"] == "workspace"
    assert message_service.verify_conversation_read_access(sb, OLD, VIEWER)["conversation_id"] == OLD
    assert ws.get_workspace_item(sb, "a", OLD_ITEM)["item_id"] == OLD_ITEM
    assert _snapshot(sb) == before


def test_switch_off_the_owner_still_has_it_with_its_tour(shamil_switch, who):
    shamil_switch["on"] = False
    who["user"] = OWNER
    sb = world()
    convs = cs.list_conversations(sb, "a")["conversations"]
    own = next(c for c in convs if c["conversation_id"] == SHAMIL)
    assert own["demo_key"] == "shamil" and own["is_demo"] is True and convs[0]["conversation_id"] == OLD
    assert cs.get_conversation(sb, "a", SHAMIL)["demo_key"] == "shamil"
    assert ws.get_workspace_item(sb, "a", WI_REPORT)["item_id"] == WI_REPORT
    items, _ = ws.list_workspace_items_by_conversation(sb, "a", SHAMIL)
    assert {i["item_id"] for i in items} == {WI_PDF, WI_REPORT}


def test_the_allowlist_shares_it_with_the_listed_accounts_only(shamil_switch, who):
    shamil_switch.update(on=True, users=VIEWER)
    sb = world()
    assert [c["conversation_id"] for c in cs.list_conversations(sb, "a")["conversations"]][:2] == [SHAMIL, OLD]
    assert ws.get_workspace_item(sb, "a", WI_REPORT)["item_id"] == WI_REPORT
    who["user"] = STRANGER
    assert SHAMIL not in [c["conversation_id"] for c in cs.list_conversations(sb, "a")["conversations"]]
    with pytest.raises(LunaHTTPException):
        ws.get_workspace_item(sb, "a", WI_REPORT)


def test_switch_off_the_reveal_is_the_plain_paid_refusal(reveal, shamil_switch):
    shamil_switch["on"] = False
    c = reveal.make(world())
    res = c.get(_src(WI_REPORT))
    assert res.status_code == 403 and res.json()["error"]["code"] == ErrorCode.PAID_PLAN_REQUIRED.value
    reveal.plan["paid"] = True
    assert c.get(_src(WI_REPORT)).status_code == 404                     # not readable at all
    assert reveal.calls == {"resolve_access": [], "record_use": []}


def test_switch_off_no_demo_file_and_no_demo_maps(maps, shamil_switch, who):
    from backend.app.api import files as files_api

    shamil_switch["on"] = False
    sb = _maps_world()
    assert fs.get_demo_library_file(sb, VIEWER, WI_PDF) is None
    assert ams.list_demo_angle_maps(sb, VIEWER, SHAMIL) is None
    assert ams.get_angle_map(sb, VIEWER, MAP_DEMO) is None
    assert ams.get_angle_map(sb, VIEWER, MAP_DEMO, demo_only=True) is None
    c = _client(sb, files_api.router)
    for path in (f"/api/v1/files/{WI_PDF}", f"/api/v1/files/angle-maps?conversation_id={SHAMIL}",
                 f"/api/v1/files/angle-maps/{MAP_DEMO}"):
        res = c.get(path)
        assert res.status_code == 404 and res.json()["error"]["code"] == "FEATURE_OFF", path


# ===========================================================================
# 9. The welcome line skips every demo
# ===========================================================================


def test_went_quiet_excludes_every_demo_conversation():
    from agents.utils import welcome

    neq: list[tuple[str, str]] = []

    class _T:
        def select(self, *_a, **_k):
            return self

        def eq(self, *_a, **_k):
            return self

        def neq(self, col, val):
            neq.append((col, val))
            return self

        def is_(self, *_a, **_k):
            return self

        def order(self, *_a, **_k):
            return self

        def limit(self, *_a, **_k):
            return self

        def execute(self):
            return SimpleNamespace(data=[])

    welcome._went_quiet(SimpleNamespace(table=lambda _n: _T()), VIEWER, VIEWER_CONV)
    assert sorted(v for _c, v in neq) == sorted([VIEWER_CONV, SHAMIL, OLD])
    assert {c for c, _v in neq} == {"conversation_id"}
