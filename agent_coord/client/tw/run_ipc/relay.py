"""Child relay session helpers for nested tw runs."""

from __future__ import annotations

from typing import Any, Callable

import agent_coord.client.tw.run_ipc as _run_ipc


class RelaySession:
    """Nested tw session. Events and calls go to the parent run, not the desk pipe."""

    relay = True

    def __init__(self, pointer: dict[str, Any], watch_id: str) -> None:
        self.pointer = pointer
        self.watch_id = str(watch_id)

    def request(self, frame: dict[str, Any]) -> dict[str, Any]:
        from agent_coord.helpers.errors import CoordError

        try:
            reply = _run_ipc.call_parent(
                self.pointer,
                {"type": "relay", "watch_id": self.watch_id, "frame": frame},
            )
        except CoordError as exc:
            raise OSError(str(exc)) from exc
        if not isinstance(reply, dict):
            raise OSError("closed")
        return reply

    def close(self) -> None:
        return None

def relay_call(
    pointer: dict[str, Any], own_watch_id: str
) -> Callable[[str, dict[str, Any], str], Any]:
    """call_fn for a nested run.

    The envelope names this run's own watch id, the one the parent issued and
    can check. The frame names the run the call came from (this run or one
    below it); the parent accepts it only for a run it saw start under this one.
    """

    def call(verb: str, args: dict[str, Any], watch_id: str) -> Any:
        from agent_coord.helpers.errors import CoordError

        reply = _run_ipc.call_parent(
            pointer,
            {
                "type": "relay",
                "watch_id": str(own_watch_id),
                "frame": {"type": "call", "verb": verb, "args": args, "watch_id": watch_id},
            },
        )
        if not isinstance(reply, dict) or reply.get("ok") is not True:
            raise CoordError(str((reply or {}).get("error") or _run_ipc.ERR_REFUSED))
        return reply.get("result")

    return call

def open_child(pointer: dict[str, Any], argv: list[str]) -> tuple[RelaySession, str, str]:
    """Ask the parent run for a child watch id. The parent refuses once it is exiting."""
    from agent_coord.client.tw.protocol import fit_argv
    from agent_coord.helpers.errors import CoordError

    try:
        reply = _run_ipc.call_parent(pointer, {"type": "child", "argv": fit_argv(list(argv), _run_ipc.LINE_MAX)})
    except CoordError as exc:
        raise OSError(str(exc)) from exc
    if not isinstance(reply, dict) or reply.get("ok") is not True:
        raise OSError(str((reply or {}).get("error") or _run_ipc.ERR_ENDED))
    watch_id = str(reply.get("watch_id") or "")
    desk = str(reply.get("desk") or "")
    if not watch_id or not desk:
        raise OSError(_run_ipc.ERR_ENDED)
    return _run_ipc.RelaySession(pointer, watch_id), watch_id, desk
