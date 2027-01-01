"""optional dense encoder for the mill_topics v0002 shadow artifact.

mill_topics v0002 is a linear_logistic head over BAAI/bge-small-en-v1.5
sentence embeddings (384 dims, l2-normalized), the encoder hybrid-classifier
0.2.1 wraps as encoder type sentence_transformer. the embedding weights are
not bundled in the wheel. the encoder is used only when the optional
sentence-transformers package is importable and the weights are already in
the local hugging face cache: the model is loaded with local_files_only, so
shadow scoring never downloads anything.

the model is loaded lazily on the shadow worker thread, on CPU, and kept for
the process. any failure (package missing, weights not cached, load or encode
error, wrong dimension) raises EncoderUnavailable, and the failure is
remembered so later jobs skip without retrying the load. callers turn that
into a structured skip row (fail-open). nothing here runs on a request path.
"""
from __future__ import annotations

import importlib.util
import threading
from typing import Any

ENCODER_MODEL = "BAAI/bge-small-en-v1.5"


class EncoderUnavailable(Exception):
    """dense encoder cannot score here; carries a short reason code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


_LOCK = threading.Lock()
_MODELS: dict[str, Any] = {}
_FAILED: dict[str, str] = {}


def reset() -> None:
    """forget loaded models and remembered failures (tests)."""
    with _LOCK:
        _MODELS.clear()
        _FAILED.clear()


def package_present() -> bool:
    try:
        return importlib.util.find_spec("sentence_transformers") is not None
    except Exception:
        return False


def _load(model_name: str) -> Any:
    if not package_present():
        raise EncoderUnavailable("encoder_package_missing")
    try:
        from sentence_transformers import SentenceTransformer  # type: ignore[import-not-found]  # optional encoder, absent unless installed

        return SentenceTransformer(model_name, device="cpu", local_files_only=True)
    except Exception as exc:
        raise EncoderUnavailable("encoder_weights_unavailable") from exc


def _model(model_name: str) -> Any:
    with _LOCK:
        hit = _MODELS.get(model_name)
        failed = _FAILED.get(model_name)
    if hit is not None:
        return hit
    if failed is not None:
        raise EncoderUnavailable(failed)
    try:
        model = _load(model_name)
    except EncoderUnavailable as exc:
        with _LOCK:
            _FAILED[model_name] = exc.reason
        raise
    with _LOCK:
        _MODELS[model_name] = model
    return model


def encode(text: str, *, model_name: str = ENCODER_MODEL, dims: int = 384) -> list[float]:
    """l2-normalized embedding of one text; raises EncoderUnavailable."""
    model = _model(model_name)
    try:
        raw = model.encode([str(text or "")], normalize_embeddings=True)
        vec = [float(x) for x in raw[0]]
    except Exception as exc:
        raise EncoderUnavailable("encoder_error") from exc
    if len(vec) != int(dims):
        raise EncoderUnavailable("encoder_dims_mismatch")
    return vec

