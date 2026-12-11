"""Card 1586: an office refusal that a sender raises counts as a refusal, not as a transport error.

mill_http_call raises CoordError("tw.event: ...") for the office's own refusal; the tw link's sender
returns the reply dict. An outbox sender built on mill_http_call retried a refused row forever.
"""
from __future__ import annotations

import os

import pytest

from agent_coord.client.tw.outbox import REFUSALS_BEFORE_QUARANTINE, Outbox, outbox_path, send_pending
from agent_coord.helpers.errors import CoordError

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the outbox home is a posix shape here")


def _box(monkeypatch, tmp_path, desk: str) -> Outbox:
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    box = Outbox(outbox_path(desk))
    for i in range(3):
        box.add({"watch_id": "tw-%d" % i, "kind": "start", "ts_ms": i})
    return box


def test_a_raised_office_refusal_moves_the_row_aside_and_the_rest_send(tmp_path, monkeypatch) -> None:
    box = _box(monkeypatch, tmp_path, "raised-a")
    sent: list[str] = []

    def call(body):
        if body["watch_id"] == "tw-0":
            raise CoordError("tw.event: unknown kind")
        sent.append(body["watch_id"])
        return {"ok": True}

    for _ in range(REFUSALS_BEFORE_QUARANTINE + 2):
        send_pending(box, call)
    assert sent == ["tw-1", "tw-2"] and box.count() == 0
    dead = box._db.execute("SELECT watch_id, error FROM hop_dead").fetchall()
    assert [tuple(r) for r in dead] == [("tw-0", "tw.event: unknown kind")]
    box.close()


def test_a_raised_transport_error_stays_queued(tmp_path, monkeypatch) -> None:
    box = _box(monkeypatch, tmp_path, "raised-b")

    def call(body):
        raise CoordError("ws rpc: sitting socket closed")

    for _ in range(REFUSALS_BEFORE_QUARANTINE * 3):
        assert send_pending(box, call) == "down"
    assert box.count() == 3
    box.close()
