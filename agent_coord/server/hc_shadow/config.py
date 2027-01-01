"""shadow-mode settings for the bundled hc candidates.

precedence (highest to lowest):
1. environment:
   - AGENT_COORD_HC_SHADOW=0|1 (also false/true, off/on, no/yes)
   - AGENT_COORD_HC_SHADOW_MODEL_DIR=DIR   external artifact root
   - AGENT_COORD_HC_SHADOW_LOG=PATH        shadow log file
2. office config.toml:
   [hc_shadow]
   enabled = true|false
   model_dir = "DIR"
   log = "PATH"
3. defaults: enabled when the artifact for a classifier is present (bundled
   artifacts ship in the wheel), model dir = the bundled models/ folder, log =
   <office dir>/hc-shadow.jsonl beside config.toml.

an unreadable or malformed config never raises: it falls back to the defaults,
and a bad switch value leaves the lower-precedence value in place.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

ENV_ENABLED = "AGENT_COORD_HC_SHADOW"
ENV_MODEL_DIR = "AGENT_COORD_HC_SHADOW_MODEL_DIR"
ENV_LOG = "AGENT_COORD_HC_SHADOW_LOG"
LOG_NAME = "hc-shadow.jsonl"

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True)
class ShadowConfig:
    enabled: bool = True
    model_dir: Path | None = None
    log_path: Path | None = None


def bundled_model_dir() -> Path:
    return Path(__file__).resolve().parent / "models"


def _parse_bool(raw: object, default: bool) -> bool:
    if isinstance(raw, bool):
        return raw
    s = str(raw if raw is not None else "").strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    return default


def _office_dir() -> Path:
    from agent_coord.config import config_path

    return Path(config_path()).parent


def _toml_section() -> dict:
    try:
        from agent_coord.config import config_path

        p = Path(config_path())
        if not p.is_file():
            return {}
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    sec = data.get("hc_shadow") if isinstance(data, dict) else None
    return sec if isinstance(sec, dict) else {}


def _path_or_none(raw: object, base: Path | None) -> Path | None:
    s = str(raw if raw is not None else "").strip()
    if not s:
        return None
    p = Path(s)
    if not p.is_absolute() and base is not None:
        p = base / p
    return p


def apply_classifier_mode(mode: str | None) -> None:
    """Apply mill wall --classifier-mode to this server process.

    shadow (the default) leaves the existing switch alone, so shadow stays on
    unless AGENT_COORD_HC_SHADOW or config.toml turns it off. off disables
    shadow logging for this process. A bad value is ignored. Never raises.
    """
    try:
        value = str(mode or "shadow").strip().lower()
        if value == "off":
            os.environ[ENV_ENABLED] = "off"
    except Exception:
        return


def load_shadow_config() -> ShadowConfig:
    """read the switch, model dir and log path; never raises."""
    try:
        sec = _toml_section()
        enabled = _parse_bool(sec.get("enabled"), True)
        env_enabled = os.environ.get(ENV_ENABLED)
        if env_enabled is not None and env_enabled.strip() != "":
            enabled = _parse_bool(env_enabled, enabled)
        try:
            office = _office_dir()
        except Exception:
            office = None
        model_dir = _path_or_none(sec.get("model_dir"), office)
        env_model = _path_or_none(os.environ.get(ENV_MODEL_DIR), office)
        if env_model is not None:
            model_dir = env_model
        log_path = _path_or_none(sec.get("log"), office)
        env_log = _path_or_none(os.environ.get(ENV_LOG), office)
        if env_log is not None:
            log_path = env_log
        if log_path is None and office is not None:
            log_path = office / LOG_NAME
        return ShadowConfig(enabled=enabled, model_dir=model_dir, log_path=log_path)
    except Exception:
        return ShadowConfig(enabled=False)
