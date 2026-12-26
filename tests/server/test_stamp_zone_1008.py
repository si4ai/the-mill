"""Card 1008: timestamps in desk replies carry an explicit zone."""
from __future__ import annotations

from datetime import datetime

from agent_coord.server.stamp_zone import with_zone


def _offset(text: str) -> str:
    off = datetime.fromisoformat(text).astimezone().strftime("%z")
    return off[:3] + ":" + off[3:]


def test_connected_heartbeat_gets_the_book_clock_offset() -> None:
    stamp = "2026-11-01 10:58:52.123456"
    got = with_zone({"result": [{"owner": "desk-a", "heartbeat": stamp, "last_wake": "2026-12-25T15:47:30Z"}]})
    row = got["result"][0]
    assert row["heartbeat"] == stamp + _offset(stamp)
    assert row["last_wake"] == "2026-12-25T15:47:30Z"


def test_todo_show_body_stamp_gets_a_zone_and_body_text_does_not() -> None:
    stamp = "2026-12-04 20:22:22.131237"
    got = with_zone({"body_stamp": stamp, "detail": "meet at 2026-12-04 20:22:22"})
    assert got["body_stamp"] == stamp + _offset(stamp)
    assert got["detail"] == "meet at 2026-12-04 20:22:22"


def test_sync_created_and_offsets_already_present() -> None:
    stamp = "2026-12-25 14:47:23"
    got = with_zone({"sync": [{"created": stamp}], "since": "2026-12-25 10:00:00+00:00"})
    assert got["sync"][0]["created"] == stamp + _offset(stamp)
    assert got["since"] == "2026-12-25 10:00:00+00:00"


def test_saved_body_stamp_compare_drops_the_offset() -> None:
    from agent_coord.client.body_read import stamp_text

    stamp = "2026-12-04 20:22:22.131237"
    assert stamp_text(stamp + _offset(stamp)) == stamp


def test_todo_full_body_updated_and_edited_line_get_a_zone() -> None:
    stamp = "2026-11-19 18:47:26.006551"
    zone = _offset(stamp)
    card = {
        "id": 1223,
        "body_updated": stamp,
        "body_updater": "auditor",
        "edited": "edited by auditor at " + stamp,
        "body_stamp": stamp,
        "detail": "edited by auditor at " + stamp,
    }
    got = with_zone({"result": {"groups": [{"items": [card]}]}})
    row = got["result"]["groups"][0]["items"][0]
    assert row["body_updated"] == stamp + zone
    assert row["edited"] == "edited by auditor at " + stamp + zone
    assert row["body_stamp"] == stamp + zone
    assert row["detail"] == "edited by auditor at " + stamp


def test_mail_thread_edited_letter_body_updated_gets_a_zone() -> None:
    stamp = "2026-11-19 01:02:03.000000"
    zone = _offset(stamp)
    letter = {"id": 12, "body_updated": stamp, "edited": "edited by sender at " + stamp}
    got = with_zone({"result": {"chain": [letter]}})["result"]["chain"][0]
    assert got["body_updated"] == stamp + zone
    assert got["edited"] == "edited by sender at " + stamp + zone
    zoned = with_zone({"edited": "edited by sender at " + stamp + zone})
    assert zoned["edited"] == "edited by sender at " + stamp + zone


def test_replace_body_history_old_updated_gets_a_zone() -> None:
    old = "2026-11-19 18:46:37.827045"
    got = with_zone({"result": [{"old_updated": old, "replaced_at": old}]})["result"][0]
    assert got["old_updated"] == old + _offset(old)
    assert got["replaced_at"] == old + _offset(old)
