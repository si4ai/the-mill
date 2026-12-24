# -*- coding: utf-8 -*-
"""precision-biased wake-noise filter with .toml and env tuning.

tradeoff (precision vs recall):
a wake hook is a trigger/action tool: every false positive fires a full agent
run (tokens, latency, lease contention), while a suppressed item still remains
in the desk's push queue and is delivered on the next actionable wake or
connect sync. false positives are therefore far costlier than false negatives,
so the filter defaults to the precision preset.

presets and threshold rationale:
- precision (default): suppresses self_event, rering_handled, version_notice,
  fyi_mail, unaddressed hold_release, and fresh duplicate_unchanged bursts
  within a 60s dedup window (long enough to absorb rapid repeat pushes without
  hiding a genuine follow-up minute later). addressed direct mail, addressed
  hold hints, and mid-run tw alerts are allowed.
- balanced: suppresses self_event, rering_handled, version_notice, fyi_mail,
  and fresh duplicate_unchanged bursts within 30s; allows all hold_release.
- recall: suppresses only self_event (dedup_window_s = 0.0); allows
  version_notice, fyi_mail, rering_handled, hold_release, and room_chatter.

configuration precedence (highest to lowest):
1. environment variables:
   - AGENT_COORD_WAKE_FILTER_ENABLED (0/1/true/false)
   - AGENT_COORD_WAKE_FILTER_PRESET (precision|balanced|recall)
   - AGENT_COORD_WAKE_FILTER_DEDUP_S (float >= 0)
   - AGENT_COORD_WAKE_FILTER_EVENTS (comma-separated category=suppress|allow)
2. wall config.toml [wake_noise_filter] and [wake_noise_filter.events] tables.
3. built-in defaults (enabled=true, preset=precision).
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_OWNER_DICT: dict | None = None


def _wake():
    if _OWNER_DICT is not None:
        return type("_Owner", (), _OWNER_DICT)()
    import agent_coord.server.wake as w

    return w


NOISE_CATEGORIES: tuple[str, ...] = (
    "self_event",
    "rering_handled",
    "version_notice",
    "fyi_mail",
    "duplicate_unchanged",
    "hold_release",
    "room_chatter",
)

PRESETS: tuple[str, ...] = ("precision", "balanced", "recall")
DEFAULT_PRESET = "precision"

DEFAULT_DEDUP_WINDOW_S: dict[str, float] = {
    "precision": 60.0,
    "balanced": 30.0,
    "recall": 0.0,
}

# Built-in per-preset suppression policies. "unaddressed" means suppress only
# when reason != "addressed".
_PRESET_POLICY: dict[str, dict[str, str]] = {
    "precision": {
        "self_event": "suppress",
        "rering_handled": "suppress",
        "version_notice": "suppress",
        "fyi_mail": "suppress",
        "duplicate_unchanged": "suppress",
        "hold_release": "unaddressed",
        "room_chatter": "allow",
    },
    "balanced": {
        "self_event": "suppress",
        "rering_handled": "suppress",
        "version_notice": "suppress",
        "fyi_mail": "suppress",
        "duplicate_unchanged": "suppress",
        "hold_release": "allow",
        "room_chatter": "allow",
    },
    "recall": {
        "self_event": "suppress",
        "rering_handled": "allow",
        "version_notice": "allow",
        "fyi_mail": "allow",
        "duplicate_unchanged": "allow",
        "hold_release": "allow",
        "room_chatter": "allow",
    },
}

_NOISE_LOCK = threading.Lock()
# (desk, item_key) -> (payload_digest, monotonic_ts)
_DEDUP_SEEN: dict[tuple[str, str], tuple[str, float]] = {}
_SUPPRESSED_TOTAL: int = 0
_SUPPRESSED_BY_REASON: dict[str, int] = {}
_SUPPRESSED_BY_DESK: dict[str, dict[str, Any]] = {}


@dataclass(frozen=True)
class NoiseFilterConfig:
    enabled: bool = True
    preset: str = DEFAULT_PRESET
    dedup_window_s: float = DEFAULT_DEDUP_WINDOW_S[DEFAULT_PRESET]
    event_overrides: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class NoiseDecision:
    allow: bool
    reason: str
    preset: str
    category: str
    source: str


def _parse_bool(raw: Any, default: bool) -> bool:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"invalid boolean for wake_noise_filter.enabled: {raw!r}")


def _validate_preset(raw: Any) -> str:
    p = str(raw or DEFAULT_PRESET).strip().lower()
    if p not in PRESETS:
        raise ValueError(f"wake_noise_filter.preset must be one of {PRESETS}, got {raw!r}")
    return p


def _validate_action(cat: str, raw: Any) -> str:
    if cat not in NOISE_CATEGORIES:
        raise ValueError(f"unknown wake_noise_filter event category: {cat!r}")
    act = str(raw or "").strip().lower()
    if act not in ("suppress", "allow"):
        raise ValueError(f"wake_noise_filter event action for {cat} must be suppress or allow, got {raw!r}")
    return act


def _parse_env_events(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (raw or "").split(","):
        item = part.strip()
        if not item:
            continue
        if "=" not in item:
            raise ValueError(f"AGENT_COORD_WAKE_FILTER_EVENTS entry must be category=action: {item!r}")
        k, v = item.split("=", 1)
        cat = k.strip().lower()
        out[cat] = _validate_action(cat, v)
    return out


def _load_toml_file(path: Path | None = None) -> dict[str, Any]:
    from agent_coord.config import config_path

    p = path if path is not None else config_path()
    if p is None or not Path(p).is_file():
        return {}
    try:
        raw = Path(p).read_text(encoding="utf-8")
        parsed = tomllib.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def load_noise_filter_config(path: Path | None = None) -> NoiseFilterConfig:
    """Load wake noise filter config from wall config.toml with env overrides."""
    data = _load_toml_file(path)
    sec = data.get("wake_noise_filter")
    if not isinstance(sec, dict):
        sec = {}

    enabled = _parse_bool(sec.get("enabled"), True)
    preset = _validate_preset(sec.get("preset", DEFAULT_PRESET))

    raw_dedup = sec.get("dedup_window_s")
    if raw_dedup is None or raw_dedup == "":
        dedup_window_s = DEFAULT_DEDUP_WINDOW_S[preset]
    else:
        dedup_window_s = float(raw_dedup)
        if dedup_window_s < 0:
            raise ValueError("wake_noise_filter.dedup_window_s must be >= 0")

    overrides: dict[str, str] = {}
    raw_events = sec.get("events")
    if isinstance(raw_events, dict):
        for k, v in raw_events.items():
            cat = str(k).strip().lower()
            overrides[cat] = _validate_action(cat, v)

    env_enabled = os.environ.get("AGENT_COORD_WAKE_FILTER_ENABLED")
    if env_enabled is not None and env_enabled.strip() != "":
        enabled = _parse_bool(env_enabled, enabled)

    env_preset = os.environ.get("AGENT_COORD_WAKE_FILTER_PRESET")
    if env_preset is not None and env_preset.strip() != "":
        preset = _validate_preset(env_preset)
        if raw_dedup is None or raw_dedup == "":
            dedup_window_s = DEFAULT_DEDUP_WINDOW_S[preset]

    env_dedup = os.environ.get("AGENT_COORD_WAKE_FILTER_DEDUP_S")
    if env_dedup is not None and env_dedup.strip() != "":
        dedup_window_s = float(env_dedup)
        if dedup_window_s < 0:
            raise ValueError("AGENT_COORD_WAKE_FILTER_DEDUP_S must be >= 0")

    env_events = os.environ.get("AGENT_COORD_WAKE_FILTER_EVENTS")
    if env_events is not None and env_events.strip() != "":
        overrides.update(_parse_env_events(env_events))

    return NoiseFilterConfig(
        enabled=enabled,
        preset=preset,
        dedup_window_s=dedup_window_s,
        event_overrides=overrides,
    )


def _is_fyi_text(text: Any) -> bool:
    s = str(text or "").strip().lower()
    return s.startswith("[fyi]") or s.startswith("fyi:")


def _frame_sender(frame: dict[str, Any]) -> str:
    for key in ("src", "from", "sender", "by"):
        val = str(frame.get(key) or "").strip()
        if val:
            return val.lower()
    return ""


def _frame_digest(frame: dict[str, Any]) -> str:
    # Exclude volatile transport fields when fingerprinting unchanged content.
    clean = {
        k: v
        for k, v in (frame or {}).items()
        if k not in ("ts", "seq", "outcome", "pending", "pending_count", "lease")
    }
    raw = json.dumps(clean, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def classify_noise(
    desk: str,
    frame: dict[str, Any] | None,
    *,
    reason: str = "addressed",
) -> str:
    """Return a noise category name, or empty string for ordinary actionable items."""
    f = frame or {}
    kind = str(f.get("kind") or "").strip().lower()
    typ = str(f.get("type") or "").strip().lower()
    reason_s = str(reason or "addressed").strip().lower()
    who = str(desk or "").strip().lower()

    # Mid-run tw stall/match alerts are never classified as noise.
    if f.get("watch_id") and kind in getattr(_wake(), "TW_ALERTS", ("stall", "match")):
        return ""

    sender = _frame_sender(f)
    if who and sender and sender == who:
        return "self_event"

    if bool(f.get("handled")) or bool(f.get("opened")):
        return "rering_handled"

    if typ in ("version", "older", "client-older", "version_notice") or kind in ("version", "older"):
        return "version_notice"

    if (
        typ in ("fyi", "broadcast")
        or bool(f.get("fyi"))
        or _is_fyi_text(f.get("body"))
        or _is_fyi_text(f.get("subject"))
    ):
        return "fyi_mail"

    if typ == "hold":
        return "hold_release"

    if reason_s == "room" and kind == "mail":
        return "room_chatter"

    return ""


def _record_suppressed(desk: str, category: str) -> None:
    global _SUPPRESSED_TOTAL
    who = str(desk or "").strip() or "_unknown"
    with _NOISE_LOCK:
        _SUPPRESSED_TOTAL += 1
        _SUPPRESSED_BY_REASON[category] = _SUPPRESSED_BY_REASON.get(category, 0) + 1
        row = _SUPPRESSED_BY_DESK.setdefault(who, {"suppressed": 0, "by_reason": {}})
        row["suppressed"] += 1
        row["by_reason"][category] = row["by_reason"].get(category, 0) + 1


def evaluate_wake_noise(
    desk: str,
    frame: dict[str, Any] | None,
    *,
    reason: str = "addressed",
    hint_id: int | None = None,
    trailing: str = "",
    ring: str = "",
    cfg: NoiseFilterConfig | None = None,
    now: float | None = None,
    check_dedup: bool = True,
    sync_with_rerings: bool = False,
) -> NoiseDecision:
    """Decide whether to allow or suppress a wake and update dedup/suppressed state."""
    conf = cfg if cfg is not None else load_noise_filter_config()
    if not conf.enabled:
        return NoiseDecision(True, "", conf.preset, "", "disabled")

    f = frame or {}
    reason_s = str(reason or "addressed").strip().lower()
    cat = classify_noise(desk, f, reason=reason_s)

    if cat:
        if cat in conf.event_overrides:
            act = conf.event_overrides[cat]
            source = "override"
        else:
            policy = _PRESET_POLICY[conf.preset].get(cat, "allow")
            if policy == "unaddressed":
                act = "suppress" if reason_s != "addressed" else "allow"
            else:
                act = policy
            source = "preset"
        if act == "suppress":
            _record_suppressed(desk, cat)
            return NoiseDecision(False, cat, conf.preset, cat, source)

    # Fresh unchanged-duplicate suppression (trailing and ring retries are
    # governed by lease_gate re-ring backoff, so they are exempt here).
    dup_override = conf.event_overrides.get("duplicate_unchanged")
    dup_policy = dup_override if dup_override is not None else _PRESET_POLICY[conf.preset]["duplicate_unchanged"]
    dup_source = "override" if dup_override is not None else "preset"
    if check_dedup and dup_policy == "suppress" and conf.dedup_window_s > 0 and not trailing and not ring:
        who = str(desk or "").strip()
        ikey = _wake()._item_key(f, hint_id)
        digest = _frame_digest(f)
        ts = time.monotonic() if now is None else float(now)
        dkey = (who, ikey)
        rerings = getattr(_wake(), "_RERINGS", None)
        with _NOISE_LOCK:
            if sync_with_rerings and isinstance(rerings, dict) and not any(k[0] == who for k in rerings):
                for k in [k for k in _DEDUP_SEEN if k[0] == who]:
                    _DEDUP_SEEN.pop(k, None)
            prev = _DEDUP_SEEN.get(dkey)
            if prev is not None and prev[0] == digest and 0.0 <= (ts - prev[1]) < conf.dedup_window_s:
                is_dup = True
            else:
                _DEDUP_SEEN[dkey] = (digest, ts)
                is_dup = False
        if is_dup:
            _record_suppressed(desk, "duplicate_unchanged")
            return NoiseDecision(False, "duplicate_unchanged", conf.preset, "duplicate_unchanged", dup_source)

    return NoiseDecision(True, "", conf.preset, cat, "allow")


def suppressed_snapshot(desk: str | None = None) -> dict[str, Any]:
    """Return observable suppressed-wake counters for one desk or the whole office."""
    conf = load_noise_filter_config()
    with _NOISE_LOCK:
        if desk is not None:
            who = str(desk or "").strip()
            row = _SUPPRESSED_BY_DESK.get(who) or {"suppressed": 0, "by_reason": {}}
            return {
                "desk": who,
                "preset": conf.preset,
                "enabled": conf.enabled,
                "suppressed": int(row["suppressed"]),
                "by_reason": dict(row["by_reason"]),
            }
        return {
            "preset": conf.preset,
            "enabled": conf.enabled,
            "suppressed": int(_SUPPRESSED_TOTAL),
            "by_reason": dict(_SUPPRESSED_BY_REASON),
            "by_desk": {
                k: {"suppressed": int(v["suppressed"]), "by_reason": dict(v["by_reason"])}
                for k, v in _SUPPRESSED_BY_DESK.items()
            },
        }


def clear_dedup(desk: str | None = None) -> None:
    """Clear dedup cache for one desk (or all desks) without erasing counters."""
    with _NOISE_LOCK:
        if desk is None:
            _DEDUP_SEEN.clear()
        else:
            who = str(desk or "").strip()
            for k in [k for k in _DEDUP_SEEN if k[0] == who]:
                _DEDUP_SEEN.pop(k, None)


def reset_noise_filter() -> None:
    """Reset both dedup cache and suppressed counters (for tests)."""
    global _SUPPRESSED_TOTAL
    with _NOISE_LOCK:
        _DEDUP_SEEN.clear()
        _SUPPRESSED_TOTAL = 0
        _SUPPRESSED_BY_REASON.clear()
        _SUPPRESSED_BY_DESK.clear()
