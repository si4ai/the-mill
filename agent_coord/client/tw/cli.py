# -*- coding: utf-8 -*-
"""tw CMD ARGS. End a run by killing the printed pid (taskkill on windows). The desk is the sitting connect, not a flag."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import shutil
import sys

from agent_coord.client.tw.proc import running_runs, run_argv

_HELP = """\
usage: tw CMD ARGS
       tw --card N --pr N CMD ARGS
       tw --card N -- CMD ARGS
       tw --full CMD ARGS
       tw --cap-bytes N CMD ARGS
       tw
       tw --help
       tw -h
       tw --version
       tw -V
       tw --list
       tw -l
       tw --list-json

run CMD while this process shares a parent with a sitting connect.
one stderr line at start is the watch id, this pid, and the log path.
the command output passes through and is copied to the log.
when stdout and stderr together pass 16384 bytes (or MILL_TW_CAP_BYTES), the
caller sees the first 2048 bytes, one marker line with total and omitted
bytes/lines and the log path, and the last 4096 bytes; the log keeps all of it.
--full prints all of it; --cap-bytes N overrides the cap (0 disables).
when the same command failed before on this desk, or printed the same output
over 16384 bytes, one repeat line follows the record.
tw exits with the command exit code.
MILL_TW_TOKENS=N (a count) or MILL_TW_TOKENS_NA=REASON (for example
not_exposed) self-reports this run's tokens; unset means not reported.
with no arguments, print this help.
--list and -l list this desk's running runs.
--list-json prints that list as one JSON object per run.
--card N and --pr N are leading flags. N is a positive integer.
--full and --cap-bytes N are leading flags too (--cap-bytes 0 disables the cap).
-- after them ends tw's flags; everything after it is the command.
a flag is tw's own only when it is the whole command.
"""


def _positive(text: str) -> int | None:
    from agent_coord.client.tw.protocol import bounded_int

    if not text.isdigit():
        return None
    return bounded_int(int(text), positive=True)


def _non_negative(text: str) -> int | None:
    from agent_coord.client.tw.protocol import bounded_int

    if not text.isdigit():
        return None
    return bounded_int(int(text), positive=False)


def _peel_flags(args: list[str]) -> tuple[str, int | None, int | None, list[str], bool, int | None]:
    """Leading --card, --pr, --full, and --cap-bytes. Returns status 'ok', 'bad', or 'bad_cap'."""
    card = None
    pr = None
    cap_bytes = None
    saw_card = False
    saw_pr = False
    saw_cap = False
    full = False
    index = 0
    while index < len(args):
        flag = args[index]
        if flag == "--card" and not saw_card:
            saw_card = True
            if index + 1 >= len(args):
                return "bad", None, None, [], False, None
            card = _positive(args[index + 1])
            if card is None:
                return "bad", None, None, [], False, None
            index += 2
            continue
        if flag == "--pr" and not saw_pr:
            saw_pr = True
            if index + 1 >= len(args):
                return "bad", None, None, [], False, None
            pr = _positive(args[index + 1])
            if pr is None:
                return "bad", None, None, [], False, None
            index += 2
            continue
        if flag == "--full" and not full:
            full = True
            index += 1
            continue
        if flag == "--cap-bytes" and not saw_cap:
            saw_cap = True
            if index + 1 >= len(args):
                return "bad_cap", None, None, [], False, None
            cap_bytes = _non_negative(args[index + 1])
            if cap_bytes is None:
                return "bad_cap", None, None, [], False, None
            index += 2
            continue
        break
    if index < len(args) and args[index] == "--":
        index += 1  # card 1531: one -- ends tw's own flags; what follows is the command
    return "ok", card, pr, args[index:], full, cap_bytes


def _peel_links(args: list[str]) -> tuple[str, int | None, int | None, list[str], bool]:
    """Leading --card, --pr and --full (kept for callers expecting the 5-tuple)."""
    status, card, pr, rest, full, _cap = _peel_flags(args)
    return ("bad" if status != "ok" else "ok"), card, pr, rest, full


def _sitting() -> str:
    """The sitting connect's desk; waits for a connect still starting, as a mill command does."""
    from agent_coord.client.tokens import resolve_desk_owner
    from agent_coord.client.ws import wait_for_sitting_desk

    return (resolve_desk_owner("") or wait_for_sitting_desk() or "").strip()


def _recipe() -> None:
    """Why tw found no connect: the connect's own exit or busy note when it left one, else the recipe."""
    from agent_coord.client.seat.status import look
    from agent_coord.client.session_errors import tw_bridge_hint

    try:
        state = look()
    except (OSError, ValueError):
        state = None
    if state is not None and state.kind in ("dead", "fail", "busy") and state.detail:
        print("tw: runs nothing: %s" % state.detail, file=sys.stderr)
        return
    print(tw_bridge_hint(), file=sys.stderr)


def _print_running(desk: str, *, as_json: bool) -> int:
    rows = running_runs(desk)
    for row in rows:
        if as_json:
            print(json.dumps(row, separators=(",", ":")))
            continue
        print("%s %s %s" % (row["watch_id"], row["tw_pid"], row["start"]))
        print(row["log"])
        print(subprocess.list2cmdline(row["command"]) if os.name == "nt" else shlex.join(row["command"]))
        print()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args == ["--help"] or args == ["-h"]:
        print(_HELP, end="")
        return 0
    if args == ["--version"] or args == ["-V"]:
        from agent_coord.install.packver import package_version

        print(package_version())
        return 0
    if args in (["--list"], ["-l"], ["--list-json"]):
        who = _sitting()
        if not who:
            _recipe()
            return 1
        return _print_running(who, as_json=args == ["--list-json"])
    status, card, pr, command, full, cli_cap = _peel_flags(args)
    if status == "bad":
        print("tw: --card and --pr take a positive integer", file=sys.stderr)
        return 2
    if status == "bad_cap":
        print("tw: --cap-bytes takes a non-negative integer", file=sys.stderr)
        return 2
    from agent_coord.client.tw.cap import resolve_cap_bytes

    cap_bytes, cap_err = resolve_cap_bytes(cli_cap, full=full)
    if cap_err:
        print(cap_err, file=sys.stderr)
        return 2
    if card is None:
        # Card 1607: mill pair --env --card N exports the card for this shell.
        from agent_coord.client.seat.pair import ENV_TW_CARD

        env_card = os.environ.get(ENV_TW_CARD, "").strip()
        if env_card:
            card = _positive(env_card)
            if card is None:
                print("tw: %s must be a positive integer" % ENV_TW_CARD, file=sys.stderr)
                return 2
    if not command:
        print(_HELP, end="")
        return 2
    # Card 1552: a bare card number in front of the command is a misplaced --card.
    if command[0].isdigit() and shutil.which(command[0]) is None:
        print("tw: %s looks like a card number, not a command; use tw --card %s -- %s"
              % (command[0], command[0], " ".join(command[1:]) or "CMD"), file=sys.stderr)
        return 2
    args = command
    from agent_coord.client.tokens import resolve_desk_owner

    who = (resolve_desk_owner("") or "").strip()
    if not who:
        from agent_coord.client.tw.run_ipc import lookup_parent, open_child, relay_call

        parent = lookup_parent()
        if parent:
            try:
                linked, watch_id, desk = open_child(parent, args)
            except OSError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            return run_argv(
                desk,
                args,
                arm_forward=True,
                linked=linked,
                watch_id=watch_id,
                call_fn=relay_call(parent, watch_id),
                card=card,
                pr=pr,
                stdin_stream=sys.stdin.buffer,
                full=full,
                cap_bytes=cap_bytes,
            )
        from agent_coord.client.ws import wait_for_sitting_desk

        who = (wait_for_sitting_desk() or "").strip()
    if not who:
        _recipe()
        return 1
    return run_argv(
        who, args, arm_forward=True, card=card, pr=pr, stdin_stream=sys.stdin.buffer, full=full, cap_bytes=cap_bytes
    )


if __name__ == "__main__":
    raise SystemExit(main())
