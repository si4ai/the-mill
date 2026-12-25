"""Board door status packet and mode switching."""

from __future__ import annotations

from typing import Any

import agent_coord.server.admin.door as _door


def board_packet() -> dict[str, Any]:

    """Wall Admin / CLI status: keys + security ladder + OIDC stub + network."""

    from agent_coord.server.netbind import network_packet

    from agent_coord.server import transition_admin as tr_admin



    m = _door.mode()

    keys = _door.list_keys()

    active_n = sum(1 for k in keys if k.get("status") == "active")

    if m == "path" and active_n <= 1:

        ladder = "solo"

    elif m in ("directory", "iam"):

        ladder = "company"

    else:

        ladder = "office"

    issuer = (_door._setting("directory_issuer") or "").strip()

    return {

        "door": m,

        "ladder": ladder,

        "keys": keys,

        "active_keys": active_n,

        "oidc": {

            "stub": True,

            "enabled": False,

            "provider": _door.provider(),

            "protocol": _door.protocol(),

            "issuer": issuer,

            "client_id": (_door._setting("directory_client_id") or "").strip(),

            "connect": "disabled",

            "note": "Company directory - coming later; use invite keys today",

            "providers": ["okta", "entra", "google"],

        },

        "notes": {

            "ttl": "Mint defaults to 24h when unset. Expired keys fail door check. Set/extend via invite --ttl KEY 7d (0/never = Admin escape).",

            "revoke": "invite --revoke KEY revokes the key and humans who joined via it.",

            "cli": (

                "invite [--door path|invite] [--rotate] [--mint [--ttl 7d] [--label X]] "

                "[--list] [--revoke KEY] [--ttl KEY DURATION] [--join KEY --party human|agent PARTY] "

                "[--lan-only on|off]"

            ),

            "https": "HTTPS only - plain HTTP redirects/denied. No cleartext convenience mode.",

        },

        "network": network_packet(),

        "transition": tr_admin.compress_packet(),

    }

def set_door(kind: str = "", *, rotate: bool = False) -> dict[str, Any]:

    """Set path|invite. Rotate mints a new token (required the first time invite is on)."""

    from agent_coord.config import save_config, settings



    want = (kind or _door.mode() or "path").strip().lower()

    if want in ("token", "link"):

        want = "invite"

    if want in ("entra", "oidc", "ad", "ldap"):

        want = "directory"

    if want in ("mill-iam",):

        want = "iam"

    if want not in _door._MODES:

        raise ValueError("door must be path, invite, directory, or iam")

    s = settings()

    data = {

        "host": s["host"],

        "port": int(s["port"]),

        "user": s["user"],

        "password": s["password"],

        "database": s["database"],

        "node": s.get("node") or "",

        "dashboard_bind": s["dashboard_bind"],

        "dashboard_port": int(s["dashboard_port"]),

        "door": want,

        "directory_kind": s.get("directory_kind") or "entra",

        "directory_issuer": s.get("directory_issuer") or "",

        "directory_client_id": s.get("directory_client_id") or "",

        "directory_logout_url": s.get("directory_logout_url") or "",

        "lan_only": s.get("lan_only") or "0",

    }

    written = save_config(data)

    token = None

    key_row = None

    hashed = _door.hash_path().is_file() and len(_door.hash_path().read_text(encoding="utf-8").strip()) == 64

    if rotate or (want == "invite" and not hashed and not any(k.get("status") == "active" for k in _door.list_keys())):

        try:

            key_row = _door.mint_key(label="rotated" if rotate else "ootb", created_by="door", sync_legacy=True)

            token = key_row.get("token")

            hashed = True

        except Exception:

            token = _door.mint()

            hashed = True

    path = _door._invite_path_with_ca(token) if token else "/?invite=<token>"

    return {

        "door": want,

        "config_path": str(written),

        "hash_set": hashed,

        "token": token,

        "key": key_row,

        "invite_path": path if want == "invite" else "/",

        "board": _door.board_packet() if want == "invite" else None,

        "note": {

            "invite": (

                "invite: missing/wrong/expired/revoked token is 404. Writes still need a mill session token. "

                "Re-run install wall so mill-wall (nginx TLS) gates / when door=invite. "

                "Keys: invite --mint / --list / --revoke / --ttl."

            ),

            "directory": (

                "directory: human or agent token checked against directory_issuer. "

                "Empty issuer is not armed (still path). Groups map to mill roles. Admin is the mill admin role."

            ),

            "iam": (

                "iam: same issuer check as directory, for an office with no company directory. "

                "Cloud IAM stays on the VM. It is not this door."

            ),

        }.get(want, "path: house default, no login. LAN/VPN is the wall."),

    }
