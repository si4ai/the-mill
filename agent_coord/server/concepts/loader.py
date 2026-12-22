"""load and check the phrase lists that ship in lists/ (card 976).

One `<function>.tsv` per office function plus `mill-meta.tsv`; lines are
`phrase<TAB>weight[<TAB>wikidata id]`, utf-8, lowercase, sorted, `#` comments.
`_ambiguous.txt` maps a phrase to the functions that share it and `_stop.txt`
holds mill-only words that never score. A bad file raises ListError with the
file and line, so a broken list fails the tests and the first load.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

LISTS_DIR = Path(__file__).resolve().parent / "lists"
ANCHOR = 3
AMBIGUOUS = 1
WEIGHTS = (1, 2, 3)
META = "mill-meta"
_AMBIGUOUS_FILE = "_ambiguous.txt"
_STOP_FILE = "_stop.txt"


class ListError(ValueError):
    """a phrase list file is malformed or disagrees with a sibling file."""


@dataclass(frozen=True)
class Phrase:
    text: str
    weight: int
    wikidata: str


@dataclass(frozen=True)
class Lists:
    functions: dict[str, tuple[Phrase, ...]]
    ambiguous: dict[str, tuple[str, ...]]
    stop: tuple[str, ...]


def _rows(path: Path) -> list[tuple[int, list[str]]]:
    out: list[tuple[int, list[str]]] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
        if not line or line.startswith("#"):
            continue
        out.append((n, line.split("\t")))
    return out


def _check_phrase(path: Path, n: int, text: str) -> None:
    where = f"{path.name}:{n}"
    if not text or text != text.strip() or "  " in text:
        raise ListError(f"{where}: phrase has stray spaces: {text!r}")
    if text != text.lower():
        raise ListError(f"{where}: phrase is not lowercase: {text!r}")


def _load_function(path: Path) -> tuple[Phrase, ...]:
    out: list[Phrase] = []
    for n, cols in _rows(path):
        if len(cols) not in (2, 3):
            raise ListError(f"{path.name}:{n}: want phrase, weight[, wikidata id]")
        _check_phrase(path, n, cols[0])
        if not cols[1].isdigit() or int(cols[1]) not in WEIGHTS:
            raise ListError(f"{path.name}:{n}: weight must be 1, 2 or 3: {cols[1]!r}")
        wikidata = cols[2] if len(cols) == 3 else ""
        out.append(Phrase(cols[0], int(cols[1]), wikidata))
    texts = [p.text for p in out]
    if texts != sorted(texts):
        raise ListError(f"{path.name}: phrases are not sorted")
    if len(set(texts)) != len(texts):
        raise ListError(f"{path.name}: duplicate phrase")
    return tuple(out)


def _load_ambiguous(path: Path) -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for n, cols in _rows(path):
        if len(cols) != 2 or not cols[1]:
            raise ListError(f"{path.name}:{n}: want phrase<TAB>function,function")
        _check_phrase(path, n, cols[0])
        if cols[0] in out:
            raise ListError(f"{path.name}:{n}: duplicate phrase {cols[0]!r}")
        out[cols[0]] = tuple(cols[1].split(","))
    return out


def _load_stop(path: Path) -> tuple[str, ...]:
    out: list[str] = []
    for n, cols in _rows(path):
        if len(cols) != 1:
            raise ListError(f"{path.name}:{n}: one phrase per line")
        _check_phrase(path, n, cols[0])
        out.append(cols[0])
    if len(set(out)) != len(out):
        raise ListError(f"{path.name}: duplicate phrase")
    return tuple(out)


def _cross_check(lists: Lists) -> None:
    owners: dict[str, list[tuple[str, int]]] = {}
    for fn, phrases in lists.functions.items():
        for p in phrases:
            owners.setdefault(p.text, []).append((fn, p.weight))
    stop = set(lists.stop)
    for text, who in owners.items():
        if text in stop:
            raise ListError(f"{text!r} is in {_STOP_FILE} and in {who[0][0]}")
        names = sorted(fn for fn, _ in who)
        weak = sorted(fn for fn, w in who if w == AMBIGUOUS)
        if len(who) > 1 and weak != names:
            raise ListError(f"{text!r} is shared by {names} and must be weight 1 in each")
        if weak and lists.ambiguous.get(text) != tuple(weak):
            raise ListError(
                f"{text!r} is weight 1 in {weak} but {_AMBIGUOUS_FILE} has "
                f"{list(lists.ambiguous.get(text, ()))}"
            )
    for text, fns in lists.ambiguous.items():
        if text not in owners:
            raise ListError(f"{_AMBIGUOUS_FILE}: {text!r} is in no function file")
        if list(fns) != sorted(fns):
            raise ListError(f"{_AMBIGUOUS_FILE}: functions of {text!r} are not sorted")
        for fn in fns:
            if (fn, AMBIGUOUS) not in owners[text]:
                raise ListError(f"{_AMBIGUOUS_FILE}: {text!r} is not weight 1 in {fn}")
    for fn, phrases in lists.functions.items():
        if fn != META and not any(p.weight == ANCHOR for p in phrases):
            raise ListError(f"{fn}: no weight-3 anchor phrase")


def load(directory: Path | None = None) -> Lists:
    root = directory or LISTS_DIR
    functions = {
        path.stem: _load_function(path) for path in sorted(root.glob("*.tsv"))
    }
    if not functions:
        raise ListError(f"no *.tsv phrase lists in {root}")
    lists = Lists(
        functions=functions,
        ambiguous=_load_ambiguous(root / _AMBIGUOUS_FILE),
        stop=_load_stop(root / _STOP_FILE),
    )
    _cross_check(lists)
    return lists
