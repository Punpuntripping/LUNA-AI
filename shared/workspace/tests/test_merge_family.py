"""shared.workspace.merge_family — the merged «بحث شامل» item ↔ its reports."""
from __future__ import annotations

from shared.workspace.file_refs import FILE_REFS_TABLE
from shared.workspace.merge_family import (
    CITED_FILE_COLUMNS,
    FAMILY_COLUMNS,
    child_line,
    families_from_rows,
    family_lines,
    file_line,
    files_part,
    is_merged,
    listing_lines,
    load_cited_files,
    load_family_lines,
    load_family_rows,
    merged_line,
    with_family_line,
)


def _rows():
    # Newest first, as the loaders read them (conversation eec19452's shape).
    return [
        {"item_id": "m", "wi_seq": 6, "metadata": {"subtype": "extended_synthesis",
                                                    "children": ["c3", "c4", "c5"]}},
        {"item_id": "c5", "wi_seq": 5, "metadata": {"subtype": "legal_synthesis"}},
        {"item_id": "c4", "wi_seq": 4, "metadata": {"subtype": "legal_synthesis"}},
        {"item_id": "c3", "wi_seq": 3, "metadata": {"subtype": "legal_synthesis"}},
        {"item_id": "x", "wi_seq": 1, "metadata": {}},
    ]


def test_family_from_metadata_dicts():
    [fam] = families_from_rows(_rows())
    assert fam.merged_id == "m" and fam.merged_seq == 6
    assert fam.child_ids == ("c3", "c4", "c5")
    assert fam.child_seqs == (3, 4, 5)
    assert fam.member_ids() == ("m", "c3", "c4", "c5")


def test_family_from_projected_columns_and_json_text():
    rows = [
        {"item_id": "m", "wi_seq": 6, "subtype": "extended_synthesis",
         "children": '["c3", "c4"]'},
        {"item_id": "c3", "wi_seq": 3, "subtype": "legal_synthesis", "children": None},
        {"item_id": "c4", "wi_seq": 4, "subtype": None, "children": None},
    ]
    [fam] = families_from_rows(rows)
    assert fam.child_seqs == (3, 4)


def test_lines_name_every_member_and_go_first():
    lines = family_lines(_rows())
    assert set(lines) == {"m", "c3", "c4", "c5"}
    assert lines["m"] == "〔[نظام] «بحث شامل»: جواب واحد يدمج التقارير WI-3، WI-4، WI-5 — هي مصادره.〕"
    assert lines["c4"] == "〔[نظام] تقرير من «بحث شامل»: دُمج مع WI-3، WI-5 في الجواب المدمج WI-6.〕"
    assert "x" not in lines
    assert with_family_line("ملخص", lines["m"]).startswith(lines["m"] + "\n")


def test_lines_list_wi_ascending_family_keeps_merger_order():
    rows = _rows()
    rows[0]["metadata"]["children"] = ["c4", "c5", "c3"]  # eec19452's real order
    [fam] = families_from_rows(rows)
    assert fam.child_ids == ("c4", "c5", "c3") and fam.child_seqs == (4, 5, 3)
    lines = family_lines(rows)
    assert "التقارير WI-3، WI-4، WI-5 —" in lines["m"]
    assert "دُمج مع WI-3، WI-4 في" in lines["c5"]


def test_deleted_or_unnumbered_child_left_out():
    rows = [r for r in _rows() if r["item_id"] != "c4"]  # c4 deleted
    rows.append({"item_id": "c9", "wi_seq": None})
    rows[0]["metadata"]["children"].append("c9")
    lines = family_lines(rows)
    assert "WI-4" not in lines["m"] and "c4" not in lines
    assert lines["c3"] == "〔[نظام] تقرير من «بحث شامل»: دُمج مع WI-5 في الجواب المدمج WI-6.〕"


def test_single_child_line_has_no_with():
    rows = [
        {"item_id": "m", "wi_seq": 3, "metadata": {"subtype": "extended_synthesis", "children": ["c"]}},
        {"item_id": "c", "wi_seq": 2},
    ]
    [fam] = families_from_rows(rows)
    assert child_line(fam, "c") == "〔[نظام] تقرير من «بحث شامل»: دُمج في الجواب المدمج WI-3.〕"
    assert merged_line(fam).count("WI-") == 1


def test_no_family_without_merged_seq_or_children():
    assert families_from_rows([
        {"item_id": "m", "wi_seq": None, "metadata": {"subtype": "extended_synthesis", "children": ["c"]}},
        {"item_id": "c", "wi_seq": 2},
    ]) == []
    assert families_from_rows([
        {"item_id": "m", "wi_seq": 4, "metadata": {"subtype": "extended_synthesis", "children": ["gone"]}},
    ]) == []
    assert family_lines([]) == {} and family_lines(None) == {}  # type: ignore[arg-type]


def test_strip_undoes_with_family_line():
    from shared.workspace.merge_family import LINE_OPENINGS, strip_family_line

    lines = family_lines(_rows())
    for item_id in ("m", "c3"):
        assert lines[item_id].startswith(LINE_OPENINGS)
        assert strip_family_line(with_family_line("**ملخص**\nنص", lines[item_id])) == "**ملخص**\nنص"
        assert strip_family_line(lines[item_id]) == ""
    for untouched in ("ملخص عادي", "", None, "〔[نظام] شيء آخر〕\nنص", "〔[نظام] «بحث شامل»: بلا إغلاق"):
        assert strip_family_line(untouched) == (untouched or "")


def test_is_merged_and_with_family_line_edges():
    assert is_merged({"metadata": {"subtype": "extended_synthesis"}})
    assert not is_merged({"metadata": {"subtype": "legal_synthesis"}})
    assert with_family_line("نص", "") == "نص"
    assert with_family_line(None, "L") == "L"
    assert with_family_line("  ", "L") == "L"


class _Query:
    def __init__(self, data=None, boom=False):
        self.data, self.boom, self.calls = data or [], boom, []

    def table(self, name):
        self.calls.append(("table", name))
        return self

    def select(self, cols):
        self.calls.append(("select", cols))
        return self

    def eq(self, col, val):
        self.calls.append(("eq", col, val))
        return self

    def is_(self, col, val):
        self.calls.append(("is", col, val))
        return self

    def order(self, col, desc=False):
        return self

    def execute(self):
        if self.boom:
            raise RuntimeError("db down")
        return type("R", (), {"data": self.data})()


def test_load_is_scoped_and_never_raises():
    q = _Query(data=[
        {"item_id": "m", "wi_seq": 6, "subtype": "extended_synthesis", "children": ["c3"]},
        {"item_id": "c3", "wi_seq": 3, "subtype": "legal_synthesis", "children": None},
    ])
    lines = load_family_lines(q, user_id="u", conversation_id="cv")
    assert set(lines) == {"m", "c3"}
    assert ("select", FAMILY_COLUMNS) in q.calls
    assert ("eq", "user_id", "u") in q.calls and ("eq", "conversation_id", "cv") in q.calls
    assert ("eq", "kind", "agent_search") in q.calls
    assert load_family_rows(_Query(boom=True), user_id="u", conversation_id="cv") == []
    assert load_family_rows(None, user_id="u", conversation_id="cv") == []
    assert load_family_lines(q, user_id="", conversation_id="cv") == {}
    # No report_ids → no file-refs read at all.
    assert ("table", FILE_REFS_TABLE) not in q.calls


# ── The files a report cited, on the same line ───────────────────────────────

M_FILE = "〔[نظام] «بحث شامل»: جواب واحد يدمج التقارير WI-3، WI-4، WI-5 — هي مصادره. استند إلى الملف WI-1.〕"
C3_FILE = "〔[نظام] تقرير من «بحث شامل»: دُمج مع WI-4، WI-5 في الجواب المدمج WI-6. استند إلى الملف WI-1.〕"


def test_lines_with_files_exact():
    lines = family_lines(_rows(), {"m": (1,), "c3": [1], "x": (1,), "c5": (2, 1)})
    assert lines["m"] == M_FILE
    assert lines["c3"] == C3_FILE
    # Any other report that cited a file: the file part alone.
    assert lines["x"] == "〔[نظام] استند إلى الملف WI-1.〕"
    # Two or more files: «الملفات», WI ascending, joined with «، ».
    assert lines["c5"] == (
        "〔[نظام] تقرير من «بحث شامل»: دُمج مع WI-3، WI-4 في الجواب المدمج WI-6. "
        "استند إلى الملفات WI-1، WI-2.〕"
    )
    # A member that cited nothing keeps its line exactly.
    assert lines["c4"] == "〔[نظام] تقرير من «بحث شامل»: دُمج مع WI-3، WI-5 في الجواب المدمج WI-6.〕"


def test_no_cited_files_is_byte_identical():
    assert family_lines(_rows(), {}) == family_lines(_rows(), None) == family_lines(_rows())
    assert family_lines(_rows(), {"x": (), "c3": []}) == family_lines(_rows())
    assert family_lines([], {"x": ()}) == {}


def test_files_part_and_file_line_edges():
    assert files_part([3, 1, 3, "2", None, 0, -4, "x"]) == "استند إلى الملفات WI-1، WI-2، WI-3."
    assert files_part([]) == "" and files_part(None) == ""  # type: ignore[arg-type]
    assert file_line([]) == "" and file_line([7]) == "〔[نظام] استند إلى الملف WI-7.〕"


def test_strip_and_openings_cover_the_file_lines():
    from shared.workspace.merge_family import FILES_OPENING, LINE_OPENINGS, strip_family_line

    assert FILES_OPENING in LINE_OPENINGS
    for line in (M_FILE, C3_FILE, file_line([1]), file_line([1, 2])):
        assert line.startswith(LINE_OPENINGS)
        assert line.count("〔") == 1 and line.endswith("〕")  # ONE system line
        assert strip_family_line(with_family_line("**ملخص**\nنص", line)) == "**ملخص**\nنص"
        assert strip_family_line(line) == ""


class _RefsDB:
    """``workspace_item_file_refs`` with its cited file embedded, as PostgREST
    answers ``CITED_FILE_COLUMNS``: the embed's filters drop a row (``!inner``)."""

    def __init__(self, refs, items, *, boom=False, ignore_filters=False):
        self.refs, self.items, self.boom, self.ignore = refs, items, boom, ignore_filters
        self.reads: list[list] = []

    def table(self, name):
        assert name == FILE_REFS_TABLE, name
        return _RefsQuery(self)


class _RefsQuery:
    def __init__(self, db):
        self.db, self.calls, self.ids, self.embed_filters = db, [], None, []

    def select(self, cols):
        self.calls.append(("select", cols))
        return self

    def in_(self, col, vals):
        self.calls.append(("in", col, list(vals)))
        self.ids = list(vals)
        return self

    def eq(self, col, val):
        self.calls.append(("eq", col, val))
        self.embed_filters.append((col.split(".", 1)[1], val))
        return self

    def is_(self, col, val):
        self.calls.append(("is", col, val))
        self.embed_filters.append((col.split(".", 1)[1], None))
        return self

    def execute(self):
        self.db.reads.append(self.calls)
        if self.db.boom:
            raise RuntimeError("db down")
        out = []
        for ref in self.db.refs:
            if ref["wi_id"] not in self.ids:
                continue
            f = self.db.items.get(ref["item_id"])
            if f is None:
                continue
            if not self.db.ignore and any(f.get(k) != v for k, v in self.embed_filters):
                continue
            out.append({"wi_id": ref["wi_id"], "file": {k: f.get(k) for k in (
                "wi_seq", "user_id", "conversation_id", "deleted_at")}})
        return type("R", (), {"data": out})()


def _file(seq, *, user="u", conv="cv", deleted=None):
    return {"wi_seq": seq, "user_id": user, "conversation_id": conv, "deleted_at": deleted}


def test_load_cited_files_is_scoped_and_reads_the_live_seq():
    db = _RefsDB(
        refs=[
            {"wi_id": "c3", "item_id": "f1", "wi_seq": 9},   # a stale stored seq: never trusted
            {"wi_id": "c3", "item_id": "f1", "wi_seq": 9},   # a second section of the same file
            {"wi_id": "c3", "item_id": "f2"},
            {"wi_id": "m", "item_id": "f1"},
            {"wi_id": "other-report", "item_id": "f1"},     # not asked for
        ],
        items={"f1": _file(1), "f2": _file(2)},
    )
    assert load_cited_files(db, ["c3", "m", "c3"], user_id="u", conversation_id="cv") == {
        "c3": (1, 2), "m": (1,),
    }
    [calls] = db.reads
    assert ("select", CITED_FILE_COLUMNS) in calls
    assert ("in", "wi_id", ["c3", "m"]) in calls
    assert ("eq", "file.user_id", "u") in calls and ("eq", "file.conversation_id", "cv") in calls
    assert ("is", "file.deleted_at", "null") in calls
    assert "workspace_item_file_refs_item_id_fkey!inner" in CITED_FILE_COLUMNS


def test_deleted_foreign_or_unnumbered_file_is_never_named():
    items = {
        "gone": _file(1, deleted="2026-11-28T11:00:00+00:00"),
        "theirs": _file(2, user="someone-else"),
        "elsewhere": _file(3, conv="another-conversation"),
        "no-seq": _file(None),
        "ok": _file(4),
    }
    refs = [{"wi_id": "r", "item_id": i} for i in items]
    # The query's own filters drop them …
    assert load_cited_files(_RefsDB(refs, items), ["r"], user_id="u", conversation_id="cv") == {"r": (4,)}
    # … and so does the check here, should a row slip through.
    loose = _RefsDB(refs, items, ignore_filters=True)
    assert load_cited_files(loose, ["r"], user_id="u", conversation_id="cv") == {"r": (4,)}
    # Nothing live cited → the report is not in the result (so no file part).
    assert load_cited_files(_RefsDB(refs[:4], items), ["r"], user_id="u", conversation_id="cv") == {}


def test_load_cited_files_never_raises_and_skips_empty_calls():
    assert load_cited_files(_RefsDB([], {}, boom=True), ["r"], user_id="u", conversation_id="cv") == {}
    db = _RefsDB([], {})
    for kwargs in ({"user_id": "", "conversation_id": "cv"}, {"user_id": "u", "conversation_id": ""}):
        assert load_cited_files(db, ["r"], **kwargs) == {}
    assert load_cited_files(db, [], user_id="u", conversation_id="cv") == {}
    assert load_cited_files(None, ["r"], user_id="u", conversation_id="cv") == {}
    assert db.reads == []


def test_load_cited_files_batches_long_id_lists():
    db = _RefsDB([{"wi_id": "r150", "item_id": "f"}], {"f": _file(1)})
    ids = [f"r{i}" for i in range(250)]
    assert load_cited_files(db, ids, user_id="u", conversation_id="cv") == {"r150": (1,)}
    assert [len(next(c for c in calls if c[0] == "in")[2]) for calls in db.reads] == [100, 100, 50]


class _BothDB:
    """workspace_items (the family read) + workspace_item_file_refs."""

    def __init__(self, family_rows, refs_db):
        self.family = _Query(data=family_rows)
        self.refs_db = refs_db

    def table(self, name):
        return self.refs_db.table(name) if name == FILE_REFS_TABLE else self.family.table(name)


def test_load_family_lines_adds_the_shown_reports_files():
    rows = [
        {"item_id": "m", "wi_seq": 6, "subtype": "extended_synthesis", "children": ["c3", "c4", "c5"]},
        {"item_id": "c5", "wi_seq": 5}, {"item_id": "c4", "wi_seq": 4}, {"item_id": "c3", "wi_seq": 3},
        {"item_id": "x", "wi_seq": 2},
    ]
    refs = _RefsDB([{"wi_id": w, "item_id": "f1"} for w in ("m", "c3", "x", "c4")], {"f1": _file(1)})
    db = _BothDB(rows, refs)
    lines = load_family_lines(db, user_id="u", conversation_id="cv", report_ids=["m", "c3", "x"])
    assert lines["m"] == M_FILE and lines["c3"] == C3_FILE
    assert lines["x"] == "〔[نظام] استند إلى الملف WI-1.〕"
    # c4 cited the file too, but was not shown: its line stays the family line.
    assert lines["c4"] == "〔[نظام] تقرير من «بحث شامل»: دُمج مع WI-3، WI-5 في الجواب المدمج WI-6.〕"
    assert len(refs.reads) == 1
    # A failed file-refs read: the family lines, no file part.
    failing = _BothDB(rows, _RefsDB([], {}, boom=True))
    assert load_family_lines(failing, user_id="u", conversation_id="cv", report_ids=["m"]) == load_family_lines(
        _BothDB(rows, _RefsDB([], {})), user_id="u", conversation_id="cv",
    )


def test_listing_lines_reads_once_and_only_when_a_file_could_be_cited():
    rows = [
        {"item_id": "f1", "wi_seq": 1, "kind": "attachment"},
        {"item_id": "x", "wi_seq": 2, "kind": "agent_search"},
        {"item_id": "cc", "wi_seq": 3, "kind": "convo_context"},
    ]
    refs = _RefsDB([{"wi_id": "x", "item_id": "f1"}], {"f1": _file(1)})
    lines = listing_lines(refs, rows, user_id="u", conversation_id="cv", complete=True)
    assert lines == {"x": "〔[نظام] استند إلى الملف WI-1.〕"}
    assert len(refs.reads) == 1
    assert ("in", "wi_id", ["x"]) in refs.reads[0]   # the listing's reports only
    # A whole conversation with nothing a report could cite: no read.
    reports_only = [r for r in rows if r["kind"] != "attachment"]
    quiet = _RefsDB([{"wi_id": "x", "item_id": "f1"}], {"f1": _file(1)})
    assert listing_lines(quiet, reports_only, user_id="u", conversation_id="cv", complete=True) == {}
    assert quiet.reads == []
    # A partial listing (reports only, no kind column) cannot know: it reads.
    partial = _RefsDB([{"wi_id": "x", "item_id": "f1"}], {"f1": _file(1)})
    assert listing_lines(partial, [{"item_id": "x", "wi_seq": 2}], user_id="u", conversation_id="cv") == {
        "x": "〔[نظام] استند إلى الملف WI-1.〕",
    }
    # No report in the listing: no read.
    none = _RefsDB([], {})
    assert listing_lines(none, rows[:1], user_id="u", conversation_id="cv") == {}
    assert none.reads == []
    # A failed read keeps the family lines and adds no file part.
    fam = _rows()
    assert listing_lines(_RefsDB([], {}, boom=True), fam, user_id="u", conversation_id="cv") == family_lines(fam)
