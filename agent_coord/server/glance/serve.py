"""HTTP glance packet loading, sign-in checks, and request handler."""

from __future__ import annotations

import json
import secrets
import time
from typing import Any

import agent_coord.server.glance as _glance


def client_bits(*, peer: str, forwarded: str, token: str) -> dict[str, Any]:
    """This browser only. A boolean and a station address. The token stays here."""
    from agent_coord.server.allow import door_client, workstation_ip

    station = workstation_ip(door_client(peer or "", forwarded or "")[0])
    if not _glance._SAFE_STATION.fullmatch(station or ""):
        station = ""
    return {"station": station, "signed_in": _glance._signed_in(token)}


def _signed_in(token: str) -> bool:
    raw = (token or "").strip()
    if not raw:
        return False
    try:
        from agent_coord.client.tokens import token_hash
        from agent_coord.server.middleware import _office
        from agent_coord.server.records import human as rec_human

        with _office() as book:
            return bool(rec_human.open(book._cn, token_hash(raw)))
    except Exception:
        return False


def load_packet(*, api_only: bool) -> dict[str, Any]:
    from agent_coord.server.middleware import _office

    with _office() as book:
        return _glance.build(book._cn, api_only=api_only)


def serve(handler, path: str, token: str, *, api_only: bool) -> None:
    """Answer one glance GET. Unknown section is HTTP 404. Book text is not returned."""
    from urllib.parse import parse_qs, urlparse

    import time

    from agent_coord.server.middleware import _json, cached_read

    if not _glance.read_allowed(handler):
        handler._send(404, b"not found\n", "text/plain; charset=utf-8")
        return
    tail = path[len("/api/glance") :].strip("/")
    if tail == "":
        section = ""
    elif tail in _glance.SECTIONS:
        section = tail
    else:
        handler._send(
            404,
            _json({"error": "unknown glance section", "secrets": "redacted"}),
            "application/json; charset=utf-8",
        )
        return
    qs = parse_qs(urlparse(handler.path).query)
    timings = str((qs.get("timings") or [""])[0] or "").strip().lower() in ("1", "true", "yes")

    def produce() -> bytes:
        return json.dumps(_glance.seal(_glance.load_packet(api_only=api_only)), default=str).encode("utf-8")

    started = time.perf_counter()
    try:
        if timings:
            raw = produce()
        else:
            raw, _hit = cached_read("glance", produce)
    except Exception:
        try:
            from agent_coord.server.push import api_log

            api_log("GET /api/glance 500")
        except Exception:
            pass
        handler._send(
            500,
            _json({"error": "glance unavailable", "secrets": "redacted"}),
            "application/json; charset=utf-8",
        )
        return
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    peer = (getattr(handler, "client_address", None) or ("", 0))[0]
    forwarded = ""
    headers = getattr(handler, "headers", None)
    if headers is not None:
        forwarded = str(headers.get("x-forwarded-for") or "")
    bits = _glance.client_bits(peer=str(peer or ""), forwarded=forwarded, token=token or "")
    office = doc.get("office")
    if isinstance(office, dict):
        office["station"] = bits["station"]
        office["signed_in"] = bool(bits["signed_in"])
    doc = _glance.seal(doc)
    if section:
        body = doc.get(section)
        if not isinstance(body, dict):
            body = {"secrets": "redacted"}
    else:
        body = doc
    if timings:
        body = dict(body)
        body["timings"] = {"sql_ms": round((time.perf_counter() - started) * 1000.0, 1)}
    handler._send(200, _json(_glance.seal(body)), "application/json; charset=utf-8")
