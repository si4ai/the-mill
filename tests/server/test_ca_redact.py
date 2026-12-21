"""PEM redaction covers base64 CA and pem= on welcome links (#172 / #253)."""
from __future__ import annotations

import base64


def test_seal_redacts_base64_ca_and_pem_query():
    from agent_coord.server.glance import seal

    pem = "-----BEGIN CERTIFICATE-----\nMIIBTESTCA\n-----END CERTIFICATE-----\n"
    blob = base64.b64encode(pem.encode("utf-8")).decode("ascii")
    url = "https://wall.example/welcome?desk=bot&seat=sekrit&pem=" + blob
    out = seal({"join_argv": ["mill", "join", url], "ca": pem, "note": "keep"})
    assert "ca" not in out or out.get("ca") == "[redacted]"
    joined = " ".join(out["join_argv"])
    assert "sekrit" not in joined
    assert blob not in joined
    assert "pem=[redacted]" in joined or "pem=" + blob not in joined
    assert "MIIBTESTCA" not in str(out)
