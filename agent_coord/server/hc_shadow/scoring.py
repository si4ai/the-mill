"""pure-python scoring for bundled hc artifacts.

reproduces hybrid-classifier 0.2.1 serving for encoder hash_projection
(word tokens plus char 3-grams, blake2b signed hashing, l2 norm), head
linear_logistic (sigmoid of the dot product), and calibrator isotonic
(linear interpolation between knots, clamped at the ends). no third-party
dependency and no hybrid-classifier import.

band semantics match hc ThresholdBand.classify_score: a score above high is
accept, a score below low is reject, and a score inside [low, high] is gray.
with no judge, a gray label takes the profile gray_fallback:
- reject (precision): gray counts as not predicted;
- accept (recall): gray counts as predicted;
- undecided (balanced): gray counts as not predicted and is flagged gray.

precision-vs-recall tradeoff (shadow only; nothing here acts):
- mill_wake is a wake filter, a trigger/action tool: a false wake spends a full
  agent run, while a missed wake leaves the item queued for the next wake or
  connect sync. it uses the precision profile (band 0.05/0.15, gray fallback
  reject). held-out: f1 0.4222, precision 0.4043, recall 0.4419, gray 30.94%.
- mill_topics tags rooms, cards and letters for discovery, where a missed topic
  hides an item and an extra tag costs one noisy tag. the v0002 candidate's
  default profile is balanced (band 0.30/0.40, gray fallback undecided; scout
  150-item blind gold micro f1 0.7114, precision 0.7067, recall 0.7162, gray
  18.67%). the recall profile (band 0.15/0.35, gray fallback accept) is logged
  beside it because discovery prefers extra candidate tags; the precision
  profile is not logged.
mill_topics v0002 uses temperature calibration (T 0.25) over bge-small-en-v1.5
embeddings (encoder.py); mill_wake v0001 keeps hash projection and isotonic
calibration.
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Any, Sequence

TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+")


@dataclass(frozen=True)
class LabelDecision:
    label: str
    score: float
    band: str  # accept | gray | reject (before the gray fallback)
    predicted: bool  # after the gray fallback
    gray: bool


def hash_projection(text: str, dims: int) -> list[float]:
    """match hybrid-classifier hash_projection for one text."""
    if dims <= 0:
        raise ValueError("dims must be positive")
    vec = [0.0] * dims
    features: list[str] = []
    for tok in TOKEN_RE.findall(str(text or "").lower()):
        features.append(f"w:{tok}")
        if len(tok) >= 3:
            for i in range(len(tok) - 2):
                features.append(f"c:{tok[i:i + 3]}")
    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        raw = int.from_bytes(digest, "little")
        sign = 1.0 if ((raw >> 63) & 1) == 0 else -1.0
        vec[raw % dims] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        vec = [v / norm for v in vec]
    return vec


def sigmoid(z: float) -> float:
    if z >= 0.0:
        return 1.0 / (1.0 + math.exp(-min(z, 60.0)))
    ez = math.exp(max(z, -60.0))
    return ez / (1.0 + ez)


def raw_scores(head: dict[str, Any], vector: Sequence[float]) -> dict[str, float]:
    dims = int(head["dims"])
    if len(vector) != dims:
        raise ValueError(f"expected feature dim {dims}, got {len(vector)}")
    out: dict[str, float] = {}
    for label in head["labels"]:
        weights = head["weights"][label]
        z = float(head["biases"][label]) + sum(float(w) * float(x) for w, x in zip(weights, vector))
        out[str(label)] = sigmoid(z)
    return out


def isotonic(knots: Sequence[tuple[float, float]], prob: float) -> float:
    """match hc IsotonicCalibrator._interp."""
    p = min(max(float(prob), 0.0), 1.0)
    if not knots:
        return p
    if p <= knots[0][0]:
        return knots[0][1]
    if p >= knots[-1][0]:
        return knots[-1][1]
    lo, hi = 0, len(knots) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if knots[mid][0] <= p:
            lo = mid
        else:
            hi = mid
    x0, y0 = knots[lo]
    x1, y1 = knots[hi]
    if x1 <= x0:
        return y0
    t = (p - x0) / (x1 - x0)
    return min(max(y0 + t * (y1 - y0), 0.0), 1.0)


def calibrate(calibrator: dict[str, Any] | None, scores: dict[str, float]) -> dict[str, float]:
    if not calibrator or calibrator.get("method") in (None, "none"):
        return dict(scores)
    method = calibrator.get("method")
    if method == "isotonic":
        knots = [(float(a), float(b)) for a, b in calibrator.get("knots", ())]
        return {label: isotonic(knots, p) for label, p in scores.items()}
    if method == "temperature":
        t = float(calibrator["temperature"])
        if not t > 0.0:
            raise ValueError("temperature must be positive")
        return {label: temperature_scale(p, t) for label, p in scores.items()}
    raise ValueError(f"unsupported calibrator {method!r}")


def temperature_scale(prob: float, temperature: float) -> float:
    """match hc TemperatureCalibrator.transform_row: sigmoid(logit(p) / T)."""
    cp = min(max(float(prob), 1e-6), 1.0 - 1e-6)
    return sigmoid(math.log(cp / (1.0 - cp)) / float(temperature))


def band_of(score: float, low: float, high: float) -> str:
    if score > high:
        return "accept"
    if score < low:
        return "reject"
    return "gray"


def decide_profile(scores: dict[str, float], profile: dict[str, Any]) -> list[LabelDecision]:
    """per-label band and post-fallback prediction under one profile."""
    fallback = str(profile.get("gray_fallback", "undecided"))
    default_band = profile["default_band"]
    class_bands = profile.get("class_bands") or {}
    out: list[LabelDecision] = []
    for label, score in scores.items():
        band = class_bands.get(label, default_band)
        b = band_of(float(score), float(band["low"]), float(band["high"]))
        if b == "accept":
            predicted = True
        elif b == "reject":
            predicted = False
        else:
            predicted = fallback == "accept"
        out.append(LabelDecision(label, float(score), b, predicted, b == "gray"))
    return out
