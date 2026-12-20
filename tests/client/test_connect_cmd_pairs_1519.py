# -*- coding: utf-8 -*-
"""Card 1519: a second `mill connect DESK -- CMD` on the same box, with the seat held by a
connect of the same OS user, runs CMD on the held seat as a paired session instead of busy."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_coord.client.seat import session, sock
from tests.client.test_connect_share_1448 import _sit

pytestmark = pytest.mark.skipif(not sock.supported(), reason="Unix sockets only")

ROOT = Path(__file__).resolve().parents[2]

# CMD: ask the session who it is, run one mill call through it, and report its exit code.
_CMD = (
    "import json, os\n"
    "from agent_coord.client.seat import sock\n"
    "ep = {'sock': os.environ['MILL_SOCK']}\n"
    "st = sock.call(ep, {'op': 'status', 'secret': os.environ['MILL_SESSION']})\n"
    "print(json.dumps({'as': st.get('as'), 'desk': st.get('desk'), 'ok': st.get('ok')}))\n"
    "raise SystemExit(7)\n"
)


@pytest.fixture(autouse=True)
def _restore_keep_sit():
    # hold() sets the process-wide KEEP_SIT_FOR_RUN; put it back so later tests see a plain sit.
    from agent_coord.server import hint_buf

    old = hint_buf.KEEP_SIT_FOR_RUN
    yield
    hint_buf.KEEP_SIT_FOR_RUN = old


def _hold(run):
    return session.hold("hookdesk", "tok", parent=os.getppid(), refuse=True,
                        parent_gone=lambda p: True, run=run)


def test_second_connect_cmd_runs_on_the_held_seat_as_a_paired_session(tmp_path, monkeypatch, capfd):
    def body(ep):
        root = {"sock": ep["sock"], "secret": ep["secret"]}
        code = _hold([sys.executable, "-c", _CMD])
        listed = sock.call(root, {"op": "pair_list", "secret": ep["secret"]})["sessions"]
        alive = sock.call(root, {"op": "status", "secret": ep["secret"]})
        return code, listed, alive

    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    (code, listed, alive), sent = _sit(tmp_path, monkeypatch, body)
    out, err = capfd.readouterr()
    assert code == 7  # the connect exits with CMD's exit code
    row = json.loads(out.strip().splitlines()[-1])
    assert row["ok"] is True and row["desk"] == "hookdesk"
    assert row["as"] not in (None, "", sock.ROOT)  # a paired session, not the holder's own
    assert '"paired": true' in err
    # The paired session ended with CMD, and the holder still sits.
    assert all(s["name"] != row["as"] for s in listed), listed
    assert alive.get("ok") is True and alive.get("as") == sock.ROOT
    # No second sit reached the office: the fake /ws saw no connect from the second process.
    assert not any(m.get("verb") == "connect" for m in sent)


def test_connect_cmd_with_no_local_holder_still_sits(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_COORD_MILL_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert session._run_on_local_holder("hookdesk", ["true"]) is None


def test_take_does_not_pair(monkeypatch):
    called = []
    monkeypatch.setattr(session, "_run_on_local_holder", lambda d, r: called.append(d) or 0)
    monkeypatch.setattr(session, "open_session", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sat")))
    with pytest.raises(RuntimeError, match="sat"):
        session.hold("hookdesk", "tok", parent=1, refuse=False, parent_gone=lambda p: True, run=["true"])
    assert called == []
