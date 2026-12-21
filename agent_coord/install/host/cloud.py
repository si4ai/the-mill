"""Cloud office local probe, cloud notes, and the cloud role writer.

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


def probe_cloud_local(*, dest: Path | None = None) -> dict[str, Any]:
    """Local-only S3 probes for mill install cloud. No cloud API calls; no key storage."""
    dest = dest or _host().office_dir()
    probes: dict[str, Any] = {}

    # https_443_intent - listening or configs intend 443
    listening_443 = False
    try:
        import socket

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            listening_443 = s.connect_ex(("127.0.0.1", 443)) == 0
    except OSError:
        listening_443 = False
    conf_443 = False
    for name in ("nginx-wall.conf", "httpd-wall.conf", "wall.env"):
        p = dest / name
        if p.is_file():
            try:
                blob = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                blob = ""
            if "443" in blob:
                conf_443 = True
                break
    https_ok = bool(listening_443 or conf_443)
    probes["https_443_intent"] = {
        "id": "https_443_intent",
        "ok": https_ok,
        "skip": False,
        "detail": (
            "443 listening on loopback"
            if listening_443
            else ("wall/httpd config intends 443" if conf_443 else "443 not listening yet; configs do not show 443 - expected before install server --apply --public")
        ),
    }

    # mysql_not_public_bind - mysqld-office.cnf or common cnf bind-address
    bind_detail = "no mysqld bind snippet found yet (default after install: private/loopback)"
    bind_ok = True  # fail-open until configured; warn only if clearly public
    bind_skip = True
    cnf_candidates = [
        dest / "mysqld-office.cnf",
        Path("/etc/mysql/mysql.conf.d/mysqld.cnf"),
        Path("/etc/mysql/mariadb.conf.d/50-server.cnf"),
        Path("/etc/my.cnf"),
    ]
    for cnf in cnf_candidates:
        if not cnf.is_file():
            continue
        try:
            blob = cnf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        bind_skip = False
        public = False
        for line in blob.splitlines():
            raw = line.split("#", 1)[0].strip().lower()
            if raw.startswith("bind-address") and "=" in raw:
                val = raw.split("=", 1)[1].strip().strip('"').strip("'")
                if val in ("0.0.0.0", "::", "*"):
                    public = True
                    bind_detail = f"{cnf}: bind-address={val} (public - refuse for S3)"
                else:
                    bind_detail = f"{cnf}: bind-address={val}"
                break
        if "Never 0.0.0.0/0" in blob or "bind-address = 127.0.0.1" in blob.replace(" ", ""):
            # office snippet style
            if not public:
                bind_detail = f"{cnf}: private bind intent"
        bind_ok = not public
        break
    probes["mysql_not_public_bind"] = {
        "id": "mysql_not_public_bind",
        "ok": bind_ok,
        "skip": bind_skip,
        "detail": bind_detail,
    }

    # ssh_hardened_signal - readable sshd_config cues only
    ssh_ok = False
    ssh_skip = True
    ssh_detail = "sshd_config not readable on this host (skip)"
    if os.name != "nt":
        for sshd in (Path("/etc/ssh/sshd_config"), Path("/etc/sshd_config")):
            if not sshd.is_file():
                continue
            try:
                blob = sshd.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            ssh_skip = False
            lines = []
            for line in blob.splitlines():
                raw = line.split("#", 1)[0].strip()
                if not raw:
                    continue
                low = raw.lower()
                if low.startswith("passwordauthentication") or low.startswith("permitrootlogin"):
                    lines.append(raw)
            joined = " | ".join(lines) if lines else "no PasswordAuthentication/PermitRootLogin lines"
            hardened = False
            lowblob = "\n".join(lines).lower()
            if "passwordauthentication no" in lowblob:
                hardened = True
            if "permitrootlogin no" in lowblob or "permitrootlogin prohibit-password" in lowblob or "permitrootlogin without-password" in lowblob:
                hardened = True
            ssh_ok = hardened
            ssh_detail = joined
            break
    else:
        ssh_detail = "Windows host: lock RDP to operator (no sshd_config probe)"
        ssh_skip = True
        ssh_ok = False
    probes["ssh_hardened_signal"] = {
        "id": "ssh_hardened_signal",
        "ok": ssh_ok,
        "skip": ssh_skip,
        "detail": ssh_detail,
    }

    # door_invite - invite is default on public hosts
    door = "path"
    try:
        from agent_coord.server.admin.door import mode as door_mode

        door = str(door_mode() or "path")
    except Exception:
        door = "path"
    door_ok = door == "invite"
    probes["door_invite"] = {
        "id": "door_invite",
        "ok": door_ok,
        "skip": False,
        "detail": f"door={door}" + ("" if door_ok else " (public hosts: mill invite --door invite)"),
    }

    return {
        "probes": probes,
        "summary": {
            "https_443_intent": probes["https_443_intent"]["ok"],
            "mysql_not_public_bind": probes["mysql_not_public_bind"]["ok"] or probes["mysql_not_public_bind"]["skip"],
            "ssh_hardened_signal": probes["ssh_hardened_signal"]["ok"] or probes["ssh_hardened_signal"]["skip"],
            "door_invite": probes["door_invite"]["ok"],
        },
    }


def cloud_notes(provider: str = "self") -> str:
    from agent_coord.install.catalog import (
        PRINTED_CLOUD_IDS,
        cloud_runbook,
        normalize_cloud,
        printed_cloud_id,
    )

    requested = normalize_cloud(provider)
    pid = printed_cloud_id(requested)
    printed = "|".join(PRINTED_CLOUD_IDS)
    return f"""# Cloud office - S3 agent spine (wording + local probes)

Single-tenant office on a VM: same product as a local host. Mill never stores cloud access keys and never calls cloud APIs.

## Spine (on the VM)

```
python -m pip install the-mill
mill install server --apply --public
mill init --yes
```

`--public` = Wall/API reachability off-box - **not** open MySQL.

## Door

**Invite door DEFAULT** on public hosts. Mint/enable invite; desks `mill join` + `mill connect`.
**No VPN-as-door.**

## Printed providers

First-class in this runbook: `{printed}`. This runbook: **{pid}** (requested `{requested}`).
Other provider ids normalize to generic Linux (`self`) for printing.
Playbook: `docs/install/cloud/{pid}.md` (installed pack: `share/the-mill/docs/install/cloud/{pid}.md`).

## Local probe contract

Named probes (this machine only): `https_443_intent`, `mysql_not_public_bind`, `ssh_hardened_signal`, `door_invite`.
See docs/install/CLOUD.md. Not a substitute for live cloud VM measure.

## Status

**not measured OOTB** until #502 (`ootb-cloud-aws-azure-gcp`). Linux systemd mill-wall OOTB also deferred.

## Day-2

`mill update` then recycle mill-wall - see docs/install/HOST.md.

## Book

Default: **MySQL 8 (InnoDB)** on the VM, bind `127.0.0.1`. Managed DB later. Do not invent migrate.

## Done-report shape

- Wall: `https://<dns-or-ip>/`
- Join: `mill invite --seat <desk> --roster <roster>` mints the welcome link; the desk saves it to a file and runs `mill join --link-file LINKFILE` then `mill connect DESK` (docs/JOIN.md)
- Security checklist ticks: MySQL not public; Wall HTTPS on 443; SSH/RDP locked; invite door; no cloud keys in mill; join fail-closed if CA missing

{cloud_runbook(requested)}
"""


def _write_cloud(dest: Path, provider: str = "self") -> dict[str, Any]:
    from agent_coord.install.catalog import normalize_cloud, printed_cloud_id

    path = dest / "cloud-office.txt"
    requested = normalize_cloud(provider)
    pid = printed_cloud_id(requested)
    text = _host().cloud_notes(provider)
    path.write_text(text, encoding="utf-8")
    probe_row = _host().probe_cloud_local(dest=dest)
    probes = probe_row.get("probes") or {}
    # Append probe snapshot to runbook for agent evidence
    lines = ["", "## Local probe snapshot (this machine)", ""]
    for key in ("https_443_intent", "mysql_not_public_bind", "ssh_hardened_signal", "door_invite"):
        row = probes.get(key) or {}
        state = "skip" if row.get("skip") else ("pass" if row.get("ok") else "warn")
        lines.append(f"- `{key}`: {state} - {row.get('detail') or ''}")
    lines.append("")
    lines.append("Status: **not measured OOTB** / #502 until measured.")
    lines.append("")
    with path.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines))

    warnings: list[str] = []
    if "0.0.0.0/0" in text and "never 0.0.0.0/0" not in text.lower():
        warnings.append("cloud notes must refuse a public MySQL security group")
    mysql_probe = probes.get("mysql_not_public_bind") or {}
    if mysql_probe.get("ok") is False and not mysql_probe.get("skip"):
        warnings.append(str(mysql_probe.get("detail") or "MySQL bind looks public"))

    next_steps = [
        "Wall https://<dns-or-ip>/",
        "Invite/join: mill invite --seat <desk> --roster <roster>; the desk saves it to a file and runs mill join --link-file LINKFILE then mill connect DESK (docs/JOIN.md)",
        "Security checklist: MySQL not public; Wall HTTPS 443; SSH/RDP locked; invite door; no cloud keys in mill; CA fail-closed",
        "not measured OOTB / #502 until measured",
        f"Provider appendix printed as {pid} (requested {requested}); first-class: aws|azure|gcp|self",
    ]
    if not (probes.get("door_invite") or {}).get("ok"):
        next_steps.insert(1, "Public host: mill invite --door invite (then mint/enable)")

    return {
        "ok": not warnings,
        "role": "cloud",
        "provider": pid,
        "provider_requested": requested,
        "files": [str(path)],
        "probes": probes,
        "probe_summary": probe_row.get("summary") or {},
        "warnings": warnings,
        "next": next_steps,
        "measured_ootb": False,
        "issue": 502,
    }
