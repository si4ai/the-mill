"""Version, office config, routine pack, and office score readers."""

from __future__ import annotations

import re
from typing import Any
from agent_coord.server.admin.guard import OFFICE_ROSTER_ID

import agent_coord.server.glance as _glance


def versions() -> dict[str, Any]:
    from importlib.metadata import PackageNotFoundError, version

    from agent_coord.install.packver import package_version, package_version_info

    info = package_version_info()
    process = str(package_version() or "")
    checkout = str(info.get("version") or "") if info.get("source") == "pyproject" else None
    try:
        installed = version("the-mill")
    except PackageNotFoundError:
        installed = None
    return {
        "process": process,
        "installed": installed,
        "checkout": checkout,
        "skew": bool(installed) and installed != process,
    }


def office_config(*, api_only: bool) -> dict[str, Any]:
    """Process facts. Host and database name only. No user, password, or secret."""
    from agent_coord.config import mill_trust, settings
    from agent_coord.server.admin.door import DEFAULT_INVITE_TTL, mode
    from agent_coord.server.allow import load_allow
    from agent_coord.server.netbind import lan_only_enabled, office_dir

    s = settings()
    door = mode()
    logout = bool(str(s.get("directory_logout_url") or "").strip())
    ssl = office_dir() / "ssl"
    allow = []
    for rule in load_allow():
        text = str(rule or "").strip()
        if _glance._SAFE_ALLOW.fullmatch(text):
            allow.append(text)
        if len(allow) >= 64:
            break
    return {
        "door": door if door in ("path", "invite", "ip", "directory", "iam") else "path",
        "trust": "limited" if mill_trust() == "limited" else "high",
        "https": True,
        "bind": str(s.get("dashboard_bind") or "")[:64],
        "lan_only": bool(lan_only_enabled()),
        "cert_present": (ssl / "wall.crt").is_file() and (ssl / "wall.key").is_file(),
        "one_process": True,
        "api_only": bool(api_only),
        "serves_glass": not api_only,
        "static_cache": "pinned ?v=: public, max-age=31536000, immutable; else public, max-age=60 + ETag",
        "api_cache": "no-store",
        "mysql_host": str(s.get("host") or "")[:255],
        "mysql_database": str(s.get("database") or "")[:64],
        "issuer_set": bool(str(s.get("directory_issuer") or "").strip()),
        "client_id_present": bool(str(s.get("directory_client_id") or "").strip()),
        "logout_url_present": logout,
        "sign_out_link": logout and door in ("directory", "iam"),
        "allow": allow,
        "default_ttl": DEFAULT_INVITE_TTL,
    }


def _pack_routines() -> set[str] | None:
    try:
        import agent_coord
        from pathlib import Path

        root = Path(agent_coord.__file__).resolve().parent / "server" / "sql"
        order = (root / "apply_order.txt").read_text(encoding="utf-8").splitlines()
        create = re.compile(
            r"CREATE\s+(?:PROCEDURE|FUNCTION)\s+`?(mill_[A-Za-z0-9_]+)`?",
            re.I,
        )
        skip = {"wipe.sql", "tables.sql"}
        found: set[str] = set()
        for name in order:
            name = name.strip()
            if not name or name.startswith("#") or name in skip:
                continue
            found.update(create.findall((root / name).read_text(encoding="utf-8")))
        return found
    except Exception:
        return None


def _office_scores(cn) -> dict[str, tuple]:
    rows = _glance._q(
        cn,
        "SELECT s.kpi, CAST(lp.value AS CHAR), JSON_UNQUOTE(JSON_EXTRACT(s.meta, '$.target')), s.updated "
        "FROM score s "
        "JOIN member m ON m.desk_id = s.desk_id "
        "LEFT JOIN score_point lp ON lp.id = ("
        " SELECT p2.id FROM score_point p2 WHERE p2.score_id = s.id"
        " ORDER BY p2.created DESC, p2.id DESC LIMIT 1) "
        f"WHERE m.name_id = {OFFICE_ROSTER_ID} "
        "/* glance:office-scores */",
    )
    out: dict[str, tuple] = {}
    for row in rows or []:
        kpi = str(row[0] or "")
        if kpi and kpi not in out:
            out[kpi] = row[1:]
    return out
