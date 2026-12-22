"""Card 976: office-function concept tags from shipped phrase lists, no model calls."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from agent_coord.server.concepts import loader, matcher
from agent_coord.server.records import tree as rec_tree

FUNCTIONS = {
    "engineering",
    "finance",
    "legal",
    "marketing",
    "mill-meta",
    "ops",
    "people",
    "qa",
    "research",
    "sales",
    "support",
}
# card 976, gardener list check: phrases that hold one stop word as a token
STOP_TOKEN_PHRASES = (
    "service desk",
    "deal desk",
    "customer reply",
    "macro reply",
    "goods receipt",
    "receipt match",
    "audit trail",
    "mark up",
)


@pytest.fixture(scope="module")
def tagger() -> matcher.Tagger:
    return matcher.Tagger()


def copy_lists(tmp_path: Path) -> Path:
    dest = tmp_path / "lists"
    shutil.copytree(loader.LISTS_DIR, dest)
    return dest


def test_shipped_lists_load_and_cover_every_function():
    lists = loader.load()
    assert set(lists.functions) == FUNCTIONS
    for fn, phrases in lists.functions.items():
        assert len(phrases) >= 60, fn
    assert len(lists.stop) >= 40


def test_shipped_lists_are_ascii_data():
    for path in loader.LISTS_DIR.iterdir():
        path.read_text(encoding="ascii")


def test_list_files_are_package_data():
    text = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    assert '"server/concepts/lists/*"' in text


@pytest.mark.parametrize(
    "edit, message",
    [
        (lambda t: t.replace("code review\t3", "Code review\t3"), "not lowercase"),
        (lambda t: t.replace("code review\t3", "code review\t4"), "weight must be"),
        (lambda t: t.replace("code review\t3", "code review"), "want phrase"),
        (lambda t: t.replace("branch protection\t3\n", "branch protection\t3\nbranch protection\t3\n"), "duplicate"),
        (lambda t: t.replace("api breakage\t2\n", "").replace("\nartifact\t1", "\nartifact\t1\napi breakage\t2"), "not sorted"),
    ],
)
def test_bad_function_file_is_refused_with_its_name(tmp_path, edit, message):
    root = copy_lists(tmp_path)
    path = root / "engineering.tsv"
    path.write_text(edit(path.read_text(encoding="utf-8")), encoding="utf-8")
    with pytest.raises(loader.ListError, match=message) as exc:
        loader.load(root)
    assert "engineering" in str(exc.value)


def test_weight_one_phrase_missing_from_ambiguous_is_refused(tmp_path):
    root = copy_lists(tmp_path)
    path = root / "_ambiguous.txt"
    path.write_text(path.read_text(encoding="utf-8").replace("artifact\tengineering\n", ""), encoding="utf-8")
    with pytest.raises(loader.ListError, match="artifact"):
        loader.load(root)


def test_stop_phrase_that_is_also_a_function_phrase_is_refused(tmp_path):
    root = copy_lists(tmp_path)
    with (root / "_stop.txt").open("a", encoding="utf-8") as f:
        f.write("code review\n")
    with pytest.raises(loader.ListError, match="code review"):
        loader.load(root)


def test_missing_lists_directory_is_refused(tmp_path):
    with pytest.raises(loader.ListError, match="no"):
        loader.load(tmp_path)


def test_every_function_has_an_anchor_and_matches_one_of_its_own_anchors(tagger):
    for fn, phrases in tagger.lists.functions.items():
        anchors = [p.text for p in phrases if p.weight == loader.ANCHOR]
        if fn != loader.META:
            assert anchors, fn
        for a in anchors:
            assert tagger.tag_text(f"note on {a} today").get(fn, 0) >= loader.ANCHOR, (fn, a)


@pytest.mark.parametrize("phrase", STOP_TOKEN_PHRASES)
def test_phrase_holding_a_stop_word_still_matches(tagger, phrase):
    found = tagger.phrases(f"we need the {phrase} here")
    assert phrase in found


def test_stop_phrase_alone_scores_nothing(tagger):
    assert tagger.tag_text("my desk and the inbox and a todo") == {}


def test_stop_is_stripped_as_a_whole_phrase_not_per_token(tagger):
    # "pass --back" is one stop phrase; its token "pass" is a qa ambiguous word.
    assert "pass --back" in tagger.lists.stop
    assert tagger.phrases("run pass --back") == []


def test_code_spans_and_mill_command_lines_are_not_office_words(tagger):
    assert tagger.tag_text("run `git merge` and `pull request` now") == {}
    assert tagger.tag_text("mill send desk ops --body-file invoice.md\nplain words") == {}
    assert tagger.tag_text("pay the invoice\nmill reply 5 --body-file x").get("finance", 0) >= 2


def test_whole_words_only(tagger):
    assert tagger.tag_text("the invoices were sorted") == {}
    assert tagger.tag_text("an invoice-like thing") == tagger.tag_text("an invoice")
    assert tagger.tag_text("preinvoice") == {}


def test_longest_phrase_wins_and_each_phrase_counts_once(tagger):
    one = tagger.tag_text("code review")
    assert one == {"engineering": 3}
    assert tagger.tag_text("code review, code review, code review") == one
    assert tagger.phrases("a code review") == ["code review"]


def test_weight_one_needs_a_same_function_anchor_in_the_same_letter(tagger):
    # "review" is weight 1 in several functions; "code review" anchors engineering only.
    assert tagger.tag_text("please review this") == {}
    assert tagger.tag_text("please review this code review") == {"engineering": 4}
    # an anchor in another letter of the room does not unlock it
    assert tagger.tag_letters(["please review this", "a code review"]) == {"engineering": 3}


def test_room_weights_add_up_across_letters(tagger):
    letters = ["pay the invoice", "the purchase order is approved"]
    one = tagger.tag_text(letters[0])["finance"]
    two = tagger.tag_text(letters[1])["finance"]
    assert tagger.tag_letters(letters)["finance"] == one + two


def test_top_tags_rank_cut_and_cap(tagger):
    text = "invoice ledger accrual. Also a pull request and the changelog. And a nda."
    tags = tagger.top_tags([text])
    assert [t["function"] for t in tags][0] == "finance"
    assert all(set(t) == {"function", "weight"} for t in tags)
    assert tags == sorted(tags, key=lambda t: (-t["weight"], t["function"]))
    assert len(tagger.top_tags([text], limit=1)) == 1
    assert tagger.top_tags(["invoice"], min_weight=99) == []
    assert tagger.top_tags(["nothing office about this line"]) == []


def test_ties_break_by_function_name(tagger):
    tags = tagger.top_tags(["invoice. pull request."], min_weight=1)
    assert [t["function"] for t in tags] == ["engineering", "finance"]
    assert tags[0]["weight"] == tags[1]["weight"]


@pytest.mark.parametrize(
    "text, function",
    [
        ("The vendor invoice does not match the purchase order", "finance"),
        ("Counsel wants redlines on the master services agreement", "legal"),
        ("Pipeline review: the forecast slipped and the deal desk must approve the quote", "sales"),
        ("A customer ticket: escalation to the service desk before the sla breaks", "support"),
        ("Postmortem and runbook for the outage, paging the on-call", "ops"),
        ("Opening a role: phone screen, offer, onboarding checklist", "people"),
        ("Regression test with a repro and exit criteria", "qa"),
        ("Decision brief with options and a literature review", "research"),
        ("The campaign needs a landing page, seo and a newsletter", "marketing"),
        ("Pull request with a changelog and a code review", "engineering"),
        ("Builder desk posted claims, validator desk will pass it", "mill-meta"),
    ],
)
def test_each_function_is_the_top_tag_of_its_own_words(tagger, text, function):
    tags = tagger.top_tags([text])
    assert tags and tags[0]["function"] == function


def test_default_tagger_is_loaded_once():
    assert matcher.default_tagger() is matcher.default_tagger()


def test_no_regex_backtracking_blowup_on_long_text(tagger):
    text = ("word " * 20000) + "invoice"
    assert tagger.tag_text(text) == {"finance": 3} or tagger.tag_text(text).get("finance")


def test_pattern_has_no_unescaped_phrase_characters(tagger):
    assert re.compile(tagger._pattern.pattern)
    assert tagger.tag_text("pass --back and todo --mine") == {}


class _Cur:
    column_names = (
        "tree",
        "root_id",
        "size",
        "depth",
        "breadth",
        "last_at",
        "created",
        "starter",
        "root_line",
        "root_text",
    )

    def __init__(self, rows):
        self.rows = rows
        self.sql = ""

    def execute(self, sql, params=None):
        self.sql = sql

    def fetchall(self):
        return self.rows

    def close(self):
        return None


class _Cn:
    def __init__(self, rows):
        self.cur = _Cur(rows)

    def cursor(self):
        return self.cur


def _digest(rows):
    cn = _Cn(rows)
    return rec_tree.list_mail_rooms(cn, digest=True), cn.cur.sql


def test_digest_tags_come_from_room_name_and_opener_text():
    text = "first line\nthe vendor invoice does not match the purchase order"
    rows, sql = _digest(
        [("pay-vendor", 5, 2, 0, 2, "2026-01-02", "2026-01-01", "desk-a", "first line", text)]
    )
    assert rows[0]["tags"][0]["function"] == "finance"
    assert rows[0]["root"] == "first line"
    assert "LEFT(rm.body, %d) AS root_text" % rec_tree.ROOM_TAG_TEXT_CAP in sql
    assert sql.count("SELECT\n  n.name AS tree") == 1


def test_digest_tag_reads_the_room_name_too():
    rows, _ = _digest(
        [("incident-postmortem", 6, 1, 0, 1, "2026-01-02", "2026-01-01", "desk-a", "x", "x")]
    )
    assert [t["function"] for t in rows[0]["tags"]] == ["ops"]


def test_digest_with_no_office_words_has_no_tags():
    rows, _ = _digest([("hello", 7, 1, 0, 1, "2026-01-02", "2026-01-01", "desk-a", "hi", "hi there")])
    assert rows[0]["tags"] == []


def test_non_digest_rows_carry_no_tags(monkeypatch):
    cn = _Cn([("room", 8, 1, 0, 1, "2026-01-02", "2026-01-01", "desk-a", "x", "x")])
    monkeypatch.setattr(rec_tree, "_room_member_names_by_root", lambda cn, rid: ["desk-a"])
    rows = rec_tree.list_mail_rooms(cn)
    assert "tags" not in rows[0]
