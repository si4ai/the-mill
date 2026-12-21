"""Three office installs. Coding agents write configs and enable OS units.

They do not host the book or the wall in a chat.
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


import sys as _sys
from importlib import import_module as _import_module
from importlib.util import module_from_spec as _module_from_spec, spec_from_file_location as _spec_from_file_location
from pathlib import Path as _Path


def _load_part(part: str):
    """Import one module of this package for this host module.

    The package itself imports agent_coord.install.host.<part>. A copy of this
    package loaded under another module name (from __file__) gets its own copy
    of each part, whose names resolve to that copy.
    """
    if __name__ == "agent_coord.install.host":
        return _import_module("agent_coord.install.host." + part)
    name = __name__ + ".__part_" + part
    spec = _spec_from_file_location(name, _Path(__file__).with_name(part + ".py"))
    mod = _module_from_spec(spec)
    _sys.modules[name] = mod
    spec.loader.exec_module(mod)
    mod._OWNER_DICT = globals()
    return mod


_part = _load_part("agent_mode")
mill_agent_mode = _part.mill_agent_mode
consume_mill_agent = _part.consume_mill_agent
del _part

_part = _load_part("office_paths")
mill_ca_crt = _part.mill_ca_crt
office_dir = _part.office_dir
python_exe = _part.python_exe
_repo_cwd = _part._repo_cwd
del _part

_part = _load_part("path_redaction")
slash_compat_path = _part.slash_compat_path
redact_user_paths = _part.redact_user_paths
format_uninstall_lines = _part.format_uninstall_lines
del _part

_part = _load_part("wall_urls")
share_wall_urls = _part.share_wall_urls
with_session_hash = _part.with_session_hash
host_from_wall_url = _part.host_from_wall_url
del _part

_part = _load_part("wall_service_cmds")
wall_stop_cmds = _part.wall_stop_cmds
wall_start_cmds = _part.wall_start_cmds
wall_query_cmds = _part.wall_query_cmds
wall_service_state = _part.wall_service_state
_wait_wall_stopped = _part._wait_wall_stopped
wall_recycle_cmds = _part.wall_recycle_cmds
del _part

_part = _load_part("update")
mill_source_tree = _part.mill_source_tree
update_pip_cmd = _part.update_pip_cmd
CONNECT_HOLDS_MILL = _part.CONNECT_HOLDS_MILL
mill_script_exe = _part.mill_script_exe
cmdline_is_connect = _part.cmdline_is_connect
_image_matches_mill_exe = _part._image_matches_mill_exe
_windows_connect_pids = _part._windows_connect_pids
_posix_connect_pids = _part._posix_connect_pids
default_connect_pids = _part.default_connect_pids
_connect_holders = _part._connect_holders
wall_import_check_cmd = _part.wall_import_check_cmd
sql_install_cmd = _part.sql_install_cmd
SQL_STALE_NEXT = _part.SQL_STALE_NEXT
_sql_check = _part._sql_check
update_plan = _part.update_plan
run_update = _part.run_update
update_requires_admin = _part.update_requires_admin
del _part

_part = _load_part("windows_scm")
launch_hidden_scm_helper = _part.launch_hidden_scm_helper
mill_wall_service_binpath = _part.mill_wall_service_binpath
windows_scm_register_ps1 = _part.windows_scm_register_ps1
write_windows_scm_helper = _part.write_windows_scm_helper
windows_is_admin = _part.windows_is_admin
elevate_windows_scm_helper_argv = _part.elevate_windows_scm_helper_argv
windows_scm_unregister_ps1 = _part.windows_scm_unregister_ps1
write_windows_scm_unhelper = _part.write_windows_scm_unhelper
_scm_needs_admin = _part._scm_needs_admin
_windows_service_state = _part._windows_service_state
_start_windows_service = _part._start_windows_service
del _part

_part = _load_part("uninstall")
winget_uninstall_argv = _part.winget_uninstall_argv
uninstall_plan = _part.uninstall_plan
uninstall = _part.uninstall
uninstall_office = _part.uninstall_office
del _part

_part = _load_part("deps")
packaged_scripts_dir = _part.packaged_scripts_dir
WINGET_SILENT = _part.WINGET_SILENT
WINGET_PYTHON_ID = _part.WINGET_PYTHON_ID
WINGET_MYSQL_ID = _part.WINGET_MYSQL_ID
winget_install_argv = _part.winget_install_argv
apt_install_argv = _part.apt_install_argv
dnf_install_argv = _part.dnf_install_argv
apk_install_argv = _part.apk_install_argv
probe_deps = _part.probe_deps
ensure_deps_plan = _part.ensure_deps_plan
ensure_deps = _part.ensure_deps
python_too_old = _part.python_too_old
MIN_PY = _part.MIN_PY
del _part

_part = _load_part("preflight")
detect_platform = _part.detect_platform
_is_foreign_windows_path = _part._is_foreign_windows_path
_native_which = _part._native_which
detect_httpd_bins = _part.detect_httpd_bins
detect_book_native = _part.detect_book_native
detect_office_dest = _part.detect_office_dest
preflight_server = _part.preflight_server
PREFLIGHT_VERDICTS = _part.PREFLIGHT_VERDICTS
human_install_warn_lines = _part.human_install_warn_lines
print_human_install_warn = _part.print_human_install_warn
print_loud_access_denied = _part.print_loud_access_denied
del _part

_part = _load_part("wall_ui_dirs")
static_dir = _part.static_dir
mill_git_root = _part.mill_git_root
mill_wall_src = _part.mill_wall_src
wall_ui_from_src = _part.wall_ui_from_src
wall_ui_default_dir = _part.wall_ui_default_dir
wall_ui_lib_dir = _part.wall_ui_lib_dir
wall_ui_components_dir = _part.wall_ui_components_dir
deploy_www = _part.deploy_www
switch_wall_src = _part.switch_wall_src
del _part

_part = _load_part("mill_join")
installed_skill_md = _part.installed_skill_md
_join_home = _part._join_home
mill_join = _part.mill_join
del _part

_part = _load_part("role_files")
nginx_server = _part.nginx_server
mill_user_site_pythonpath = _part.mill_user_site_pythonpath
systemd_unit = _part.systemd_unit
wall_cmd = _part.wall_cmd
wall_ps1 = _part.wall_ps1
mysqld_snippet = _part.mysqld_snippet
del _part

_part = _load_part("write_roles")
ROLES = _part.ROLES
HTTP_KINDS = _part.HTTP_KINDS
write_role = _part.write_role
del _part

_part = _load_part("write_book")
_write_book = _part._write_book
del _part

_part = _load_part("write_desk")
_write_desk = _part._write_desk
del _part

_part = _load_part("write_wall")
_write_wall = _part._write_wall
_apply_wall = _part._apply_wall
_apply_mill_wall_service = _part._apply_mill_wall_service
del _part

_part = _load_part("wall_certs")
_lan_sans = _part._lan_sans
_openssl_env = _part._openssl_env
_wall_leaf_issued_by_ca = _part._wall_leaf_issued_by_ca
browser_trust_note = _part.browser_trust_note
_trust_mill_ca_current_user = _part._trust_mill_ca_current_user
_ensure_mill_ca = _part._ensure_mill_ca
_mint_wall_leaf = _part._mint_wall_leaf
_make_wall_cert = _part._make_wall_cert
_firewall_https = _part._firewall_https
del _part

_part = _load_part("book_services")
_httpd_bins = _part._httpd_bins
_book_services = _part._book_services
_posix_book_services = _part._posix_book_services
_book_reachable = _part._book_reachable
del _part

_part = _load_part("cloud")
probe_cloud_local = _part.probe_cloud_local
cloud_notes = _part.cloud_notes
_write_cloud = _part._write_cloud
del _part

_part = _load_part("check_office")
ios_wall_contract = _part.ios_wall_contract
_ios_wall_ok = _part._ios_wall_ok
_check = _part._check
check_office = _part.check_office
_wall_http = _part._wall_http
_wall_task = _part._wall_task
_matrix = _part._matrix
del _part
