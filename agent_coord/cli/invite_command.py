"""mill invite: invite URLs, the welcome desk name, withholding invite
secrets from printed output, install secrets, the invite link file and
_invite_cmd.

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


def _invite_url(path: str) -> str:
    from agent_coord.client.http import mill_url

    base = (mill_url() or "").strip().rstrip("/")
    rel = path or ""
    if base and rel.startswith("/"):
        return base + rel
    return rel


def _welcome_desk_bare(url: str) -> str:
    """Welcome URLs hand the stored desk name."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    from agent_coord.helpers.ident import desk_name

    parts = urlsplit(url)
    if not parts.query or "desk=" not in parts.query:
        return url
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    changed = False
    bare_pairs: list[tuple[str, str]] = []
    for key, val in pairs:
        if key == "desk":
            who = desk_name(val)
            if who != val:
                changed = True
            bare_pairs.append((key, who))
        else:
            bare_pairs.append((key, val))
    if not changed:
        return url
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(bare_pairs), parts.fragment)
    )

_INVITE_SECRET_KEYS = ("token", "seat", "invite_url", "invite_path")
WITHHELD = "<withheld: see link_file>"


def _withhold(obj, secrets):
    """Copy of obj with every minted secret replaced, wherever it sits (#607).

    #359 dropped a fixed list of key names, so join_argv (mill join <welcome
    link>) still printed the seat. Matching the secret value covers any field.
    """
    from urllib.parse import quote

    vals = sorted({str(s) for s in secrets if s and len(str(s)) >= 8}, key=len, reverse=True)
    if not vals:
        return obj
    forms = sorted({f for v in vals for f in (v, quote(v, safe=""))}, key=len, reverse=True)

    def walk(x):
        if isinstance(x, str):
            for f in forms:
                if f in x:
                    x = x.replace(f, _cli().WITHHELD)
            return x
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            return [walk(v) for v in x]
        return x

    return walk(obj)


def _install_secrets(result: dict) -> tuple[list[str], list[str]]:
    """Secrets and links that mill init / mill install server minted (#607)."""
    secrets: list[str] = []
    links: list[str] = []
    inv = result.get("invite") if isinstance(result.get("invite"), dict) else {}
    seat = result.get("seat_welcome") if isinstance(result.get("seat_welcome"), dict) else {}
    if inv.get("token"):
        secrets.append(str(inv["token"]))
        link = str(result.get("invite_link") or inv.get("invite_path") or "")
        if link:
            links.append(link)
    if seat.get("seat"):
        secrets.append(str(seat["seat"]))
        if seat.get("invite_url"):
            links.append(str(seat["invite_url"]))
    return secrets, links


def _print_install(args, result) -> None:
    """Print an init or install result; minted links go to an owner-only file (#607)."""
    if not isinstance(result, dict):
        _cli()._print(result)
        return
    secrets, links = _cli()._install_secrets(result)
    if not secrets:
        _cli()._print(result)
        return
    out = _cli()._withhold(result, secrets)
    try:
        where = _cli()._invite_link_file(args, "install", "\n".join(links))
    except OSError as e:
        _cli()._print(out)
        print(
            f"mill: could not write the link file ({e.strerror or e}); the minted links were not printed. "
            "Rerun mill invite --seat DESK or mill invite --mint for new ones",
            file=_cli().sys.stderr,
            flush=True,
        )
        return
    out["link_file"] = str(where)
    out["link"] = "minted links written to link_file (owner-only); hand them over privately"
    _cli()._print(out)


def _invite_link_file(args, name: str, link: str) -> "Path":
    """Write a welcome or invite link to a file only this user can read (#359).

    Default: <mill home>/invites/<name>-<UTC stamp>.link, the folder 0700 and
    the file 0600 (icacls on Windows), like the seat token. --link-file PATH
    picks the file; an existing file is never overwritten.
    """
    from datetime import datetime, timezone
    from pathlib import Path

    from agent_coord.client.tokens import _restrict_owner_only, mill_home

    chosen = str(getattr(args, "link_file", "") or "").strip()
    if chosen:
        path = Path(chosen).expanduser()
    else:
        folder = mill_home() / "invites"
        folder.mkdir(parents=True, exist_ok=True)
        _restrict_owner_only(folder, is_dir=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in (name or "invite"))[:64]
        path = folder / f"{safe}-{stamp}.link"
    fd = _cli().os.open(str(path), _cli().os.O_WRONLY | _cli().os.O_CREAT | _cli().os.O_EXCL, 0o600)
    with _cli().os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(link + "\n")
    _restrict_owner_only(path)
    return path


def _invite_cmd(args) -> int:
    """POST /mill/v1/invite. The wall opens the book. This machine does not.

    A minted link carries a secret (the seat or the invite key), so it goes to
    a 0600 file and stdout names the file (#359); --print-link prints it.
    """
    from agent_coord.client.outbound import body_from_args
    from agent_coord.client.http import mill_http_call

    try:
        body = body_from_args(args)
        row = mill_http_call(body)
    except _cli().CoordError as e:
        from agent_coord.client.fail_out import emit_failure

        emit_failure(e, args=args)
        return 1
    if not isinstance(row, dict):
        print(_cli().json.dumps(row, default=str), flush=True)
        return 0
    row = dict(row)
    # The wall answers an envelope {ok, result: {...}}; older walls a flat row.
    inner = dict(row["result"]) if isinstance(row.get("result"), dict) else row
    found = {k: inner.pop(k, None) or row.pop(k, None) for k in _cli()._INVITE_SECRET_KEYS}
    if inner is not row:
        row["result"] = inner
    path = str(found["invite_path"] or "")
    token = found["token"]
    seat = found["seat"]
    invite_url = str(found["invite_url"] or "")
    if not path and token:
        path = "/?invite=" + str(token)
    if inner.get("desk"):
        from agent_coord.helpers.ident import desk_name

        inner["desk"] = desk_name(str(inner["desk"]))
    link = ""
    if invite_url:
        link = _cli()._welcome_desk_bare(invite_url)
    elif path:
        link = _cli()._invite_url(path)
    elif seat and inner.get("desk"):
        from urllib.parse import urlencode

        link = _cli()._invite_url("/welcome?" + urlencode({"desk": inner["desk"], "seat": seat}))
    # #607: withhold the secret in any field (join_argv, or one a later wall adds).
    row = _cli()._withhold(row, [token, seat])
    inner = row["result"] if isinstance(row.get("result"), dict) else row
    if link and bool(getattr(args, "print_link", False)):
        _cli()._print(row)
        print(link, flush=True)
    elif link:
        try:
            where = _cli()._invite_link_file(args, str(inner.get("desk") or inner.get("key_id") or "invite"), link)
        except OSError as e:
            _cli()._print(row)
            print(
                f"mill invite: could not write the link file ({e.strerror or e}); "
                "nothing printed. Rerun with --link-file PATH, or --print-link to print it",
                file=_cli().sys.stderr,
                flush=True,
            )
            return 1
        inner["link_file"] = str(where)
        inner["link"] = "written to link_file (owner-only); hand it over privately; the desk saves it and runs mill join --link-file PATH; --print-link prints it instead"
        _cli()._print(row)
    else:
        _cli()._print(row)
    if body.get("mint") or body.get("rotate"):
        print(
            f"mill invite --enable {inner.get('key_id')}  # connect desk={body.get('owner') or ''}",
            flush=True,
        )
    if row.get("ok") is False or row.get("error") or inner.get("ok") is False:
        return 1
    return 0
