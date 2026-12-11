# -*- coding: utf-8 -*-
"""Cards 1510, 1513, 1516: what a connect prints, and where.

1510: under `mill connect DESK -- CMD`, CMD's stdout holds only CMD's output; the
connect's own lines go to stderr.
1513: every HINT and chain line the connect prints parses as JSON.
1516: the busy refusal says how to share the sitting connect (mill pair).
"""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import time

from agent_coord.client.build_wake import classify
from agent_coord.client.seat.status import held_message
from agent_coord.server import hint_buf


def test_cmd_stdout_is_its_own_and_connect_lines_go_to_stderr():
    prog = textwrap.dedent(
        """
        import json, sys
        print(json.dumps({"desk": "builder", "mode": "ws"}), flush=True)
        from agent_coord.client.seat import session
        session.keep_stdout_for_run()
        print(json.dumps({"ready": True, "desk": "builder"}), flush=True)
        print(json.dumps({"kind": "sync", "sync": []}), flush=True)
        import subprocess
        p = subprocess.Popen([sys.executable, "-c", "print('CMD OUT')"], stdout=session._RUN_STDOUT)
        sys.exit(p.wait())
        """
    )
    # The banner before keep_stdout_for_run is printed by mill_here_over_http only
    # after the redirect (http.py calls keep_stdout_for_run first); here it shows the
    # redirect itself: lines after it never reach fd 1.
    got = subprocess.run([sys.executable, "-c", prog], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stderr
    assert got.stdout.splitlines()[-1] == "CMD OUT"
    assert '"ready"' not in got.stdout and '"sync"' not in got.stdout
    assert '"ready"' in got.stderr and '"sync"' in got.stderr


def test_connect_calls_the_redirect_before_its_banner():
    import inspect

    from agent_coord.client import http

    src = inspect.getsource(http.mill_here_over_http)
    assert src.index("keep_stdout_for_run()") < src.index('"mode": "ws"')


def test_hint_and_route_lines_are_json(tmp_path, monkeypatch, capsys):
    from agent_coord.client import dispatch

    monkeypatch.setattr(hint_buf, "hint_path", lambda desk: tmp_path / "h.jsonl")
    monkeypatch.setattr(dispatch, "dispatch_hint", lambda desk, frame, replay=False: "work")
    buf = hint_buf.HintBuf("builder")
    buf.put_recv({"kind": "mail", "id": 7, "hint": "mail", "ok": True, "note": None})
    import threading

    stop = threading.Event()
    t = threading.Thread(target=hint_buf.drain_loop, args=(buf, stop), daemon=True)
    t.start()
    deadline = time.time() + 5
    while not buf.q.empty() and time.time() < deadline:
        time.sleep(0.05)
    time.sleep(0.3)
    stop.set()
    t.join(2)
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert lines, "the drain printed nothing"
    rows = [json.loads(ln) for ln in lines]
    assert any("HINT" in r for r in rows)
    assert {"route": "hit", "desk": "builder"} in rows


def test_build_wake_reads_a_json_hint_line_and_an_old_dict_line():
    seen: set[str] = set()
    sit: set[str] = set()
    new = json.dumps({"HINT": {"id": 9, "kind": "mail", "from": "validator"}})
    assert classify(new, seen, sit, "builder") == ["HINT mail 9 from validator"]
    old = "{'HINT': {'id': 10, 'kind': 'mail', 'from': 'builder'}}"
    assert classify(old, seen, sit, "builder") == ["HINT mail 10"]
    assert classify(json.dumps({"HINT": {"kind": "ping", "id": 1}}), seen, sit, "builder") == []


def test_busy_refusal_names_mill_pair():
    for msg in (held_message(), held_message(4242)):
        assert "retry when it exits" in msg
        assert "mill pair LABEL" in msg and "mill pair --redeem" in msg
