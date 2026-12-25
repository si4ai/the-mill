# -*- coding: utf-8 -*-
"""Card 1636: a tw run that ends while its connect link is cut still delivers its real exit."""
from __future__ import annotations

import sys
import threading
import time

from agent_coord.client.tw.link import serve
from agent_coord.client.tw.proc import list_runs, run_argv, stop_run


def _home(monkeypatch, tmp_path):
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)


def _sitting(monkeypatch) -> None:
    monkeypatch.setattr(
        "agent_coord.client.seat.status.look",
        lambda *args, **kwargs: type("_s", (), {"kind": "sitting"})(),
    )


def _wait(pred, seconds: float = 5) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if pred():
            return
        time.sleep(0.05)
    raise AssertionError("timed out")


def _events(hops):
    return [item for item in hops if item.get("verb") == "tw.event"]


def test_exit_while_link_cut_is_delivered_on_reconnect(tmp_path, monkeypatch) -> None:
    _home(monkeypatch, tmp_path)
    _sitting(monkeypatch)
    hops: list[dict] = []
    lock = threading.Lock()

    def ok(body):
        with lock:
            hops.append(dict(body))
        return {"ok": True, "result": {"done": "noop"}}

    monkeypatch.setattr("agent_coord.client.http.mill_http_call", ok)
    desk = "tw-cut"
    gate = tmp_path / "go"
    link = serve(desk)
    box: dict = {}

    def go() -> None:
        box["code"] = run_argv(
            desk,
            [
                sys.executable,
                "-c",
                "import os,sys,time\nwhile not os.path.exists(sys.argv[1]): time.sleep(0.02)",
                str(gate),
            ],
        )

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    again = None
    try:
        _wait(lambda: any(item.get("kind") == "start" for item in _events(hops)))
        watch_id = [item for item in _events(hops) if item.get("kind") == "start"][0]["watch_id"]
        # mill connect cycles: its link closes while the run is still going.
        link.close()
        link = None
        time.sleep(0.3)
        assert thread.is_alive(), box
        gate.write_text("go")
        thread.join(10)
        assert not thread.is_alive(), box
        assert box["code"] == 0
        # The run finished with the link cut; nothing reached the office yet.
        assert [item["kind"] for item in _events(hops)] == ["start"]

        # The next connect opens its link: the exit goes out before the reconcile list.
        hops.clear()
        again = serve(desk)
        _wait(lambda: any(item.get("verb") == "tw.reconcile" for item in hops))
        time.sleep(0.3)
        ends = [item for item in _events(hops) if item.get("watch_id") == watch_id]
        assert [item["kind"] for item in ends] == ["exit"], hops
        assert ends[0]["exit_code"] == 0
        assert ends[0].get("cause") is None
        order = [item.get("verb") for item in hops]
        exit_at = next(i for i, item in enumerate(hops) if item.get("kind") == "exit")
        assert exit_at < order.index("tw.reconcile"), hops
        reconcile = [item for item in hops if item.get("verb") == "tw.reconcile"][0]
        assert watch_id not in reconcile["live"]
        rows = {row["watch_id"]: row for row in list_runs(desk)}
        assert rows[watch_id]["exit_code"] == 0
    finally:
        if thread.is_alive():
            gate.write_text("go")
            for row in list_runs(desk):
                stop_run(desk, row["watch_id"])
            thread.join(2)
        if link is not None:
            link.close()
        if again is not None:
            again.close()


def test_exit_after_reconnect_while_running_is_delivered(tmp_path, monkeypatch) -> None:
    """The link is cut and a new connect's link is up before the run ends."""
    _home(monkeypatch, tmp_path)
    _sitting(monkeypatch)
    hops: list[dict] = []
    lock = threading.Lock()

    def ok(body):
        with lock:
            hops.append(dict(body))
        return {"ok": True, "result": {"done": "noop"}}

    monkeypatch.setattr("agent_coord.client.http.mill_http_call", ok)
    # run_argv runs inside this pytest process, whose command line is not tw's.
    monkeypatch.setattr("agent_coord.client.tw.proc._still_tw", lambda pid: pid > 0)
    desk = "tw-cut-live"
    gate = tmp_path / "go"
    link = serve(desk)
    box: dict = {}

    def go() -> None:
        box["code"] = run_argv(
            desk,
            [
                sys.executable,
                "-c",
                "import os,sys,time\nwhile not os.path.exists(sys.argv[1]): time.sleep(0.02)",
                str(gate),
            ],
        )

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    again = None
    try:
        _wait(lambda: any(item.get("kind") == "start" for item in _events(hops)))
        watch_id = [item for item in _events(hops) if item.get("kind") == "start"][0]["watch_id"]
        link.close()
        link = None
        time.sleep(0.3)
        hops.clear()
        again = serve(desk)
        _wait(lambda: any(item.get("verb") == "tw.reconcile" for item in hops))
        reconcile = [item for item in hops if item.get("verb") == "tw.reconcile"][0]
        assert watch_id in reconcile["live"], hops
        assert thread.is_alive(), box
        gate.write_text("go")
        thread.join(10)
        assert not thread.is_alive(), box
        assert box["code"] == 0

        def ended() -> bool:
            again.drain()
            return any(
                item.get("watch_id") == watch_id and item.get("kind") == "exit" for item in _events(hops)
            )

        _wait(ended)
        ends = [item for item in _events(hops) if item.get("watch_id") == watch_id and item["kind"] != "start"]
        assert [item["kind"] for item in ends] == ["exit"], hops
        assert ends[0]["exit_code"] == 0
    finally:
        if thread.is_alive():
            gate.write_text("go")
            for row in list_runs(desk):
                stop_run(desk, row["watch_id"])
            thread.join(2)
        if link is not None:
            link.close()
        if again is not None:
            again.close()
