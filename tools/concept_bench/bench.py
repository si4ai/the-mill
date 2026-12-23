"""measure three office-function taggers on the same hand labels (cards 976, 1339).

Methods, all on the same rows and the same held-out slice:
  phrase     the shipped phrase lists (agent_coord.server.concepts), no training
  tfidf_lr   word 1-2 gram tf-idf, one logistic regression per function
  embed_lr   a pinned sentence-embedding model, frozen, one logistic regression per function
  embed_knn  the same embeddings, labels of the nearest labelled example
Also phrase_digest: the phrase lists on the room name plus the first 200 characters,
which is all that `mill rooms --digest` shows today besides the tags.

Clean evaluation (carried over from the RCO concept classifier bench):
- the split is by group (rows of one scenario never straddle train and held-out) and
  is a pure function of the group name, so reruns give the same slice;
- the global probability threshold is tuned only on out-of-fold predictions inside the
  training rows, never on the held-out slice, which is scored once;
- the phrase lists are the baseline; a model has to beat them on the held-out slice
  with a bootstrap interval that excludes zero to count as a win;
- cost is measured, not guessed: milliseconds per text on one CPU thread, artifact size.

Needs scikit-learn and fastembed (dev tools, not pack dependencies):
  PYTHONPATH=. python tools/concept_bench/bench.py --out tools/concept_bench/RESULTS.md
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
import warnings
from dataclasses import dataclass
from pathlib import Path

LABELS = Path(__file__).resolve().parent / "labels.tsv"
HELD_OUT_PERCENT = 30
FOLDS = 5
BOOTSTRAPS = 1000
SEED = 20261222
THRESHOLDS = tuple(round(0.05 * i, 2) for i in range(1, 15))
DIGEST_CHARS = 200
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
EMBED_REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
EMBED_CACHE_DIR = "models--Qdrant--bge-small-en-v1.5-onnx-Q"
LR_C = 10.0


@dataclass(frozen=True)
class Row:
    id: str
    group: str
    source: str
    functions: frozenset[str]
    title: str
    text: str

    @property
    def doc(self) -> str:
        return f"{self.title}\n{self.text}"


def load_labels(path: Path = LABELS) -> list[Row]:
    rows: list[Row] = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        if not line or line.startswith("#") or line.startswith("id\t"):
            continue
        rid, group, source, fns, title, text = line.split("\t")
        rows.append(Row(rid, group, source, frozenset(fns.split(",")), title, text))
    return rows


def _hash(name: str) -> int:
    return int(hashlib.sha1(name.encode("utf-8")).hexdigest()[:8], 16)


def split(rows: list[Row]) -> tuple[list[int], list[int]]:
    """train and held-out row indexes; the group name alone decides."""
    train, held = [], []
    for i, r in enumerate(rows):
        (held if _hash(r.group) % 100 < HELD_OUT_PERCENT else train).append(i)
    return train, held


def fold_of(row: Row, k: int = FOLDS) -> int:
    return _hash("fold:" + row.group) % k


def prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f


def counts(truth: list[frozenset[str]], pred: list[frozenset[str]], fn: str | None = None):
    tp = fp = miss = 0
    for t, p in zip(truth, pred):
        if fn is not None:
            t, p = t & {fn}, p & {fn}
        tp += len(t & p)
        fp += len(p - t)
        miss += len(t - p)
    return tp, fp, miss


def micro(truth, pred) -> tuple[float, float, float]:
    return prf(*counts(truth, pred))


def bootstrap(truth, pred_a, pred_b=None, seed: int = SEED):
    """95 percent interval of micro f1 (or of a minus b) over row resamples."""
    rng = random.Random(seed)
    n = len(truth)
    vals = []
    for _ in range(BOOTSTRAPS):
        idx = [rng.randrange(n) for _ in range(n)]
        t = [truth[i] for i in idx]
        fa = micro(t, [pred_a[i] for i in idx])[2]
        fb = micro(t, [pred_b[i] for i in idx])[2] if pred_b is not None else 0.0
        vals.append(fa - fb)
    vals.sort()
    return vals[int(0.025 * BOOTSTRAPS)], vals[int(0.975 * BOOTSTRAPS) - 1]


# phrase lists

def phrase_predict(rows: list[Row], digest: bool = False) -> list[frozenset[str]]:
    from agent_coord.server.concepts.matcher import Tagger

    tagger = Tagger()
    out = []
    for r in rows:
        doc = f"{r.title}\n{r.text[:DIGEST_CHARS]}" if digest else r.doc
        out.append(frozenset(t["function"] for t in tagger.top_tags([doc])))
    return out


# trained methods

def _functions(rows: list[Row]) -> list[str]:
    return sorted({f for r in rows for f in r.functions})


def _fit_probs(x_train, rows_train, x_test, classes):
    """one logistic regression per function; a function with no positives scores 0."""
    import numpy as np
    from sklearn.linear_model import LogisticRegression

    probs = np.zeros((x_test.shape[0], len(classes)))
    for j, c in enumerate(classes):
        y = np.array([1 if c in r.functions else 0 for r in rows_train])
        if y.sum() == 0:
            continue
        clf = LogisticRegression(C=LR_C, max_iter=1000, solver="lbfgs")
        clf.fit(x_train, y)
        probs[:, j] = clf.predict_proba(x_test)[:, 1]
    return probs


def _decide(probs, classes, threshold):
    out = []
    for row in probs:
        picked = {classes[j] for j, p in enumerate(row) if p >= threshold}
        if not picked:
            picked = {classes[int(row.argmax())]}
        out.append(frozenset(picked))
    return out


def _tune_threshold(make_x, rows, train_idx, classes):
    """pick the global threshold on out-of-fold probabilities inside the train rows."""
    import numpy as np

    train_rows = [rows[i] for i in train_idx]
    oof = np.zeros((len(train_rows), len(classes)))
    folds = [fold_of(r) for r in train_rows]
    for k in range(FOLDS):
        tr = [i for i, f in enumerate(folds) if f != k]
        te = [i for i, f in enumerate(folds) if f == k]
        if not te or not tr:
            continue
        x_tr, x_te = make_x([train_rows[i] for i in tr], [train_rows[i] for i in te])
        oof[te] = _fit_probs(x_tr, [train_rows[i] for i in tr], x_te, classes)
    truth = [r.functions for r in train_rows]
    best = max(THRESHOLDS, key=lambda t: (micro(truth, _decide(oof, classes, t))[2], -t))
    return best


def lr_predict(make_x, rows, train_idx, test_idx, classes):
    threshold = _tune_threshold(make_x, rows, train_idx, classes)
    train_rows = [rows[i] for i in train_idx]
    test_rows = [rows[i] for i in test_idx]
    x_tr, x_te = make_x(train_rows, test_rows)
    probs = _fit_probs(x_tr, train_rows, x_te, classes)
    return _decide(probs, classes, threshold), threshold


def tfidf_x(train_rows, test_rows):
    from sklearn.feature_extraction.text import TfidfVectorizer

    vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, lowercase=True)
    x_tr = vec.fit_transform([r.doc for r in train_rows])
    return x_tr, vec.transform([r.doc for r in test_rows])


class Embedder:
    def __init__(self, cache_dir: str | None) -> None:
        from fastembed import TextEmbedding

        self.cache_dir = cache_dir
        self.model = TextEmbedding(model_name=EMBED_MODEL, cache_dir=cache_dir, threads=1)
        self.vectors: dict[str, list[float]] = {}

    def revision(self) -> str:
        snaps = Path(self.cache_dir or "") / EMBED_CACHE_DIR / "snapshots"
        found = sorted(p.name for p in snaps.glob("*")) if snaps.is_dir() else []
        return found[0] if found else "unknown"

    def size_mb(self) -> float:
        snaps = Path(self.cache_dir or "") / EMBED_CACHE_DIR / "snapshots"
        total = sum(f.stat().st_size for f in snaps.glob("*/*") if f.is_file())
        return round(total / 1e6, 1)

    def x(self, rows: list[Row]):
        import numpy as np

        todo = [r.doc for r in rows if r.doc not in self.vectors]
        if todo:
            for doc, vec in zip(todo, self.model.embed(todo)):
                self.vectors[doc] = [float(v) for v in vec]
        return np.array([self.vectors[r.doc] for r in rows])

    def make_x(self, train_rows, test_rows):
        return self.x(train_rows), self.x(test_rows)


def knn_predict(emb: Embedder, rows, train_idx, test_idx):
    import numpy as np

    x_tr = emb.x([rows[i] for i in train_idx])
    x_te = emb.x([rows[i] for i in test_idx])
    sims = x_te @ x_tr.T
    return [rows[train_idx[int(np.argmax(s))]].functions for s in sims]


# running everything

def evaluate(rows, emb: Embedder | None):
    classes = _functions(rows)
    train_idx, held_idx = split(rows)
    truth_held = [rows[i].functions for i in held_idx]
    held: dict[str, list[frozenset[str]]] = {}
    thresholds: dict[str, float] = {}
    held["phrase"] = phrase_predict([rows[i] for i in held_idx])
    held["phrase_digest"] = phrase_predict([rows[i] for i in held_idx], digest=True)
    held["tfidf_lr"], thresholds["tfidf_lr"] = lr_predict(tfidf_x, rows, train_idx, held_idx, classes)
    if emb is not None:
        held["embed_lr"], thresholds["embed_lr"] = lr_predict(emb.make_x, rows, train_idx, held_idx, classes)
        held["embed_knn"] = knn_predict(emb, rows, train_idx, held_idx)
    # five-fold grouped cross validation over every row, threshold tuned inside each train part
    oof: dict[str, list[frozenset[str]]] = {k: [frozenset()] * len(rows) for k in held}
    oof["phrase"] = phrase_predict(rows)
    oof["phrase_digest"] = phrase_predict(rows, digest=True)
    for k in range(FOLDS):
        te = [i for i, r in enumerate(rows) if fold_of(r) == k]
        tr = [i for i in range(len(rows)) if i not in set(te)]
        parts = {"tfidf_lr": lr_predict(tfidf_x, rows, tr, te, classes)[0]}
        if emb is not None:
            parts["embed_lr"] = lr_predict(emb.make_x, rows, tr, te, classes)[0]
            parts["embed_knn"] = knn_predict(emb, rows, tr, te)
        for name, pred in parts.items():
            for i, p in zip(te, pred):
                oof[name][i] = p
    return classes, train_idx, held_idx, truth_held, held, thresholds, oof


def timings(rows, emb: Embedder | None):
    from agent_coord.server.concepts.matcher import Tagger

    tagger = Tagger()
    t0 = time.perf_counter()
    for r in rows:
        tagger.top_tags([r.doc])
    out = {"phrase": (time.perf_counter() - t0) * 1000 / len(rows)}
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression

    vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
    x = vec.fit_transform([r.doc for r in rows])
    models = []
    for c in _functions(rows):
        y = [1 if c in r.functions else 0 for r in rows]
        models.append(LogisticRegression(C=LR_C, max_iter=1000).fit(x, y))
    t0 = time.perf_counter()
    for r in rows:
        v = vec.transform([r.doc])
        for m in models:
            m.predict_proba(v)
    out["tfidf_lr"] = (time.perf_counter() - t0) * 1000 / len(rows)
    if emb is not None:
        docs = [r.doc for r in rows]
        t0 = time.perf_counter()
        list(emb.model.embed(docs))
        out["embed_lr"] = (time.perf_counter() - t0) * 1000 / len(docs)
    return out


def _fmt(x: float) -> str:
    return f"{x:.3f}"


def render(rows, classes, train_idx, held_idx, truth_held, held, thresholds, oof, cost, emb) -> str:
    names = list(held)
    lines = [
        "# Concept tagger measurement (cards 976, 1339)",
        "",
        f"- labels: {len(rows)} rows, {len(classes)} functions; held-out slice {len(held_idx)} rows "
        f"({HELD_OUT_PERCENT} percent of groups by name hash), train {len(train_idx)} rows",
        "- labels: 20 toy rows (verbatim lines from docs/skills/office-*/TOY.md) and 80 written rows; builder hand labels, "
        "not yet reviewed by the scout desk. The phrase lists were curated from the same skill docs as the toy rows, "
        "so the toy rows favor the phrase method.",
        f"- seed {SEED}; bootstrap {BOOTSTRAPS} row resamples; threshold grid tuned on train out-of-fold only",
    ]
    if emb is not None:
        lines.append(
            f"- embedding model {EMBED_MODEL}, revision {emb.revision()}, quantized onnx, "
            f"{emb.size_mb()} MB on disk, one CPU thread"
        )
    lines += [
        "",
        "## Held-out slice (all methods, same rows)",
        "",
        "| method | precision | recall | f1 | f1 95 percent interval | f1 minus phrase, 95 percent interval |",
        "|---|---|---|---|---|---|",
    ]
    for name in names:
        p, r, f = micro(truth_held, held[name])
        lo, hi = bootstrap(truth_held, held[name])
        if name == "phrase":
            diff = "baseline"
        else:
            dlo, dhi = bootstrap(truth_held, held[name], held["phrase"])
            diff = f"{dlo:+.3f} to {dhi:+.3f}"
        lines.append(f"| {name} | {_fmt(p)} | {_fmt(r)} | {_fmt(f)} | {lo:.3f} to {hi:.3f} | {diff} |")
    truth_all = [r.functions for r in rows]
    lines += [
        "",
        "## Five-fold grouped cross validation (every row held out once)",
        "",
        "| method | precision | recall | f1 | f1 95 percent interval | f1 minus phrase, 95 percent interval |",
        "|---|---|---|---|---|---|",
    ]
    for name in names:
        p, r, f = micro(truth_all, oof[name])
        lo, hi = bootstrap(truth_all, oof[name])
        diff = "baseline" if name == "phrase" else "%+.3f to %+.3f" % bootstrap(truth_all, oof[name], oof["phrase"])
        lines.append(f"| {name} | {_fmt(p)} | {_fmt(r)} | {_fmt(f)} | {lo:.3f} to {hi:.3f} | {diff} |")
    lines += ["", "## Per function, all rows (cross validation for trained methods)", ""]
    head = "| function | labels | " + " | ".join(f"{n} p / r" for n in names) + " |"
    lines += [head, "|" + "---|" * (2 + len(names))]
    for c in classes:
        support = sum(1 for t in truth_all if c in t)
        cells = []
        for name in names:
            p, r, _ = prf(*counts(truth_all, oof[name], c))
            cells.append(f"{p:.2f} / {r:.2f}")
        lines.append(f"| {c} | {support} | " + " | ".join(cells) + " |")
    lines += ["", "## Cost on one CPU thread", "", "| method | ms per text | artifact |", "|---|---|---|"]
    lines.append(f"| phrase | {cost['phrase']:.3f} | package data, under 0.1 MB |")
    lines.append(f"| tfidf_lr | {cost['tfidf_lr']:.3f} | vocabulary and weights fit on the labels, under 0.1 MB |")
    if "embed_lr" in cost and emb is not None:
        lines.append(f"| embed_lr and embed_knn | {cost['embed_lr']:.1f} (batch of {len(rows)}) | {emb.size_mb()} MB model plus a small head |")
    lines += ["", "## Chosen thresholds (tuned on train out-of-fold)", ""]
    for name, t in thresholds.items():
        lines.append(f"- {name}: {t}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", help="write the markdown report here")
    ap.add_argument("--json", help="write the raw held-out predictions here")
    ap.add_argument("--cache", help="fastembed cache dir holding the pinned model")
    ap.add_argument("--no-embed", action="store_true", help="skip the embedding methods")
    args = ap.parse_args(argv)
    warnings.filterwarnings("ignore", category=FutureWarning)
    rows = load_labels()
    emb = None if args.no_embed else Embedder(args.cache)
    if emb is not None and emb.revision() not in ("unknown", EMBED_REVISION):
        print(f"embedding revision {emb.revision()} is not the pinned {EMBED_REVISION}", file=sys.stderr)
        return 1
    classes, train_idx, held_idx, truth_held, held, thresholds, oof = evaluate(rows, emb)
    cost = timings(rows, emb)
    report = render(rows, classes, train_idx, held_idx, truth_held, held, thresholds, oof, cost, emb)
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
    else:
        sys.stdout.write(report)
    if args.json:
        data = {k: [sorted(p) for p in v] for k, v in held.items()}
        Path(args.json).write_text(json.dumps({"held_out_ids": [rows[i].id for i in held_idx], "pred": data}, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
