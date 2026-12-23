"""Card 1339: the concept bench has clean labels, a pure split and sound metrics.

Needs neither scikit-learn nor an embedding model: those only run the trained
methods. The phrase method, the split, the labels and the metrics are covered.
"""
from __future__ import annotations

from tools.concept_bench import bench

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


def test_labels_are_clean_ascii_rows_with_known_functions():
    text = bench.LABELS.read_text(encoding="ascii")
    rows = bench.load_labels()
    assert len(rows) == 100
    assert len({r.id for r in rows}) == len(rows)
    assert {f for r in rows for f in r.functions} == FUNCTIONS
    assert {r.source for r in rows} == {"toy", "written"}
    for r in rows:
        assert r.title and r.text and r.group
        assert "\t" not in r.text and "\n" not in r.text
    assert text.count("\t") == 5 * (len(rows) + 1)


def test_every_function_has_at_least_eight_labels():
    rows = bench.load_labels()
    for fn in FUNCTIONS:
        assert sum(1 for r in rows if fn in r.functions) >= 8, fn


def test_split_is_a_pure_function_of_the_group_and_keeps_groups_whole():
    rows = bench.load_labels()
    train, held = bench.split(rows)
    assert (train, held) == bench.split(list(rows))
    assert sorted(train + held) == list(range(len(rows)))
    assert {rows[i].group for i in train}.isdisjoint({rows[i].group for i in held})
    assert 20 <= len(held) <= 45
    assert {f for i in held for f in rows[i].functions} >= {"engineering", "finance"}


def test_folds_cover_every_row_and_never_split_a_group():
    rows = bench.load_labels()
    by_group: dict[str, set[int]] = {}
    for r in rows:
        by_group.setdefault(r.group, set()).add(bench.fold_of(r))
    assert all(len(v) == 1 for v in by_group.values())
    assert {bench.fold_of(r) for r in rows} == set(range(bench.FOLDS))


def test_prf_and_micro_count_labels_not_rows():
    truth = [frozenset({"a", "b"}), frozenset({"a"})]
    pred = [frozenset({"a"}), frozenset({"a", "c"})]
    assert bench.counts(truth, pred) == (2, 1, 1)
    assert bench.counts(truth, pred, "a") == (2, 0, 0)
    assert bench.counts(truth, pred, "c") == (0, 1, 0)
    p, r, f = bench.micro(truth, pred)
    assert (round(p, 3), round(r, 3), round(f, 3)) == (0.667, 0.667, 0.667)
    assert bench.prf(0, 0, 0) == (0.0, 0.0, 0.0)


def test_bootstrap_is_seeded_and_brackets_the_point_estimate():
    rows = bench.load_labels()
    truth = [r.functions for r in rows]
    pred = bench.phrase_predict(rows)
    lo, hi = bench.bootstrap(truth, pred)
    assert (lo, hi) == bench.bootstrap(truth, pred)
    assert lo <= bench.micro(truth, pred)[2] <= hi
    assert bench.bootstrap(truth, pred, pred) == (0.0, 0.0)


def test_phrase_method_is_precise_on_the_labels():
    rows = bench.load_labels()
    truth = [r.functions for r in rows]
    p, r, f = bench.micro(truth, bench.phrase_predict(rows))
    assert p >= 0.7
    assert f >= 0.5
