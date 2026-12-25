# -*- coding: utf-8 -*-
"""Card 1631: tunable default tw output cap (2 KB head / 4 KB tail), env/CLI overrides, and metadata."""
from __future__ import annotations

import subprocess
import sys

from agent_coord.helpers import tw_record
from agent_coord.client.tw.cap import CAP_BYTES, ENV_CAP_BYTES, HEAD_BYTES, TAIL_BYTES, resolve_cap_bytes
from agent_coord.client.tw.cli import _peel_flags, main
from agent_coord.client.tw.link import serve
from agent_coord.client.tw.proc import _load, log_file, run_argv

BIG = (
    "import sys\n"
    "for i in range(600):\n"
    "    sys.stdout.write('row-%04d ' % i + 'z' * 55 + '\\n')\n"
    "sys.stdout.flush()\n"
)


def _home(monkeypatch, tmp_path):
    for name in ("MILL_TW_WATCH", "MILL_SOCK", "MILL_SESSION", ENV_CAP_BYTES):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("agent_coord.config.mill_home", lambda: tmp_path)
    monkeypatch.setattr("agent_coord.client.offices.desk_local_file", lambda *a, **k: None)


def _capture_hops(monkeypatch) -> list[dict]:
    hops: list[dict] = []
    monkeypatch.setattr(
        "agent_coord.client.http.mill_http_call",
        lambda body: hops.append(dict(body)) or {"ok": True, "result": {"ok": True}},
    )
    return hops


def _run(desk, argv, watch_id, **kw):
    link = serve(desk)
    try:
        code = run_argv(desk, argv, watch_id=watch_id, **kw)
        link.drain()
    finally:
        link.close()
    return code


def test_default_cap_uses_2kb_head_4kb_tail_and_records_metadata(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    hops = _capture_hops(monkeypatch)
    bare = subprocess.run([sys.executable, "-c", BIG], capture_output=True, check=False)
    assert len(bare.stdout) > CAP_BYTES
    assert HEAD_BYTES == 2048 and TAIL_BYTES == 4096

    assert _run("tw-1631-def", [sys.executable, "-c", BIG], "w-def") == 0
    seen = capfdbinary.readouterr()
    assert seen.out.startswith(bare.stdout[:HEAD_BYTES])
    assert seen.out.endswith(bare.stdout[-200:])
    assert len(seen.out) <= HEAD_BYTES + TAIL_BYTES
    assert log_file("tw-1631-def", "w-def").read_bytes() == bare.stdout

    marker = [x for x in seen.err.split(b"\n") if x.startswith(b"tw: output capped:")]
    assert len(marker) == 1
    assert b"lines) from the middle left out" in marker[0]
    assert str(log_file("tw-1631-def", "w-def")).encode() in marker[0]

    row = _load("tw-1631-def")["w-def"]
    assert row["capped"] is True
    assert row["cap_bytes"] == CAP_BYTES
    assert row["out_bytes"] == len(bare.stdout)
    assert row["shown_bytes"] == len(seen.out)
    assert row["shown_bytes"] < row["out_bytes"]

    exit_hops = [h for h in hops if h.get("verb") == "tw.event" and h.get("kind") == "exit"]
    assert len(exit_hops) == 1
    assert exit_hops[0]["bytes_out"] == len(bare.stdout)


def test_under_cap_passthrough_records_uncapped_metadata(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    hops = _capture_hops(monkeypatch)
    child = "import sys\nsys.stdout.write('hello world\\n' * 10)\n"
    bare = subprocess.run([sys.executable, "-c", child], capture_output=True, check=False)

    assert _run("tw-1631-small", [sys.executable, "-c", child], "w-small") == 0
    seen = capfdbinary.readouterr()
    assert seen.out == bare.stdout
    assert b"output capped" not in seen.err

    row = _load("tw-1631-small")["w-small"]
    assert row["capped"] is False
    assert row["out_bytes"] == len(bare.stdout)
    assert row["shown_bytes"] == len(bare.stdout)
    exit_hops = [h for h in hops if h.get("verb") == "tw.event" and h.get("kind") == "exit"]
    assert exit_hops[0]["bytes_out"] == len(bare.stdout)


def test_env_override_tunes_or_disables_cap(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    bare = subprocess.run([sys.executable, "-c", BIG], capture_output=True, check=False)

    # Zero disables capping via env var.
    monkeypatch.setenv(ENV_CAP_BYTES, "0")
    assert _run("tw-1631-env0", [sys.executable, "-c", BIG], "w-env0") == 0
    seen0 = capfdbinary.readouterr()
    assert seen0.out == bare.stdout
    assert b"output capped" not in seen0.err
    assert _load("tw-1631-env0")["w-env0"]["capped"] is False
    assert _load("tw-1631-env0")["w-env0"]["cap_bytes"] == 0

    # Small custom cap via env var caps a smaller output.
    small = "import sys\nsys.stdout.write('a' * 1000 + '\\n')\n"
    monkeypatch.setenv(ENV_CAP_BYTES, "300")
    assert _run("tw-1631-env300", [sys.executable, "-c", small], "w-env300") == 0
    seen300 = capfdbinary.readouterr()
    assert b"tw: output capped:" in seen300.err
    assert len(seen300.out) <= 300
    assert _load("tw-1631-env300")["w-env300"]["capped"] is True
    assert _load("tw-1631-env300")["w-env300"]["cap_bytes"] == 300


def test_cli_cap_bytes_and_invalid_env(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    bare = subprocess.run([sys.executable, "-c", BIG], capture_output=True, check=False)

    assert _peel_flags(["--cap-bytes", "0", "--", "echo", "--cap-bytes"]) == (
        "ok", None, None, ["echo", "--cap-bytes"], False, 0
    )
    assert _peel_flags(["--cap-bytes", "nope", "echo"])[0] == "bad_cap"
    assert resolve_cap_bytes(512, env={ENV_CAP_BYTES: "0"}) == (512, None)
    assert resolve_cap_bytes(None, full=True, env={ENV_CAP_BYTES: "100"}) == (0, None)
    assert resolve_cap_bytes(None, env={ENV_CAP_BYTES: "abc"})[1] is not None

    link = serve("tw-1631-cli")
    try:
        monkeypatch.setattr("agent_coord.client.tw.cli._sitting", lambda: "tw-1631-cli")
        monkeypatch.setattr("agent_coord.client.tokens.resolve_desk_owner", lambda _x: "tw-1631-cli")
        assert main(["--cap-bytes", "0", sys.executable, "-c", BIG]) == 0
        link.drain()
        assert capfdbinary.readouterr().out == bare.stdout

        monkeypatch.setenv(ENV_CAP_BYTES, "bad")
        assert main([sys.executable, "-c", "pass"]) == 2
        assert b"MILL_TW_CAP_BYTES" in capfdbinary.readouterr().err
    finally:
        link.close()


def _exit_record(hops):
    exits = [h for h in hops if h.get("verb") == "tw.event" and h.get("kind") == "exit"]
    assert len(exits) == 1
    return exits[0]["record"]


def _printed_record(err: bytes) -> dict:
    lines = [x for x in err.split(b"\n") if x.startswith(tw_record.PREFIX.encode())]
    assert len(lines) == 1
    return tw_record.parse(lines[0].decode("ascii"))


def test_capped_run_sends_cap_facts_in_its_record_to_the_office(tmp_path, monkeypatch, capfdbinary) -> None:
    # Card 1631: the office stores the end hop's record, so capped and the raw size reach the office.
    _home(monkeypatch, tmp_path)
    hops = _capture_hops(monkeypatch)
    bare = subprocess.run([sys.executable, "-c", BIG], capture_output=True, check=False)

    assert _run("tw-1631-rec", [sys.executable, "-c", BIG], "w-rec") == 0
    seen = capfdbinary.readouterr()
    rec = _exit_record(hops)
    assert rec["capped"] is True
    assert rec["cap_bytes"] == CAP_BYTES
    assert rec["bytes_out"] == len(bare.stdout)
    assert rec["shown_bytes"] == len(seen.out) < rec["bytes_out"]
    # Card 1502: the printed record is the same object the office gets.
    assert _printed_record(seen.err) == rec
    assert tw_record.clean(rec) == rec


def test_uncapped_runs_send_capped_false_in_their_record(tmp_path, monkeypatch, capfdbinary) -> None:
    _home(monkeypatch, tmp_path)
    hops = _capture_hops(monkeypatch)
    child = "import sys\nsys.stdout.write('hello world\\n' * 10)\n"
    bare = subprocess.run([sys.executable, "-c", child], capture_output=True, check=False)

    assert _run("tw-1631-rec-small", [sys.executable, "-c", child], "w-rec-small") == 0
    rec = _exit_record(hops)
    assert rec["capped"] is False
    assert rec["cap_bytes"] == CAP_BYTES
    assert rec["shown_bytes"] == rec["bytes_out"] == len(bare.stdout)

    # --full on a large output: not capped, cap 0.
    hops.clear()
    link = serve("tw-1631-rec-full")
    try:
        monkeypatch.setattr("agent_coord.client.tw.cli._sitting", lambda: "tw-1631-rec-full")
        monkeypatch.setattr("agent_coord.client.tokens.resolve_desk_owner", lambda _x: "tw-1631-rec-full")
        assert main(["--full", sys.executable, "-c", BIG]) == 0
        link.drain()
    finally:
        link.close()
    full = _exit_record(hops)
    assert full["capped"] is False
    assert full["cap_bytes"] == 0


def test_record_clean_keeps_valid_cap_facts_and_drops_bad_ones() -> None:
    base = tw_record.build(
        watch_id="w1", command="pytest", start_ms=1_800_000_000_000, end_ms=1_800_000_001_000,
        exit_code=0, cause=None, card=None, pr=None, bytes_in=1, bytes_out=2, desk="d",
        session=None, parent_watch_id=None, version="0.9.4",
    )
    assert "capped" not in base and tw_record.clean(base) == base
    good = tw_record.build(
        watch_id="w1", command="pytest", start_ms=1_800_000_000_000, end_ms=1_800_000_001_000,
        exit_code=0, cause=None, card=None, pr=None, bytes_in=1, bytes_out=2, desk="d",
        session=None, parent_watch_id=None, version="0.9.4", capped=True, shown_bytes=1, cap_bytes=16384,
    )
    assert good["capped"] is True and tw_record.clean(good) == good
    bad = dict(good, shown_bytes="many")
    cleaned = tw_record.clean(bad)
    assert cleaned == base
    not_bool = dict(good, capped=1)
    assert tw_record.clean(not_bool) == base
