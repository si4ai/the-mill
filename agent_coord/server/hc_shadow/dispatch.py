"""bounded background queue for shadow scoring.

request and wake paths only enqueue a small job (non-blocking put). one daemon
worker scores jobs and appends shadow rows, so scoring and file IO never add
latency to a wake POST or an ingest reply. when the queue is full the job is
dropped and counted; when shadow mode is off or the artifact is unavailable
the job is a no-op. nothing here raises into a caller.
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from agent_coord.server.hc_shadow import artifact as art
from agent_coord.server.hc_shadow import config as cfg
from agent_coord.server.hc_shadow import encoder
from agent_coord.server.hc_shadow import scoring
from agent_coord.server.hc_shadow import telemetry

QUEUE_MAX = 256

LiveFn = Callable[[], Any]


@dataclass
class ShadowJob:
    item_kind: str  # wake | letter | card
    item_id: str
    text: str
    classifiers: tuple[str, ...]
    live: dict[str, Any] = field(default_factory=dict)
    live_fn: LiveFn | None = None
    desk: str = ""


_Q: "queue.Queue[ShadowJob]" = queue.Queue(maxsize=QUEUE_MAX)
_WORKER: threading.Thread | None = None
_LOCK = threading.Lock()
_COUNTS: dict[str, int] = {"queued": 0, "dropped_full": 0, "scored": 0, "unavailable": 0, "errors": 0}


def counts() -> dict[str, int]:
    with _LOCK:
        return dict(_COUNTS)


def _bump(key: str, n: int = 1) -> None:
    with _LOCK:
        _COUNTS[key] = _COUNTS.get(key, 0) + n


def reset_counts() -> None:
    with _LOCK:
        for k in _COUNTS:
            _COUNTS[k] = 0


def score_text(loaded: art.LoadedArtifact, text: str) -> dict[str, Any]:
    """score one text; return per-profile decisions plus the headline prediction."""
    if loaded.encoder_type == "sentence_transformer":
        vec = encoder.encode(text, model_name=art.DENSE_ENCODER_MODEL, dims=loaded.dims)
    else:
        vec = scoring.hash_projection(text, loaded.dims)
    scores = scoring.calibrate(loaded.calibrator, scoring.raw_scores(loaded.head, vec))
    by_profile: dict[str, Any] = {}
    for name in art.SHADOW_PROFILES[loaded.classifier]:
        decisions = scoring.decide_profile(scores, loaded.profiles[name])
        by_profile[name] = {
            "predicted_labels": [d.label for d in decisions if d.predicted],
            "gray_labels": [d.label for d in decisions if d.gray],
            "gray": any(d.gray for d in decisions),
            "bands": {d.label: d.band for d in decisions},
        }
    op = art.OPERATING_PROFILE[loaded.classifier]
    return {
        "scores": {k: round(float(v), 6) for k, v in scores.items()},
        "operating_profile": op,
        "predicted_labels": by_profile[op]["predicted_labels"],
        "gray": by_profile[op]["gray"],
        "gray_labels": by_profile[op]["gray_labels"],
        "profiles": by_profile,
    }


def _skip_row(
    job: ShadowJob,
    loaded: art.LoadedArtifact,
    live: dict[str, Any],
    now: str,
    reason: str,
) -> dict[str, Any]:
    """structured row for an item the classifier could not score (no prediction)."""
    row: dict[str, Any] = {
        "ts": now,
        "mode": "shadow",
        "classifier": loaded.classifier,
        "artifact_version": loaded.version,
        "artifact_source": loaded.source,
        "item_kind": job.item_kind,
        "item_id": str(job.item_id),
        "input_hash": telemetry.text_hash(job.text),
        "live": live,
        "status": "skipped",
        "skip_reason": reason,
    }
    if job.desk:
        row["desk"] = job.desk
    return row


def build_rows(job: ShadowJob, conf: cfg.ShadowConfig) -> list[dict[str, Any]]:
    live = dict(job.live)
    if job.live_fn is not None:
        try:
            extra = job.live_fn()
            if isinstance(extra, dict):
                live.update(extra)
        except Exception:
            live["live_tags_error"] = True
    rows: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for classifier in job.classifiers:
        try:
            loaded = art.load_artifact(classifier, model_dir=conf.model_dir)
        except art.ArtifactUnavailable:
            _bump("unavailable")
            continue
        started = time.perf_counter()
        try:
            result = score_text(loaded, job.text)
        except encoder.EncoderUnavailable as exc:
            _bump("unavailable")
            rows.append(_skip_row(job, loaded, live, now, exc.reason))
            continue
        row = {
            "ts": now,
            "mode": "shadow",
            "classifier": classifier,
            "artifact_version": loaded.version,
            "artifact_source": loaded.source,
            "item_kind": job.item_kind,
            "item_id": str(job.item_id),
            "input_hash": telemetry.text_hash(job.text),
            "live": live,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
        }
        if job.desk:
            row["desk"] = job.desk
        row.update(result)
        rows.append(row)
        _bump("scored")
    return rows


def process(job: ShadowJob) -> None:
    """score one job and append its rows; never raises."""
    try:
        conf = cfg.load_shadow_config()
        if not conf.enabled or conf.log_path is None:
            return
        rows = build_rows(job, conf)
        if rows:
            telemetry.append_rows(Path(conf.log_path), rows)
    except Exception:
        _bump("errors")


def _run() -> None:
    while True:
        job = _Q.get()
        try:
            process(job)
        finally:
            _Q.task_done()


def _ensure_worker() -> None:
    global _WORKER
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(target=_run, name="mill-hc-shadow", daemon=True)
        _WORKER.start()


def submit(job: ShadowJob) -> bool:
    """enqueue without blocking; return False when dropped."""
    try:
        _ensure_worker()
        _Q.put_nowait(job)
        _bump("queued")
        return True
    except queue.Full:
        _bump("dropped_full")
        return False
    except Exception:
        _bump("errors")
        return False


def drain(timeout: float = 5.0) -> bool:
    """wait until queued jobs are processed (tests and shutdown checks)."""
    deadline = time.monotonic() + timeout
    while _Q.unfinished_tasks and time.monotonic() < deadline:
        time.sleep(0.01)
    return not _Q.unfinished_tasks
