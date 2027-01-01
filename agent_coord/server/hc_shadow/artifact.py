"""load and validate one hc artifact version for shadow scoring.

layout (same as an hc artifact store): <root>/<classifier>/<version>/ with
head.json, calibrator.json, profiles.json and manifest.json.

root order: the configured external model dir when set, else the bundled
models/ folder. a missing, unreadable, corrupt, or mismatched artifact raises
ArtifactUnavailable, which callers turn into a no-op (fail-open).

integrity: when the manifest lists sha256 digests under "files", each listed
file must match, allowing only lf/crlf line-ending conversion in json files,
so a truncated or edited artifact is refused rather than scored with wrong
weights.
"""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_coord.server.hc_shadow.config import bundled_model_dir

VERSIONS: dict[str, str] = {
    "mill_wake": "v0001",
    "mill_topics": "v0002",
}

# encoders shadow scoring supports (manifest encoder_type; absent means hash_projection).
ENCODER_TYPES = frozenset({"hash_projection", "sentence_transformer"})
DENSE_ENCODER_MODEL = "BAAI/bge-small-en-v1.5"

# profiles logged per classifier, and the operating profile whose prediction is
# the headline shadow decision. see scoring.py for the tradeoff rationale.
SHADOW_PROFILES: dict[str, tuple[str, ...]] = {
    "mill_wake": ("precision",),
    "mill_topics": ("balanced", "recall"),
}
OPERATING_PROFILE: dict[str, str] = {
    "mill_wake": "precision",
    "mill_topics": "balanced",
}


class ArtifactUnavailable(Exception):
    """artifact missing, corrupt or unsupported; shadow scoring is skipped."""


@dataclass(frozen=True)
class LoadedArtifact:
    classifier: str
    version: str
    head: dict[str, Any]
    calibrator: dict[str, Any] | None
    profiles: dict[str, Any]
    manifest: dict[str, Any]
    source: str  # bundled | external

    @property
    def dims(self) -> int:
        return int(self.head["dims"])

    @property
    def encoder_type(self) -> str:
        return str(self.manifest.get("encoder_type") or "hash_projection")

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(str(x) for x in self.head["labels"])


_CACHE: dict[tuple[str, str, str], LoadedArtifact] = {}
_LOCK = threading.Lock()


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ArtifactUnavailable(f"missing {path.name}") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArtifactUnavailable(f"unreadable {path.name}: {type(exc).__name__}") from exc


def _check_digest(path: Path, want: str) -> None:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ArtifactUnavailable(f"unreadable {path.name}: {type(exc).__name__}") from exc
    expected = str(want).lower()
    if hashlib.sha256(raw).hexdigest() == expected:
        return
    # a checkout or text-mode write may convert json line endings in either
    # direction: mill_wake was hashed with lf, mill_topics with crlf.
    if path.suffix.lower() == ".json":
        lf = raw.replace(b"\r\n", b"\n")
        for candidate in (lf, lf.replace(b"\n", b"\r\n")):
            if hashlib.sha256(candidate).hexdigest() == expected:
                return
    raise ArtifactUnavailable(f"digest mismatch for {path.name}")


def _validate(classifier: str, head: Any, calibrator: Any, profiles: Any, manifest: Any) -> None:
    if not isinstance(head, dict) or head.get("type") != "linear_logistic":
        raise ArtifactUnavailable("unsupported head")
    labels = head.get("labels")
    if not isinstance(labels, list) or not labels:
        raise ArtifactUnavailable("head has no labels")
    dims = head.get("dims")
    if not isinstance(dims, int) or dims <= 0:
        raise ArtifactUnavailable("head dims invalid")
    weights, biases = head.get("weights"), head.get("biases")
    if not isinstance(weights, dict) or not isinstance(biases, dict):
        raise ArtifactUnavailable("head weights invalid")
    for label in labels:
        w = weights.get(label)
        if not isinstance(w, list) or len(w) != dims or label not in biases:
            raise ArtifactUnavailable(f"head weights invalid for {label}")
        try:
            [float(x) for x in w]
            float(biases[label])
        except (TypeError, ValueError) as exc:
            raise ArtifactUnavailable("head weights not numeric") from exc
    if calibrator is not None:
        if not isinstance(calibrator, dict):
            raise ArtifactUnavailable("calibrator invalid")
        method = calibrator.get("method")
        if method == "temperature":
            try:
                t = float(calibrator["temperature"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ArtifactUnavailable("temperature invalid") from exc
            if not t > 0.0:
                raise ArtifactUnavailable("temperature invalid")
        elif method not in (None, "none", "isotonic"):
            raise ArtifactUnavailable(f"unsupported calibrator {method!r}")
        if method == "isotonic":
            knots = calibrator.get("knots")
            if not isinstance(knots, list):
                raise ArtifactUnavailable("isotonic knots invalid")
            try:
                xs = [float(k[0]) for k in knots]
                [float(k[1]) for k in knots]
            except (TypeError, ValueError, IndexError) as exc:
                raise ArtifactUnavailable("isotonic knots invalid") from exc
            if xs != sorted(xs):
                raise ArtifactUnavailable("isotonic knots not sorted")
    if not isinstance(profiles, dict):
        raise ArtifactUnavailable("profiles invalid")
    for name in SHADOW_PROFILES.get(classifier, ()):
        prof = profiles.get(name)
        if not isinstance(prof, dict) or not isinstance(prof.get("default_band"), dict):
            raise ArtifactUnavailable(f"profile {name} missing")
        try:
            float(prof["default_band"]["low"])
            float(prof["default_band"]["high"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ArtifactUnavailable(f"profile {name} band invalid") from exc
    if not isinstance(manifest, dict):
        raise ArtifactUnavailable("manifest invalid")
    if manifest.get("classifier") not in (None, classifier):
        raise ArtifactUnavailable("manifest classifier mismatch")
    encoder_type = manifest.get("encoder_type") or "hash_projection"
    if encoder_type not in ENCODER_TYPES:
        raise ArtifactUnavailable("unsupported encoder")
    if encoder_type == "sentence_transformer" and manifest.get("encoder_model") not in (None, DENSE_ENCODER_MODEL):
        raise ArtifactUnavailable("unsupported encoder model")


def load_artifact(
    classifier: str,
    *,
    model_dir: Path | None = None,
    version: str | None = None,
) -> LoadedArtifact:
    """load one artifact; raises ArtifactUnavailable on any problem."""
    if classifier not in SHADOW_PROFILES:
        raise ArtifactUnavailable(f"unknown shadow classifier {classifier}")
    if version is None:
        version = VERSIONS[classifier]
    external = model_dir is not None
    root = Path(model_dir) if external else bundled_model_dir()
    base = root / classifier / version
    key = (str(base), classifier, version)
    with _LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return hit
    if not base.is_dir():
        raise ArtifactUnavailable(f"no artifact dir for {classifier}")
    manifest = _read_json(base / "manifest.json")
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if isinstance(files, dict):
        for name, digest in files.items():
            if Path(str(name)).name != str(name):
                raise ArtifactUnavailable("manifest file name invalid")
            _check_digest(base / str(name), str(digest))
    head = _read_json(base / "head.json")
    cal_path = base / "calibrator.json"
    calibrator = _read_json(cal_path) if cal_path.exists() else None
    profiles = _read_json(base / "profiles.json")
    _validate(classifier, head, calibrator, profiles, manifest)
    loaded = LoadedArtifact(
        classifier=classifier,
        version=version,
        head=head,
        calibrator=calibrator,
        profiles=profiles,
        manifest=manifest,
        source="external" if external else "bundled",
    )
    with _LOCK:
        _CACHE[key] = loaded
    return loaded
