"""mill wall-check, score-add, score-tick and wall-src.

Split out of agent_coord/__main__.py with no behavior change.
"""
from __future__ import annotations

import argparse
import json
import os
import sys


_OWNER_DICT: dict | None = globals().get("_OWNER_DICT")


class _OwnerView:
    """Attribute access to one __main__ module namespace dict."""

    __slots__ = ("_ns",)

    def __init__(self, ns: dict) -> None:
        object.__setattr__(self, "_ns", ns)

    def __getattr__(self, name: str):
        try:
            return self._ns[name]
        except KeyError:
            raise AttributeError(name) from None


def _cli():
    """The agent_coord.__main__ module these names belong to, looked up per call.

    Every name that lived at the top of the former agent_coord/__main__.py is
    read through it, so an import or a patch of agent_coord.__main__.<name> is
    seen here exactly as when the code lived in __main__.py. Under
    "python -m agent_coord" the running module is named __main__; it binds its
    own namespace dict when it loads this part.
    """
    ns = _OWNER_DICT
    if ns is None:
        import sys

        mod = sys.modules.get("agent_coord.__main__") or sys.modules["__main__"]
        ns = mod.__dict__
    return _OwnerView(ns)


def run_wall_score(args, p):
    """Run these commands. Returns the exit code, or None when args.cmd is not one of them."""
    if args.cmd == "wall-check":
        from agent_coord.client.offices import cli_office, origin_url, read_alias
        from agent_coord.server.wall_check import wall_check

        base = getattr(args, "base", "") or ""
        office = cli_office()
        if office and not base:
            try:
                host = read_alias(office)
            except ValueError:
                host = ""
            if not host:
                _cli()._print_err(
                    {
                        "ok": False,
                        "error": "wall-check: --office %s has no local alias; pass --base" % office,
                    }
                )
                return 1
            base = origin_url(host)
            if not base:
                _cli()._print_err(
                    {
                        "ok": False,
                        "error": "wall-check: --office %s has no Wall URL; pass --base" % office,
                    }
                )
                return 1
        row, code = wall_check(
            base=base,
            project_filter=getattr(args, "project_filter", None) or "the-mill",
            expect_empty=bool(getattr(args, "expect_empty", False)),
        )
        _cli()._print(row)
        return code
    if args.cmd == "score-add":
        from agent_coord.server.score_tick import score_add

        row = score_add(
            str(args.name or ""),
            target=str(getattr(args, "target", "") or "0"),
            note=str(getattr(args, "note", "") or ""),
        )
        _cli()._print(row)
        return 0 if row.get("ok") else 1
    if args.cmd == "score-tick":
        from agent_coord.config import mill_home
        from agent_coord.server.score_tick import run_loop, tick
        from agent_coord.server.win_score_svc import register_ps1

        if getattr(args, "register", False):
            dest = mill_home()
            dest.mkdir(parents=True, exist_ok=True)
            ps1 = dest / "mill-score-register.ps1"
            ps1.write_text(register_ps1(), encoding="utf-8")
            _cli()._print(
                {
                    "ok": True,
                    "ps1": str(ps1),
                    "svc": "mill-score",
                    "run": "elevated: powershell -File " + str(ps1),
                }
            )
            return 0
        if getattr(args, "loop", False):
            return run_loop(every_s=int(args.every or 900), window_s=int(args.window or 3600))
        _cli()._print(tick(window_s=int(args.window or 3600)))
        return 0
    if args.cmd == "wall-src":
        from pathlib import Path as _P

        from agent_coord.install import mill_wall_src, switch_wall_src

        src = (getattr(args, "src", None) or "").strip()
        if not src:
            _cli()._print({"src": mill_wall_src(), "env": "MILL_WALL_SRC", "git": "MILL_GIT_ROOT"})
            return 0
        row = switch_wall_src(
            src,
            dest=_P(args.dest) if args.dest else None,
            git_root=args.git_root or None,
            apply=bool(args.apply),
        )
        _cli()._print(row)
        return 0 if row.get("ok") else 1
    if args.cmd == "sweep-stale":
        from agent_coord.client.offices import cli_office
        from agent_coord.server.records import connect
        from agent_coord.server.records.stale_sweep import (
            STALE_IDLE_DAYS,
            sweep_stale_claims_and_holds,
            validate_days,
        )

        try:
            days = validate_days(getattr(args, "days", STALE_IDLE_DAYS))
        except ValueError as exc:
            _cli()._print_err({"ok": False, "error": f"sweep-stale: {exc}"})
            return 1
        if cli_office() or str(getattr(args, "office", "") or "").strip():
            _cli()._print_err({
                "ok": False,
                "error": (
                    "sweep-stale: --office is not supported; this command uses the host's local database. "
                    "Run it on the office host without --office, using --dry-run to preview first."
                ),
            })
            return 1
        cn = None
        try:
            cn = connect()
            row = sweep_stale_claims_and_holds(
                cn,
                idle_days=days,
                dry_run=bool(getattr(args, "dry_run", False)),
                actor=str(getattr(args, "actor", "") or ""),
            )
        except Exception as exc:
            detail = str(exc) or type(exc).__name__
            _cli()._print_err({
                "ok": False,
                "error": (
                    f"sweep-stale: use the office host and check its MySQL config.toml ({detail[:100]})"
                ),
            })
            return 1
        finally:
            if cn is not None:
                try:
                    cn.close()
                except Exception:
                    pass
        _cli()._print(row)
        return 0 if row.get("ok") else 1
    if args.cmd == "handoff":
        from pathlib import Path as _P
        from agent_coord.client.handoff import handoff_template, render_handoff, validate_handoff

        check_path = str(getattr(args, "check", "") or "").strip()
        if check_path:
            try:
                raw_text = sys.stdin.read() if check_path == "-" else _P(check_path).read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                detail = (exc.strerror if isinstance(exc, OSError) else None) or str(exc) or type(exc).__name__
                _cli()._print_err({
                    "ok": False,
                    "error": (
                        f"handoff: cannot read handoff ({detail[:60]}); use a UTF-8 file, --check - for stdin, "
                        "or mill handoff --template > handoff.md"
                    ),
                })
                return 1
            errs = validate_handoff(raw_text)
            result: dict = {"ok": not errs, "errors": errs}
            if errs:
                result["error"] = "handoff: " + "; ".join(errs)
                if not raw_text.strip():
                    result["error"] += "; create a draft with mill handoff --template > handoff.md"
            _cli()._print(result)
            return 0 if not errs else 1
        if bool(getattr(args, "template", False)) or (
            not str(getattr(args, "outcome", "") or "").strip()
            and not (getattr(args, "claims", None) or [])
        ):
            print(
                handoff_template(
                    from_role=str(getattr(args, "from_role", "") or "builder"),
                    to_role=str(getattr(args, "to_role", "") or "validator"),
                ),
                end="",
                flush=True,
            )
            return 0
        outcome = str(getattr(args, "outcome", "") or "")
        claims = list(getattr(args, "claims", None) or [])
        body_text = render_handoff(
            outcome=outcome,
            claims=claims,
            constraints=list(getattr(args, "constraints", None) or []),
            rationale=list(getattr(args, "rationale", None) or []),
            next_step=str(getattr(args, "next_step", "") or ""),
            from_role=str(getattr(args, "from_role", "") or ""),
            to_role=str(getattr(args, "to_role", "") or ""),
        )
        errs = validate_handoff(body_text)
        if errs:
            messages = list(errs)
            if not outcome.strip():
                messages = [
                    "missing --outcome TEXT (status + commit/PR pointer)"
                    if e.startswith("missing required 'outcome:'") else e
                    for e in messages
                ]
            if not any(str(c or "").strip() for c in claims):
                messages = [
                    "missing --claim TEXT (claim with file evidence, e.g. file.py:10-20)"
                    if e.startswith("missing required 'claims:'") else e
                    for e in messages
                ]
            _cli()._print_err({
                "ok": False,
                "error": "handoff: " + "; ".join(messages),
                "errors": errs,
            })
            return 1
        print(body_text, end="", flush=True)
        return 0
    return None
