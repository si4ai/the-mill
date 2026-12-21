"""Install roles and write_role, which dispatches to the role writers.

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


ROLES = ("book", "records", "wall", "desk", "check", "cloud", "server", "client")


HTTP_KINDS = ("service", "nginx", "caddy", "iis", "litespeed")


def write_role(
    role: str,
    *,
    dest: Path | None = None,
    http: str = "service",
    apply: bool = False,
    dry_run: bool = False,
    agent: bool = False,
    bind: str | None = None,
    port: int | None = None,
    book: str = "mysql",
    provider: str = "self",
    lan_only: bool | None = None,
    public: bool = False,
    py_version: tuple[int, ...] | None = None,
) -> dict[str, Any]:
    from agent_coord.install.catalog import HTTPDS, normalize_book, normalize_cloud, normalize_httpd
    from agent_coord.server.admin.door import mode as door_mode

    name = (role or "").strip().lower()
    if _host().mill_agent_mode(agent):
        os.environ["MILL_AGENT"] = "1"
    if name not in _host().ROLES:
        raise ValueError(f"install role must be one of {', '.join(_host().ROLES)}")
    kind = normalize_httpd(http or "service")
    if (http or "service").strip().lower() == "service":
        kind = "service"
    engine = normalize_book(book)
    cloud = normalize_cloud(provider)
    s = settings()
    public_bind = bind or s["dashboard_bind"] or DEFAULTS["dashboard_bind"]
    public_port = int(port if port is not None else s["dashboard_port"])
    dest = dest or _host().office_dir()

    # --dry-run and --apply are mutually exclusive for every role.
    if dry_run and apply:
        return {
            "ok": False,
            "role": name,
            "dry_run": True,
            "mutated": False,
            "warnings": ["--dry-run and --apply are mutually exclusive"],
            "next": ["Use --dry-run alone to print the plan with no writes."],
        }

        # --public and --lan-only are mutually exclusive (also enforced in CLI).
    if public and lan_only is True:
        return {
            "ok": False,
            "role": name,
            "dry_run": bool(dry_run),
            "mutated": False,
            "warnings": ["--public and --lan-only are mutually exclusive"],
            "next": ["Pass only one of --public or --lan-only."],
        }
    if public:
        lan_only = False
    elif lan_only is True:
        lan_only = True

    # --public: door must be invite (set on --apply, or refuse if set_door fails).
    door_plan: dict[str, Any] | None = None
    if public and name in ("server", "wall"):
        current_door = str(door_mode() or "path")
        if current_door != "invite":
            if dry_run:
                door_plan = {
                    "action": "set-door-invite",
                    "current": current_door,
                    "note": "--public dry-run: would set door=invite before apply (or refuse if door cannot be set)",
                }
            elif apply:
                try:
                    from agent_coord.server.admin.door import set_door

                    door_plan = set_door("invite")
                except Exception as exc:
                    return {
                        "ok": False,
                        "role": name,
                        "mutated": False,
                        "error": f"--public requires door=invite; set_door failed: {exc}",
                        "door": current_door,
                        "next": ["mill invite --door invite", "mill install server --apply --public"],
                    }
                if str(door_mode() or "") != "invite":
                    return {
                        "ok": False,
                        "role": name,
                        "mutated": False,
                        "error": "--public requires door=invite; door is still not invite after set_door",
                        "door": door_mode(),
                        "door_plan": door_plan,
                        "next": ["mill invite --door invite", "mill install server --apply --public"],
                    }
            else:
                # Neither dry-run nor apply: still report the requirement.
                door_plan = {
                    "action": "require-door-invite",
                    "current": current_door,
                    "note": "--public without --apply: door stays; --apply will set door=invite",
                }
        else:
            door_plan = {"action": "door-already-invite", "current": "invite"}

# Global early Python gate (before mkdir / role writers). Injectable for tests.
    gate = _host().python_too_old(py_version=py_version)
    if gate is not None:
        return {
            "ok": False,
            "role": name,
            "dry_run": bool(dry_run),
            "mutated": False,
            "verdict": gate["verdict"],
            "warnings": list(gate["hints"]),
            "next": list(gate["hints"]),
            "python": gate.get("python"),
            "plan": {"dest": str(dest), "would_write": [], "apply_targets": "none (python too old)"},
        }

    pf: dict[str, Any] | None = None
    human_warn: list[str] = []
    if name == "server":
        human_warn = _host().print_human_install_warn()
        host_win = bool(getattr(_host().write_role, "_host_windows_office", False))
        env_hatch = (os.environ.get("AGENT_COORD_HOST_WINDOWS_OFFICE") or "").strip().lower()
        if env_hatch in ("1", "true", "yes", "on"):
            host_win = True
        pf = _host().preflight_server(dest=dest, host_windows_office=host_win, py_version=py_version)
        ed_plan = _host().ensure_deps_plan(nt=bool((pf.get("platform") or {}).get("nt")), wsl=bool((pf.get("platform") or {}).get("wsl")))
        if isinstance(pf.get("plan"), dict):
            pf = dict(pf)
            plan_out = dict(pf.get("plan") or {})
            plan_out["ensure_deps"] = ed_plan
            pf["plan"] = plan_out
        if dry_run:
            refuse = ("foreign-only", "python-too-old", "already-configured")
            # missing-deps dry-run is still ok for plan printing (ensure-deps cmds shown)
            ok_dry = pf.get("verdict") not in refuse
            if pf.get("verdict") == "missing-deps":
                ok_dry = True  # plan includes silent ensure-deps cmds
            dry_out = {
                "ok": ok_dry,
                "role": "server",
                "dry_run": True,
                "preflight": pf,
                "verdict": pf.get("verdict"),
                "ensure_deps": ed_plan,
                "human_warn": list(human_warn),
                "warnings": list(human_warn) + list(pf.get("hints") or []),
                "next": list(pf.get("hints") or [])
                + [
                    "Dry-run only: no files written, no services changed.",
                    "Ensure-deps plan printed (silent CLI; reuse healthy; install missing only).",
                    "Apply this-OS only when verdict allows: mill install server --apply",
                    "Client join: mill install client",
                ],
                "plan": pf.get("plan"),
                "mutated": False,
                "lan_only": lan_only,
                "public": bool(public),
                "door": door_mode(),
            }
            if door_plan is not None:
                dry_out["door_plan"] = door_plan
                note = (door_plan.get("note") or "")
                if note:
                    dry_out["next"] = [note] + list(dry_out["next"])
            return dry_out
        if apply and pf.get("verdict") == "missing-deps":
            ed = _host().ensure_deps(apply=True, nt=bool((pf.get("platform") or {}).get("nt")), wsl=bool((pf.get("platform") or {}).get("wsl")))
            if not ed.get("ok"):
                return {
                    "ok": False,
                    "role": "server",
                    "preflight": pf,
                    "verdict": "missing-deps",
                    "ensure_deps": ed,
                    "mutated": bool(ed.get("mutated")),
                    "human_warn": list(human_warn),
                    "warnings": list(human_warn) + list(ed.get("failed") or []) + list(pf.get("hints") or []),
                    "next": list(ed.get("failed") or [])
                    + [
                        "Ensure-deps failed (fail-closed). Fix Access Denied / missing package, then re-run --apply.",
                        "Do not use mysqld --console as Pass.",
                    ],
                    "plan": pf.get("plan"),
                }
            # re-probe after silent ensure
            pf = _host().preflight_server(dest=dest, host_windows_office=host_win, py_version=py_version)
            if isinstance(pf.get("plan"), dict):
                pf = dict(pf)
                plan_out = dict(pf.get("plan") or {})
                plan_out["ensure_deps"] = ed
                pf["plan"] = plan_out
        if apply and not pf.get("ok_apply"):
            return {
                "ok": False,
                "role": "server",
                "preflight": pf,
                "verdict": pf.get("verdict"),
                "ensure_deps": ed_plan,
                "mutated": False,
                "human_warn": list(human_warn),
                "warnings": list(human_warn) + list(pf.get("hints") or []),
                "next": list(pf.get("hints") or [])
                + [
                    "Preflight refused --apply (no partial writes).",
                    "Dry-run: mill install server   # prints plan",
                    "Client join: mill install client",
                ],
                "plan": pf.get("plan"),
            }
        if not apply and pf.get("verdict") in ("missing-deps", "foreign-only", "python-too-old"):
            return {
                "ok": False,
                "role": "server",
                "preflight": pf,
                "verdict": pf.get("verdict"),
                "dry_run": True,
                "mutated": False,
                "human_warn": list(human_warn),
                "warnings": list(human_warn) + list(pf.get("hints") or []),
                "next": list(pf.get("hints") or []),
                "plan": pf.get("plan"),
            }
        # fall through to mkdir + write after preflight pass (server-ready only)

    # Global dry-run: never mkdir / never call role writers (client/desk/book/wall/cloud/check).
    if dry_run:
        would = {
            "client": ["desk.txt"],
            "desk": ["desk.txt"],
            "book": ["mysqld-office.cnf"],
            "records": ["mysqld-office.cnf"],
            "wall": ["wall configs / www"],
            "cloud": ["cloud notes"],
            "check": [],
            "server": ["mysqld-office.cnf", "wall configs / www"],
        }.get(name, [])
        return {
            "ok": True,
            "role": name,
            "dry_run": True,
            "mutated": False,
            "warnings": [],
            "next": ["Dry-run only: no files written, no services changed."],
            "plan": {"dest": str(dest), "would_write": would},
        }

    dest.mkdir(parents=True, exist_ok=True)
    if name == "client" or name == "desk":
        return _host()._write_desk(dest, apply=apply)
    if name in ("book", "records"):
        row = _host()._write_book(dest, apply=apply, bind=str(s["host"]), engine=engine)
        if name == "records":
            row = dict(row)
            row["role"] = "records"
        return row
    if name == "cloud":
        return _host()._write_cloud(dest, provider=cloud)
    if name == "check":
        return _host().check_office(dest=dest, live=True)
    if name == "server":
        # pf computed above (before mkdir) for no-partial-writes
        if not (kind or "").strip():
            kind = "service" if os.name == "nt" else "nginx"
        wall_http = kind if HTTPDS.get(kind, {}).get("wired") else "nginx"
        bins_now = _host()._httpd_bins()
        if wall_http == "service" and apply and "nginx" in bins_now and os.name != "nt":
            wall_http = "nginx"
        if os.name != "nt" and wall_http == "nginx" and "nginx" not in bins_now:
            wall_http = "service"
        book_row = _host()._write_book(dest, apply=apply, bind=str(s["host"]), engine=engine)
        wall_row = _host()._write_wall(
            dest,
            http=wall_http,
            apply=apply,
            public_bind=str(public_bind),
            public_port=public_port,
            door=door_mode(),
            lan_only=lan_only,
            agent=_host().mill_agent_mode(agent),
        )
        invite_info = {}
        try:
            from agent_coord.server.admin.door import ensure_ootb_invite

            invite_info = ensure_ootb_invite(created_by="installer")
        except Exception:
            invite_info = {}
        wall_url = (wall_row.get("url") or "https://127.0.0.1/").rstrip("/")
        invite_link = None
        if invite_info.get("token") and invite_info.get("invite_path"):
            invite_link = wall_url + invite_info["invite_path"]
        next_steps = [
            "Out of the box: install server --apply, then init --yes, then presence.",
            "Other agents: pip install the-mill (client CLI, least tokens).",
            "Humans: door URL. Useful work is SESSION / FLOOR / JOBS / ADMIN, not this installer.",
        ]
        if invite_link:
            next_steps.insert(0, f"OOTB invite link (admin=installer): {invite_link}")
            next_steps.insert(1, "Enable door gate: mill invite --door invite (keys already minted).")
        out = {
            "ok": bool(book_row.get("ok") and wall_row.get("ok")),
            "role": "server",
            "book": book_row,
            "wall": wall_row,
            "engine": engine,
            "http": wall_http,
            "door": door_mode(),
            "invite": invite_info,
            "invite_link": invite_link,
            "lan_only": lan_only,
            "public": bool(public),
            "admin": "installer",
            "preflight": pf,
            "verdict": pf.get("verdict"),
            "plan": pf.get("plan"),
            "dry_run": not apply,
            "human_warn": list(human_warn),
            "warnings": list(human_warn)
            + list(book_row.get("warnings") or [])
            + list(wall_row.get("warnings") or []),
            "next": next_steps,
        }
        if door_plan is not None:
            out["door_plan"] = door_plan
        return out
    if name == "wall" and kind == "service" and apply:
        if "nginx" in _host()._httpd_bins():
            kind = "nginx"
    if kind not in ("service", "nginx"):
        leftover = dest / f"httpd-{kind}.txt"
        leftover.write_text(
            f"{kind} is allowed but not wired. OOTB wall is nginx + FastAPI mill-wall. "
            "Same mill API behind it. Re-run install wall --http nginx.\n",
            encoding="utf-8",
        )
        kind = "nginx"
    wall_out = dict(
        _host()._write_wall(
            dest,
            http=kind,
            apply=apply,
            public_bind=str(public_bind),
            public_port=public_port,
            door=door_mode(),
            lan_only=lan_only,
            agent=_host().mill_agent_mode(agent),
        )
    )
    wall_out["door"] = door_mode()
    wall_out["lan_only"] = lan_only
    wall_out["public"] = bool(public)
    if door_plan is not None:
        wall_out["door_plan"] = door_plan
    return wall_out
