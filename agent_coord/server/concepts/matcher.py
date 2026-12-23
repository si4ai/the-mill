"""score office-function tags for room text with the shipped phrase lists (card 976).

Zero tokens: one compiled regex over every phrase, longest phrase first, whole
words only. Rules:
- code spans and lines that start with `mill` are dropped first (commands are
  mill words, not office words);
- stop phrases match as whole phrases and score nothing; a longer function
  phrase wins over a stop phrase inside it, so `service desk` still counts
  though `desk` is a stop word;
- each distinct phrase counts once per letter, at its weight (3 anchor,
  2 normal, 1 ambiguous);
- a weight-1 phrase counts only beside a weight-3 anchor of the same function
  in the same letter.
Letters of one room add up per function.
"""
from __future__ import annotations

import re
from functools import cache

from agent_coord.server.concepts import loader

# one global cut, picked on the training rows of tools/concept_bench (train micro f1
# 0.64 at 2, 0.51 at 3); not tuned on the held-out slice
MIN_TAG_WEIGHT = 2
MAX_TAGS = 3

_CODE_SPAN = re.compile(r"`[^`\n]*`")
_MILL_LINE = re.compile(r"^[ \t>*-]*mill(?:[ \t].*)?$", re.MULTILINE)
_SPACES = re.compile(r"\s+")


def _pattern(phrases: list[str]) -> re.Pattern[str]:
    ordered = sorted(set(phrases), key=lambda p: (-len(p), p))
    alts = "|".join(r"\s+".join(re.escape(w) for w in p.split(" ")) for p in ordered)
    return re.compile(rf"(?<![a-z0-9_])(?:{alts})(?![a-z0-9_])")


def clean(text: str) -> str:
    """lowercase text with code spans and mill command lines removed."""
    text = _CODE_SPAN.sub(" ", text)
    text = _MILL_LINE.sub(" ", text)
    return text.lower()


class Tagger:
    def __init__(self, lists: loader.Lists | None = None) -> None:
        self.lists = lists or loader.load()
        self._weights: dict[str, list[tuple[str, int]]] = {}
        for fn, phrases in self.lists.functions.items():
            for p in phrases:
                self._weights.setdefault(p.text, []).append((fn, p.weight))
        self._stop = frozenset(self.lists.stop)
        self._pattern = _pattern(list(self._weights) + list(self._stop))

    def phrases(self, text: str) -> list[str]:
        """distinct scoring phrases found in one letter, in first-seen order."""
        seen: dict[str, None] = {}
        for m in self._pattern.finditer(clean(text)):
            phrase = _SPACES.sub(" ", m.group(0))
            if phrase not in self._stop:
                seen[phrase] = None
        return list(seen)

    def tag_text(self, text: str) -> dict[str, int]:
        """function -> weight for one letter (only functions that score)."""
        found = self.phrases(text)
        anchored = {
            fn
            for phrase in found
            for fn, w in self._weights[phrase]
            if w == loader.ANCHOR
        }
        total: dict[str, int] = {}
        for phrase in found:
            for fn, w in self._weights[phrase]:
                if w == loader.AMBIGUOUS and fn not in anchored:
                    continue
                total[fn] = total.get(fn, 0) + w
        return total

    def tag_letters(self, texts: list[str]) -> dict[str, int]:
        """function -> weight for a room: the per-letter weights added up."""
        total: dict[str, int] = {}
        for text in texts:
            for fn, w in self.tag_text(text).items():
                total[fn] = total.get(fn, 0) + w
        return total

    def top_tags(
        self,
        texts: list[str],
        min_weight: int = MIN_TAG_WEIGHT,
        limit: int = MAX_TAGS,
    ) -> list[dict[str, object]]:
        """the room's strongest functions: weight descending, name ascending."""
        weights = self.tag_letters(texts)
        keep = [(fn, w) for fn, w in weights.items() if w >= min_weight]
        keep.sort(key=lambda fw: (-fw[1], fw[0]))
        return [{"function": fn, "weight": w} for fn, w in keep[:limit]]


@cache
def default_tagger() -> Tagger:
    return Tagger()
