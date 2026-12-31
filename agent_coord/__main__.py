from __future__ import annotations

import argparse
import json
import os
import sys

from agent_coord.lib.py_gate import exit_if_too_old

exit_if_too_old()  # belt: __init__ already gated; keep console-script entry safe

from agent_coord.helpers.errors import CoordError
from agent_coord.install import consume_mill_agent

from agent_coord.install.packver import package_version

# The command line lives in agent_coord/cli/. This module stays the entry
# point (mill, agent-coord, python -m agent_coord) and re-exports every name.
import sys as _sys
from importlib import import_module as _import_module
from importlib.util import (
    module_from_spec as _module_from_spec,
    spec_from_file_location as _spec_from_file_location,
)
from pathlib import Path as _Path


def _load_part(part: str):
    """Import one module of agent_coord/cli/ for this __main__ module.

    Imported as agent_coord.__main__, the part is agent_coord.cli.<part>.
    Run as python -m agent_coord (this module named __main__), or loaded
    under another name, the part is loaded from its file and bound to this
    module's namespace.
    """
    if __name__ == "agent_coord.__main__":
        mod = _import_module("agent_coord.cli." + part)
    else:
        name = __name__ + ".__cli_" + part
        spec = _spec_from_file_location(name, _Path(__file__).parent / "cli" / (part + ".py"))
        mod = _module_from_spec(spec)
        _sys.modules[name] = mod
        # Bind before exec: a part may read owner names at import (class bases).
        mod._OWNER_DICT = globals()
        spec.loader.exec_module(mod)
    mod._OWNER_DICT = globals()
    return mod

_part = _load_part('print_json')
_format_error = _part._format_error
_print = _part._print
_print_err = _part._print_err
_connect_json_error = _part._connect_json_error
del _part

_part = _load_part('parser_errors')
normalize_seat_argv = _part.normalize_seat_argv
BODY_FILE_FIX = _part.BODY_FILE_FIX
_BODY_COMMANDS = _part._BODY_COMMANDS
MillArgumentParser = _part.MillArgumentParser
_see_help = _part._see_help
_unknown_command_line = _part._unknown_command_line
_leaf_parser = _part._leaf_parser
_attach_office_help = _part._attach_office_help
_GenerateCount = _part._GenerateCount
del _part

_part = _load_part('invite_command')
_invite_url = _part._invite_url
_welcome_desk_bare = _part._welcome_desk_bare
_INVITE_SECRET_KEYS = _part._INVITE_SECRET_KEYS
WITHHELD = _part.WITHHELD
_withhold = _part._withhold
_install_secrets = _part._install_secrets
_print_install = _part._print_install
_invite_link_file = _part._invite_link_file
_invite_cmd = _part._invite_cmd
del _part

_part = _load_part('flag_types')
_resolve_send_body = _part._resolve_send_body
_label_ord_arg = _part._label_ord_arg
seatless_connect_line = _part.seatless_connect_line
_note_connect_exit = _part._note_connect_exit
_ThreadFull = _part._ThreadFull
_page_number = _part._page_number
_label_flags = _part._label_flags
_link_flags = _part._link_flags
del _part

_part = _load_part('entry')
main = _part.main
del _part

_part = _load_part('parser_build')
_build_parser = _part._build_parser
del _part

_part = _load_part('parser_help_init')
add_help_init_parsers = _part.add_help_init_parsers
del _part

_part = _load_part('parser_hold_mail')
add_hold_mail_parsers = _part.add_hold_mail_parsers
del _part

_part = _load_part('parser_inbox_score')
add_inbox_score_parsers = _part.add_inbox_score_parsers
del _part

_part = _load_part('parser_install_connect')
add_install_connect_parsers = _part.add_install_connect_parsers
del _part

_part = _load_part('parser_names_members')
add_names_members_parsers = _part.add_names_members_parsers
del _part

_part = _load_part('parser_todo')
add_todo_parsers = _part.add_todo_parsers
_todo_create_args = _part._todo_create_args
del _part

_part = _load_part('parser_invite_join')
add_invite_join_parsers = _part.add_invite_join_parsers
del _part

_part = _load_part('parser_shared_flags')
_NO_SENDER_DESK = _part._NO_SENDER_DESK
_sender_desk_everywhere = _part._sender_desk_everywhere
_yes_everywhere = _part._yes_everywhere
_format_everywhere = _part._format_everywhere
_no_abbrev = _part._no_abbrev
_subparser = _part._subparser
del _part

_part = _load_part('run_parsed')
_run_parsed = _part._run_parsed
del _part

_part = _load_part('dispatch_setup')
run_setup_commands = _part.run_setup_commands
del _part

_part = _load_part('dispatch_pair_route')
run_pair_route = _part.run_pair_route
del _part

_part = _load_part('dispatch_connect')
run_connect = _part.run_connect
del _part

_part = _load_part('dispatch_wall_score')
run_wall_score = _part.run_wall_score
del _part

_part = _load_part('dispatch_desk_join')
run_desk_commands = _part.run_desk_commands
del _part


if __name__ == "__main__":
    raise SystemExit(main())
