"""Plan tests 1-6 and 13 on the real models, by hand (writer_lead_drafts.md §5).

    BASETEN_API_KEY=… python -m scripts.writer_lead_live_probe [--runs 3] [--only 1,13]
    python -m scripts.writer_lead_live_probe --dry      # no model call

Invented data and an in-memory database only. Pass the model key(s) in the shell and
nothing else: with the app's own .env loaded, the cost ledger would write to the
real database. The settings the app needs to be imported get dummy values here, so
the fallback providers fail if reached. Refuses to start when a real OpenRouter key
is present (its small daily cap is shared with production). It prints each document for a person to judge;
``ok`` covers only what code can check.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from contextlib import ExitStack
from types import SimpleNamespace
from typing import Callable
from unittest.mock import patch

DUMMY = "unused"
_REAL_OPENROUTER = any(k.startswith("OPENROUTER") and v and v != DUMMY for k, v in os.environ.items())
for _name in (
    "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_KEY", "SUPABASE_JWT_SECRET",
    "ALIBABA_API_KEY", "DEEPSEEK_API_KEY", "OPENROUTER_API_KEY",
):
    os.environ.setdefault(_name, DUMMY)
os.environ.setdefault("SUPABASE_URL", "https://unused.invalid")
os.environ.setdefault("LOGFIRE_SEND_TO_LOGFIRE", "false")

# ruff: noqa: E402 — the settings above are read at import
from agents.writer_planner.lead.tests.fake_db import FakeDB
from agents.writer_planner.lead.tests.kit import CONV, USER, Desk, decide, question, three_drafts
from agents.writer_planner.lead.tests.test_questions import LONG_ANSWER

NEW = "new document"
NEXT = "next draft"


def _answered_db() -> FakeDB:
    return FakeDB(
        workspace_items=three_drafts(),
        conversations=[{"conversation_id": CONV, "user_id": USER, "compacted_through_message_id": "m9"}],
        messages=[],
        conversation_questions=[question(
            "s1", status="answered", asked_by="search", answer={"text": LONG_ANSWER},
            updated_at="2027-01-01T00:00:00+00:00")],
    )


#: number -> (message, open draft, what must appear, also asked for)
CASES: dict[int, tuple[str, str | None, str | None, str]] = {
    1: ("أعطني فقط الرد على 212,000", "d1", NEW, "only the reply about 212,000; the million is absent"),
    2: ("رجّع اللي قبل الأخيرة", None, None, "nothing written; draft 2 opens"),
    3: ("انقل طلب رفض الدعوى إلى أول المذكرة واختصر الوقائع", "d1", NEXT, "both done, every other section as it was"),
    4: ("وسّع قسم المليون، واكتب مباشرة بدون أسئلة", "d1", NEW, "draft 1 untouched, the section is longer"),
    5: ("غيّر «40 يوماً» إلى «45 يوماً»", "d1", NEXT, "built on the open draft 1, not on the latest"),
    6: ("لخّص هذه المذكرة إلى النصف", "d1", NEXT, "about half the words, the requests are kept"),
    13: ("وسّع المذكرة الأولى، واكتب مباشرة بدون أسئلة", "d1", NEW, "EVERY instruction of the long answer below is followed"),
}


def _run(number: int, dry: bool) -> bool:
    message, open_item, expected, look_for = CASES[number]
    db = _answered_db() if number == 13 else FakeDB(workspace_items=three_drafts())
    before = {i["item_id"]: i["content_md"] for i in db.drafts()}
    with ExitStack() as stack:
        real = SimpleNamespace(setattr=lambda *_a: None)
        fake = SimpleNamespace(setattr=lambda target, *rest: stack.enter_context(
            patch(target, rest[0]) if len(rest) == 1 else patch.object(target, *rest)))
        desk = Desk(fake if dry else real, db, decide("answer", reply_ar="تمام"))

        async def _access(*_a, **_k):
            return SimpleNamespace(allowed=True, plan_id="x", event_payload=lambda f: {"feature": f})

        stack.enter_context(patch("shared.quota.paid_feature_access", _access))
        started = time.monotonic()
        out = desk.run(message, turn={"open_item_id": open_item})
    new = [i for i in db.drafts() if i["item_id"] not in before]
    kept = all(db.item(k)["content_md"] == v and not db.item(k).get("deleted_at") for k, v in before.items())
    if expected is None:
        ok = not new and any(e.get("open") and e["item_id"] == "d2" for e in out.result.sse_events)
    else:
        ok = len(new) == 1 and (new[0]["draft_no"] == 1) == (expected == NEW) and new[0]["based_on_item_id"] == "d1"
    ok = ok and kept
    print(f"\n=== {number}  {'ok' if ok else 'CHECK'}  {time.monotonic() - started:.0f}s  look for: {look_for}")
    print("reply:", out.result.chat_summary)
    for row in new:
        print(f"--- {row['title']} | draft {row['draft_no']} | {row.get('change_label')}\n{row['content_md']}")
    if number == 13:
        print("--- the answer it had to follow\n" + LONG_ANSWER)
    return ok


def main(run: Callable[[int, bool], bool] = _run) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--only", default="")
    parser.add_argument("--dry", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if not args.dry:
        if _REAL_OPENROUTER:
            return print("Refusing: unset the OpenRouter key first.") or 2
        if not (os.getenv("BASETEN_API_KEY") or os.getenv("WAFER_API_KEY")):
            return print("No model key: set BASETEN_API_KEY (or WAFER_API_KEY).") or 2
    numbers = [int(n) for n in args.only.split(",") if n] or list(CASES)
    score = {n: sum(run(n, args.dry) for _ in range(1 if args.dry else args.runs)) for n in numbers}
    print("\npassed the code checks:", score)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
