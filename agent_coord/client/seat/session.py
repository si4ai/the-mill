# -*- coding: utf-8 -*-
"""Hold a seat for mill connect, or borrow one for a single command."""
from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
from typing import Any, Callable

from agent_coord.helpers.errors import CoordError
from agent_coord.helpers.ident import desk as slug_desk

from agent_coord.client.seat.status import held_message, look, other_holder

_READY_WAIT_S = 20.0
_POLL_S = 0.02
_RUN_STDOUT: int | None = None


def keep_stdout_for_run() -> None:
    """Card 1510: under `mill connect DESK -- CMD`, fd 1 belongs to CMD.

    The connect's own lines (banner, ready, sync, HINT) go to stderr from here on; CMD
    gets a copy of the original stdout, so its output is its own.
    """
    global _RUN_STDOUT
    if _RUN_STDOUT is not None:
        return
    try:
        sys.stdout.flush()
    except (OSError, ValueError):
        pass
    _RUN_STDOUT = os.dup(1)
    os.dup2(2, 1)


class Running:
    """A socket thread this process opened."""

    def __init__(
        self,
        desk: str,
        stop: threading.Event,
        outcome: dict[str, Any],
        thread: threading.Thread,
    ) -> None:
        self.desk = desk
        self.stop = stop
        self.outcome = outcome
        self.thread = thread


def open_session(desk: str, token: str, *, refuse: bool, parent: int) -> Running:
    """Start the socket thread. The bridge appears when the seat is ours."""
    from agent_coord.client.ws import hold_sync_lines, start_ws_thread, write_connect_starting

    from agent_coord.client.seat.sock import forget_env

    forget_env()  # card 1448: this process sits its own seat, not an inherited one
    stop = threading.Event()
    outcome: dict[str, Any] = {}
    write_connect_starting(desk, pid=os.getpid(), parent_pid=parent)
    hold_sync_lines()
    thread = start_ws_thread(desk, token, stop, outcome, refuse=refuse)
    return Running(desk, stop, outcome, thread)


def release(running: Running) -> None:
    """Stop the socket thread and drop the local bridge."""
    from agent_coord.client.ws import clear_connect_starting

    running.stop.set()
    thread = running.thread
    if thread is not None:
        thread.join(timeout=5.0)
    clear_connect_starting(running.desk, pid=os.getpid())
    from agent_coord.client.ws import drop_sync_lines

    drop_sync_lines()


def wait_ready(running: Running, timeout_s: float = _READY_WAIT_S) -> None:
    """Block until this process can see its own bridge, or the open failed."""
    from agent_coord.client.ws import bridge_for_parent, busy_for_parent

    who = slug_desk(running.desk)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if _closed(running):
            raise CoordError(running.outcome.get("error") or busy_for_parent() or held_message())
        ep = bridge_for_parent()
        if ep and slug_desk(str(ep.get("desk") or "")) == who:
            return
        if running.thread is None or not running.thread.is_alive():
            break
        running.stop.wait(_POLL_S)
    if _closed(running):
        from agent_coord.client.ws import busy_for_parent

        raise CoordError(running.outcome.get("error") or busy_for_parent() or held_message())
    raise CoordError("socket did not come up")


def hold(
    desk: str,
    token: str,
    *,
    parent: int,
    refuse: bool,
    parent_gone: Callable[[int], bool],
    project: str = "",
    run: list[str] | None = None,
) -> int:
    """mill connect: open the socket and block until the sit ends.

    run (card 1448): `mill connect DESK -- CMD ARGS` starts CMD once the bridge is
    up, with MILL_SOCK and MILL_SESSION in its environment, so CMD and everything
    it starts use this session with no flag. The connect exits with CMD's exit code
    when CMD ends. The bearer stays in this process.
    """
    if run:
        from agent_coord.server import hint_buf

        hint_buf.KEEP_SIT_FOR_RUN = True
        if refuse:
            # Card 1519: a second `mill connect DESK -- CMD` on this box shares the sitting
            # connect of the same OS user as a paired session instead of being refused busy.
            shared = _run_on_local_holder(desk, run)
            if shared is not None:
                return shared
    running = open_session(desk, token, refuse=refuse, parent=parent)
    threading.Thread(
        target=_focus,
        args=(desk, project, running.stop, running.outcome),
        name="mill-connect-project-%s" % slug_desk(desk),
        daemon=True,
    ).start()

    def _on_term(_signum: int, _frame: Any) -> None:
        # A shell trap kills this process with SIGTERM. Close the socket first.
        running.stop.set()

    previous = None
    try:
        previous = signal.signal(signal.SIGTERM, _on_term)
    except (ValueError, OSError):
        previous = None
    child = None
    try:
        if run:
            child = _start_run(running, run)
            if child is None:
                return int(running.outcome.get("exit") or 1)
        try:
            while not running.stop.is_set():
                if child is not None and child.poll() is not None:
                    running.stop.set()
                    return int(child.returncode)
                if child is None and parent_gone(parent):
                    running.stop.set()
                    from agent_coord.client.session_errors import parent_exited_notice

                    print(
                        json.dumps(parent_exited_notice(desk), default=str),
                        flush=True,
                    )
                    return 0
                running.stop.wait(1.0)
        except KeyboardInterrupt:
            running.stop.set()
            return 0
        if child is not None:
            # The sit ended first: every session it shared is over. CMD keeps its own life.
            code = int(running.outcome.get("exit") or 0)
            child.wait()
            return code
        return int(running.outcome.get("exit") or 0)
    finally:
        if previous is not None:
            try:
                signal.signal(signal.SIGTERM, previous)
            except (ValueError, OSError):
                pass
        release(running)


def _start_run(running: Running, run: list[str]) -> Any:
    """Start CMD with this sit's session in its environment once the bridge is up."""
    import subprocess

    from agent_coord.client.seat.sock import ENV_SESSION, ENV_SOCK
    from agent_coord.client.ws import read_rpc_bridge

    deadline = time.monotonic() + _READY_WAIT_S
    ep = None
    while time.monotonic() < deadline and not running.stop.is_set():
        ep = read_rpc_bridge(running.desk)
        # Windows serves the bridge on 127.0.0.1 TCP and records no sock path (card 1636).
        if ep and int(ep.get("pid") or 0) == os.getpid() and (ep.get("sock") or int(ep.get("port") or 0) > 0):
            break
        ep = None
        running.stop.wait(_POLL_S)
    if ep is None:
        print(json.dumps({"ok": False, "error": "mill: connect: the session did not come up; CMD not started"}), flush=True)
        return None
    # Card 1515: the seat can be ours while the leaving connect's tw link still holds the
    # desk; CMD starts once this connect's own link serves, so a tw in CMD never finds a gap.
    from agent_coord.client.tw.link import wait_open

    if not wait_open(running.desk, max(0.0, deadline - time.monotonic())):
        print("connect: the tw link is not serving yet; tw in CMD may refuse", file=sys.stderr, flush=True)
    env = os.environ.copy()
    from agent_coord.client.seat.sock import tcp_env_value

    env[ENV_SOCK] = str(ep["sock"]) if ep.get("sock") else tcp_env_value(ep)
    env[ENV_SESSION] = str(ep["secret"])
    try:
        out = {} if _RUN_STDOUT is None else {"stdout": _RUN_STDOUT}
        return subprocess.Popen(list(run), env=env, **out)
    except OSError as e:
        print(json.dumps({"ok": False, "error": "connect: CMD did not start: %s" % e}), flush=True)
        return None


def command(body: dict[str, Any]) -> Any:
    """one desk command.

    a sit this process can see carries the call. --desk on that sit is refused.
    with no sit, --desk names the desk whose seat is borrowed for this call.
    """
    from agent_coord.client.session_errors import (
        desk_flag_required,
        desk_flag_unnecessary,
    )
    from agent_coord.client.ws import mill_ws_call, wait_for_sitting_desk
    from agent_coord.helpers.ident import desk as slug_desk

    asked = slug_desk(str(body.pop("sender_desk", "") or ""))
    verb = str(body.get("verb") or body.get("cmd") or "COMMAND")
    state = look()
    if state.kind == "sitting":
        if asked:
            raise CoordError(desk_flag_unnecessary(state.desk))
        return mill_ws_call(body)
    if state.kind == "starting":
        if wait_for_sitting_desk():
            if asked:
                from agent_coord.client.tokens import resolve_desk_owner

                raise CoordError(desk_flag_unnecessary(resolve_desk_owner("") or state.desk))
            return mill_ws_call(body)
        state = look()
    if state.kind == "busy":
        raise CoordError(state.detail or held_message())
    if state.kind == "fail":
        raise CoordError(state.detail or "connect failed")
    if not asked:
        if state.kind == "dead":
            raise CoordError(state.detail)
        raise CoordError(desk_flag_required(verb))
    from agent_coord.client.offices import aliases_with_desk, cli_office

    if not cli_office():
        offices = aliases_with_desk(asked)
        if len(offices) > 1:
            from agent_coord.client.session_errors import desk_office_ambiguous

            raise CoordError(desk_office_ambiguous(asked, offices))
    holder = other_holder(asked)
    if holder:
        raise CoordError(held_message(holder))
    desk, token = _bearer_for(asked)
    if not desk or not token:
        if state.kind == "dead":
            raise CoordError(state.detail)
        raise CoordError(f"mill {verb} --desk {asked}: no seat for {asked} on this machine")
    return borrow(desk, token, body)


def borrow(desk: str, token: str, body: dict[str, Any]) -> Any:
    """Open, one RPC, release. The office sees the same verb and args."""
    from agent_coord.client.ws import _shell_ppid, mill_ws_call

    running = open_session(desk, token, refuse=True, parent=_shell_ppid())
    try:
        wait_ready(running)
        # card 1242: the office hints a webhook desk that a borrow is not presence.
        return mill_ws_call(body, borrow=True)
    finally:
        release(running)


def _focus(desk: str, project: str, stop: threading.Event, outcome: dict[str, Any]) -> None:
    from agent_coord.client.http import seat_then_focus

    seat_then_focus(desk, project, stop, outcome)


def _bearer_for(desk: str) -> tuple[str, str]:
    """stored seat for an explicit desk. never the active-desk file."""
    from agent_coord.client.tokens import read_session_token
    from agent_coord.helpers.ident import desk as slug_desk

    who = slug_desk(desk)
    if not who:
        return "", ""
    try:
        token = (read_session_token(who) or "").strip()
    except ValueError:
        return "", ""
    if not token:
        return "", ""
    return who, token


def _closed(running: Running) -> bool:
    thread = running.thread
    dead = thread is None or not thread.is_alive()
    return "exit" in running.outcome and dead


def _run_on_local_holder(desk: str, run: list[str]) -> int | None:
    """Card 1519: run CMD on the local connect that holds this desk's seat, as a paired session.

    The holder's bridge file is owner-only (0600), so only the same OS user on this box can
    read its session secret and ask it for a paired session, the way `mill pair` does. The
    paired session ends when CMD ends. None when no live local holder has a Unix socket;
    the caller then sits (or is refused busy) as before.
    """
    import subprocess

    from agent_coord.client.seat import sock
    from agent_coord.client.ws import read_rpc_bridge

    who = slug_desk(desk)
    ep = read_rpc_bridge(who)
    if not ep or not ep.get("sock"):
        return None
    root = {"sock": str(ep["sock"])}
    name = ""
    try:
        issued = sock.call(root, {"op": "pair", "secret": ep["secret"], "label": "mill connect -- CMD"})
        if not issued.get("ok"):
            return None
        got = sock.call(root, {"op": "pair_redeem", "code": issued["code"]})
    except (OSError, ValueError, KeyError):
        return None
    if not got.get("ok") or not got.get("secret"):
        return None
    name = str(got.get("name") or "")
    env = os.environ.copy()
    env[sock.ENV_SOCK] = str(ep["sock"])
    env[sock.ENV_SESSION] = str(got["secret"])
    print(
        json.dumps({"paired": True, "desk": who, "session": name,
                    "note": "the seat is held by a connect of this user on this box; CMD runs on it as a paired session"}),
        file=sys.stderr,
        flush=True,
    )
    try:
        out = {} if _RUN_STDOUT is None else {"stdout": _RUN_STDOUT}
        child = subprocess.Popen(list(run), env=env, **out)
    except OSError as e:
        print(json.dumps({"ok": False, "error": "connect: CMD did not start: %s" % e}), flush=True)
        _end_paired(root, ep["secret"], name)
        return 1
    try:
        code = child.wait()
    except KeyboardInterrupt:
        child.wait()
        code = 130
    _end_paired(root, ep["secret"], name)
    return int(code)


def _end_paired(root: dict[str, Any], secret: str, name: str) -> None:
    """Card 1519: end the paired session this connect opened once its CMD is over. Best effort."""
    from agent_coord.client.seat import sock

    if not name:
        return
    try:
        sock.call(root, {"op": "pair_end", "secret": secret, "name": name}, timeout=10.0)
    except (OSError, ValueError):
        pass
