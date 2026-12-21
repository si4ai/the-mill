"""Mill update: pip, SQL and wall recycle plan, connect holders, and run_update.

Split out of agent_coord/install/host.py with no behavior change.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import sysconfig
import tempfile
import time
from pathlib import Path
from typing import Any

from agent_coord.config import DEFAULTS, config_path, settings

_OWNER_DICT: dict | None = None


class _OwnerView:
    """Attribute access to one host module's namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _host():
    """The host module these names belong to, looked up per call.

    Every name that lived at the top of the former host.py is read through
    it, so a test or caller that patches or replaces agent_coord.install.host.<name>
    is seen here exactly as when the code lived in host.py. The namespace dict
    is used, so a copy of the package __init__ loaded from __file__ under
    another module name still resolves to its own state.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        ns = sys.modules["agent_coord.install.host"].__dict__
    return _OwnerView(ns)


def mill_source_tree(cwd: Path | None = None) -> bool:
    """True when cwd is the mill source tree (pyproject name the-mill + agent_coord)."""
    here = Path(cwd or Path.cwd()).resolve()
    if not (here / "agent_coord").is_dir():
        return False
    pyproject = here / "pyproject.toml"
    if not pyproject.is_file():
        return False
    try:
        text = pyproject.read_text(encoding="utf-8")
    except OSError:
        return False
    return 'name = "the-mill"' in text or "name = 'the-mill'" in text


def update_pip_cmd() -> list[str]:
    """PyPI bump only. Never pip install ."""
    cmd = [sys.executable or "python", "-m", "pip", "install", "-U"]
    if os.name != "nt" and getattr(sys, "prefix", "") == getattr(sys, "base_prefix", ""):
        cmd.append("--break-system-packages")
    cmd.append("the-mill")
    return cmd


# pip replaces this file. A live `mill connect` locks it on Windows.
CONNECT_HOLDS_MILL = (
    "a running mill connect holds Scripts\\mill.exe; stop that connect before install"
)


def mill_script_exe() -> Path:
    """Console script pip install -U will replace for this interpreter."""
    name = "mill.exe" if os.name == "nt" else "mill"
    return Path(sysconfig.get_path("scripts")) / name


def cmdline_is_connect(command_line: str) -> bool:
    """True when an argv word is connect (a live mill connect, not update)."""
    for part in (command_line or "").split():
        base = part.strip('"').strip("'")
        leaf = base.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if leaf == "connect":
            return True
    return False


def _image_matches_mill_exe(image: str, exe: Path) -> bool:
    if not image:
        return False
    try:
        got = Path(image).resolve()
        want = exe.resolve()
    except OSError:
        got = Path(image)
        want = exe
    return str(got).casefold() == str(want).casefold()


def _windows_connect_pids(exe: Path, me: int) -> list[int]:
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='mill.exe'\" | "
        "Select-Object ProcessId,ExecutablePath,CommandLine | "
        "ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise OSError("connect scan failed") from e
    if proc.returncode != 0:
        raise OSError("connect scan failed")
    raw = (proc.stdout or "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise OSError("connect scan failed") from e
    rows = data if isinstance(data, list) else [data]
    found: list[int] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            pid = int(row.get("ProcessId") or 0)
        except (TypeError, ValueError):
            continue
        if pid <= 0 or pid == me:
            continue
        image = str(row.get("ExecutablePath") or "")
        # Name filter is already mill.exe. A different path is a different install.
        if image and not _host()._image_matches_mill_exe(image, exe):
            continue
        if _host().cmdline_is_connect(str(row.get("CommandLine") or "")):
            found.append(pid)
    return found


def _posix_connect_pids(exe: Path, me: int) -> list[int]:
    root = Path("/proc")
    if not root.is_dir():
        return []
    try:
        want = str(exe.resolve())
    except OSError:
        want = str(exe)
    found: list[int] = []
    for entry in root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == me:
            continue
        try:
            image = os.readlink(entry / "exe")
        except OSError:
            continue
        image = image.split(" (deleted)", 1)[0]
        if not _host()._image_matches_mill_exe(image, exe) and image != want:
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        args = [part.decode("utf-8", "replace") for part in raw.split(b"\x00") if part]
        if any(_host().cmdline_is_connect(arg) for arg in args):
            found.append(pid)
    return found


def default_connect_pids() -> list[int]:
    """Other pids whose image is this interpreter's mill script and argv is connect.

    Read-only. Does not stop those processes.
    """
    exe = _host().mill_script_exe()
    me = os.getpid()
    if os.name == "nt":
        return _host()._windows_connect_pids(exe, me)
    return _host()._posix_connect_pids(exe, me)


def _connect_holders(connect_pids) -> tuple[list[int], str]:
    fn = _host().default_connect_pids if connect_pids is None else connect_pids
    try:
        raw = fn()
    except OSError:
        return [], "could not check for a running mill connect"
    pids: list[int] = []
    for item in raw or []:
        try:
            pid = int(item)
        except (TypeError, ValueError):
            continue
        if pid > 0:
            pids.append(pid)
    return pids, ""


def wall_import_check_cmd() -> list[str]:
    """Import the installed package and the ASGI app. Not an HTTP probe."""
    code = (
        "import agent_coord; "
        "from agent_coord.server.asgi import make_asgi_app; "
        "raise SystemExit(0 if callable(make_asgi_app) else 1)"
    )
    return [sys.executable or "python", "-c", code]


def sql_install_cmd(*, apply: bool) -> list[str]:
    """mill install sql with the pack just installed: check the book's SQL stamp;
    apply adds --apply (migrate.ensure, the one migration entry). mill update
    passes apply=False: it flags stale SQL and never applies it (#616)."""
    cmd = [sys.executable or "python", "-m", "agent_coord", "install", "sql"]
    return cmd + ["--apply"] if apply else cmd


SQL_STALE_NEXT = (
    "SQL is not applied by mill update. Back up the book and run the throwaway A/B"
    " (BUILD.md), then run: mill install sql --apply. /health is 503 while the"
    " book's SQL is not this pack's."
)


def _sql_check(rec) -> tuple[str, dict[str, str], str]:
    """Read mill install sql (no apply): schema current|stale|unchecked, book/pack, error."""
    code = int(getattr(rec, "returncode", 1) or 0)
    if code == 0:
        return "current", {}, ""
    out = getattr(rec, "stdout", None) or ""
    try:
        row = json.loads(out)
    except (TypeError, ValueError):
        row = None
    if isinstance(row, dict) and row.get("ok") is False and "book" in row:
        st = {"book": str(row.get("book") or ""), "pack": str(row.get("pack") or "")}
        return "stale", st, "book SQL is not this pack's (book %s, pack %s); run: mill install sql --apply" % (
            st["book"] or "none",
            st["pack"],
        )
    err = (getattr(rec, "stderr", None) or out or "")[:300].strip() or f"sql check exit {code}"
    return "unchecked", {}, err + "; the SQL stamp was not read. Check the book, then run: mill install sql"


def update_plan(*, cwd: Path | None = None, dest: Path | None = None) -> dict[str, Any]:
    """Dry-run mill update. Refuse mill source tree; reuse dest; no wipe/smash."""
    here = Path(cwd or Path.cwd()).resolve()
    office = dest or _host().office_dir()
    already = (office / "config.toml").is_file()
    base: dict[str, Any] = {
        "cwd": str(here),
        "dest": str(office),
        "dest_action": "keep" if already else "absent",
        "wipe": False,
        "smash": False,
        "schema": "not-run",
        "cmd": _host().update_pip_cmd(),
        "sql": _host().sql_install_cmd(apply=False),
        "recycle": _host().wall_recycle_cmds(),
    }
    if _host().mill_source_tree(here):
        return {
            **base,
            "ok": False,
            "refused": "mill-source-tree",
            "reason": "mill update refuses mill git/source tree; pack/PyPI only (not pip install .)",
        }
    return {
        **base,
        "ok": True,
        "note": "non-git cwd pip install -U the-mill; does not smash dest",
        "skill": "after mill update: copy the pack skill.md (path in the mill join note) over mill-desk/SKILL.md (mill briefing howto-ai). Restart the TUI.",
    }


def run_update(
    *,
    apply: bool = True,
    cwd: Path | None = None,
    dest: Path | None = None,
    run_cmd=None,
    private_ips: list[str] | None = None,
    already_admin: bool | None = None,
    stop_wait_s: float = 30.0,
    stop_poll_s: float = 0.25,
    connect_pids=None,
) -> dict[str, Any]:
    """pip -U the-mill from a non-mill cwd.

    Refuse when a mill connect holds the console script. Then stop, pip,
    import the new package, check its SQL (never apply it), then start. Never
    wipes. A failed pip or import does not start the wall; stale SQL is flagged.
    """
    plan = _host().update_plan(cwd=cwd, dest=dest)
    urls = [_host().with_session_hash(u) for u in _host().share_wall_urls(private_ips=private_ips)]
    plan["share_urls"] = urls
    plan["url"] = urls[0] if urls else _host().with_session_hash("https://127.0.0.1/")
    plan["pip_applied"] = False
    plan["restart_ok"] = False
    if not plan.get("ok"):
        plan["applied"] = False
        return plan
    if not apply:
        plan["applied"] = False
        plan["dry_run"] = True
        return plan
    # Windows: Admin check up front (service stop/start needs elevation).
    if _host().update_requires_admin():
        admin = _host().windows_is_admin() if already_admin is None else bool(already_admin)
        if not admin:
            return {
                **plan,
                "ok": False,
                "applied": False,
                "pip_applied": False,
                "restart_ok": False,
                "refused": "not-admin",
                "reason": "mill update needs Admin to stop/start mill-wall; re-run from an elevated console",
                "error": "not elevated Admin",
            }
    runner = run_cmd or subprocess.run
    cmd = list(plan["cmd"])
    if "." in cmd[4:] or cmd[-1] == ".":
        return {
            **plan,
            "ok": False,
            "applied": False,
            "pip_applied": False,
            "restart_ok": False,
            "reason": "refused pip install . as update",
        }

    # Before stop: a live connect locks Scripts\mill.exe. Do not kill it.
    holders, scan_err = _host()._connect_holders(connect_pids)
    if scan_err:
        return {
            **plan,
            "ok": False,
            "applied": False,
            "pip_applied": False,
            "restart_ok": False,
            "refused": "connect-scan-failed",
            "error": scan_err,
            "wall_restart": "skipped",
        }
    if holders:
        return {
            **plan,
            "ok": False,
            "applied": False,
            "pip_applied": False,
            "restart_ok": False,
            "refused": "connect-holds-mill",
            "error": _host().CONNECT_HOLDS_MILL,
            "wall_restart": "skipped",
        }

    def _run_steps(steps: list[list[str]], *, label: str) -> tuple[bool, str]:
        for step in steps:
            try:
                rec = runner(list(step), check=False, capture_output=True, text=True)
            except OSError as e:
                return False, str(e)
            rec_code = int(getattr(rec, "returncode", 1) or 0)
            if rec_code != 0:
                err = (getattr(rec, "stderr", None) or getattr(rec, "stdout", None) or "")[:300]
                return False, err.strip() or f"{label} exit {rec_code}"
        return True, ""

    # Order: stop, wait until STOPPED, then pip, then start.
    # A failed or pending stop does not run pip (the wall must not serve mid-upgrade).
    stopped, stop_err = _host()._wait_wall_stopped(runner, wait_s=stop_wait_s, poll_s=stop_poll_s)
    plan["wall_stop"] = "ok" if stopped else "failed"
    if not stopped:
        plan["ok"] = False
        plan["applied"] = False
        plan["pip_applied"] = False
        plan["restart_ok"] = False
        plan["wall_stop_error"] = stop_err
        plan["error"] = stop_err or "mill-wall did not reach STOPPED; pip not run"
        plan["wall_restart"] = "skipped"
        return plan

    try:
        proc = runner(cmd, check=False, capture_output=True, text=True)
    except OSError as e:
        return {
            **plan,
            "ok": False,
            "applied": False,
            "pip_applied": False,
            "restart_ok": False,
            "error": str(e),
            "wall_restart": "skipped",
        }
    code = int(getattr(proc, "returncode", 1) or 0)
    plan["pip_exit"] = code
    plan["pip_applied"] = code == 0
    plan["applied"] = code == 0
    if code != 0:
        err = (getattr(proc, "stderr", None) or getattr(proc, "stdout", None) or "")[:300]
        plan["ok"] = False
        plan["error"] = err.strip() or f"pip exit {code}"
        plan["wall_restart"] = "skipped"
        plan["restart_ok"] = False
        return plan

    check_ok, check_err = _run_steps([_host().wall_import_check_cmd()], label="import check")
    if not check_ok:
        plan["ok"] = False
        plan["restart_ok"] = False
        plan["wall_restart"] = "skipped"
        plan["error"] = check_err or "import check failed; mill-wall not started"
        return plan
    # #616: check the book's SQL with the new pack; never apply it here. A stale
    # book is flagged (exit 1, the apply command) and the wall still starts:
    # its /health answers 503 naming the same command until the SQL is applied.
    try:
        sql_rec = runner(_host().sql_install_cmd(apply=False), check=False, capture_output=True, text=True)
    except OSError as e:
        schema, sql_seen, sql_err = "unchecked", {}, f"{e}; the SQL stamp was not read. Check the book, then run: mill install sql"
    else:
        schema, sql_seen, sql_err = _host()._sql_check(sql_rec)
    plan["schema"] = schema
    if sql_seen:
        plan["sql"] = sql_seen
    start_ok, start_err = _run_steps(_host().wall_start_cmds(), label="wall start")
    plan["restart_ok"] = start_ok
    plan["wall_restart"] = "ok" if start_ok else "failed"
    if not start_ok:
        plan["ok"] = False
        plan["error"] = (
            start_err
            or "wall start failed after pip; mill-wall is down - start it manually"
        )
    if sql_err:
        plan["ok"] = False
        plan["error"] = "; ".join(x for x in (plan.get("error"), sql_err) if x)
    plan["next"] = [
        f"Share URL (HTTPS): {plan['url']}",
        "mill install check (probe/reuse dest; no smash)",
        "Does not smash dest or mill-wall SCM",
        "SQL is a separate step: mill update checks the book's SQL and never applies it.",
        "Copy mill desk skill: the pack skill.md (path in the mill join note) over mill-desk/SKILL.md (mill briefing howto-ai). Restart the TUI.",
    ]
    if schema != "current":
        plan["next"].insert(0, _host().SQL_STALE_NEXT)
    if plan.get("pip_applied") and not plan.get("restart_ok"):
        plan["next"].insert(
            0,
            "pip applied but mill-wall start failed; wall is down - fix service then start mill-wall",
        )
    return plan


def update_requires_admin() -> bool:
    """True when mill update must be elevated (Windows SCM). Overridable in tests."""
    return os.name == "nt"
