"""Desk slug, pointer file paths, and connect PID file checks."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from agent_coord.client.fsreplace import replace_file
from agent_coord.client.route_chain import route_path
from agent_coord.helpers.ident import desk as slug_desk

import agent_coord.client.tw.link as _link


_DESK = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _desk(name: str) -> str:
    who = slug_desk(name)
    if not who or _link._DESK.fullmatch(who) is None:
        raise ValueError("desk required")
    return who


def pointer_path(desk: str) -> Path:
    return route_path(desk).with_suffix(".tw")


def _pid_path(pointer: Path) -> Path:
    return pointer.with_name(pointer.name + ".pid")


def _read_pid_file(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return 0
    if not text.isdigit():
        return 0
    try:
        pid = int(text)
    except ValueError:
        return 0
    return pid if pid > 0 else 0


def _write_pid_beside(pointer: Path, pid: int) -> None:
    """Record the connect pid next to the desk pointer. No secret, no path in errors."""
    who = int(pid)
    if who <= 0:
        raise OSError("server pid mismatch")
    path = _link._pid_path(pointer)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("%s\n" % who, encoding="utf-8")
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    replace_file(tmp, path)
    if os.name != "nt":
        os.chmod(path, 0o600)


def _json_pid(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return 0
    if not text.startswith("{"):
        return 0
    try:
        row = json.loads(text)
    except ValueError:
        return 0
    if not isinstance(row, dict):
        return 0
    raw = row.get("pid")
    if isinstance(raw, bool) or not isinstance(raw, int):
        return 0
    return raw if raw > 0 else 0


def _recorded_connect_pid(desk: str) -> int:
    """Pid already stored on a desk pointer. 0 when none is live."""
    try:
        from agent_coord.client.ws import _pid_alive, connect_starting_path, rpc_bridge_path
    except Exception:
        return 0
    paths: list[Path] = []
    for loader in (rpc_bridge_path, connect_starting_path):
        try:
            paths.append(loader(desk))
        except Exception:
            continue
    for path in paths:
        pid = _link._json_pid(path)
        if pid <= 0:
            continue
        try:
            alive = bool(_pid_alive(pid))
        except Exception:
            alive = False
        if alive:
            return pid
    return 0


def _expected_connect_pid(desk: str, pointer: Path) -> int:
    """Sitting connect pid, if a pointer already records one. Else the beside file."""
    recorded = _link._recorded_connect_pid(desk)
    beside = _link._read_pid_file(_link._pid_path(pointer))
    if recorded > 0:
        if beside != recorded:
            try:
                _link._write_pid_beside(pointer, recorded)
            except OSError:
                pass
        return recorded
    return beside
