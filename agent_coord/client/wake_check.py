# -*- coding: utf-8 -*-
"""mill-wake-check: one compact read of what a webhook wake left for this desk.

Runs inside `mill connect DESK -- ...`, so it uses that connect's session.
It reads every page of `mill inbox` (unread letters) and of `mill todo --mine`
(this desk's cards) and prints one JSON line:

  nothing waiting: {"noop": true, "unread": 0, "cards": 0}
  something waiting: {"noop": false, "unread": N, "mail": [ids], "cards": M,
                      "todo": [ids], "holds": [names]}

With --close-noop, a run with nothing waiting ends the wake lease itself
(`mill wake-done --note "no-op"`, with --lease when MILL_LEASE is 12 hex).
--dry-run prints what --close-noop would do and changes nothing.
Exit 0 on success, 1 when a mill read or the wake-done fails.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Any, Callable

LEASE_RE = re.compile(r"^[0-9a-f]{12}$")
DONE_CARD = ("shipped", "done", "retired")
MAX_PAGES = 50
LIST_CAP = 20

Runner = Callable[[list[str]], "tuple[int, str, str]"]


def run_mill(args: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(["mill", *args], capture_output=True, text=True, encoding="utf-8")
    return proc.returncode, proc.stdout, proc.stderr


def _json_objects(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    if not out:
        try:
            row = json.loads(text)
        except ValueError:
            row = None
        if isinstance(row, dict):
            out.append(row)
    return out


def read_pages(run: Runner, args: list[str]) -> tuple[list[Any], str]:
    """Every page of a paged mill read. Returns (results per page, error)."""
    results: list[Any] = []
    page = 1
    for _ in range(MAX_PAGES):
        code, out, err = run([*args, "--page", str(page)])
        rows = _json_objects(out)
        row = rows[-1] if rows else None
        if code != 0 or row is None or row.get("ok") is False:
            why = (row or {}).get("error") or (row or {}).get("next") or err.strip() or out.strip()
            return results, "%s failed: %s" % (" ".join(["mill", *args]), str(why)[:200])
        results.append(row.get("result"))
        info = row.get("page") or {}
        total = info.get("of") if isinstance(info, dict) else None
        if not isinstance(total, int) or page >= total:
            break
        page += 1
    return results, ""


def mail_rows(results: list[Any]) -> list[Any]:
    rows: list[dict[str, Any]] = []
    seen: set[Any] = set()
    for result in results:
        items: list[Any] = []
        if isinstance(result, dict):
            for group in result.get("groups") or []:
                if isinstance(group, dict):
                    items.extend(group.get("items") or [])
            items.extend(result.get("items") or [])
        elif isinstance(result, list):
            items.extend(result)
        for item in items:
            if not isinstance(item, dict) or item.get("id") in seen:
                continue
            seen.add(item.get("id"))
            rows.append(item.get("id"))
    return rows


def card_rows(results: list[Any]) -> list[Any]:
    rows: list[dict[str, Any]] = []
    seen: set[Any] = set()
    for result in results:
        items = result if isinstance(result, list) else (result or {}).get("items") or []
        for item in items:
            if not isinstance(item, dict) or item.get("id") in seen:
                continue
            if str(item.get("status") or "") in DONE_CARD:
                continue
            seen.add(item.get("id"))
            rows.append(item.get("id"))
    return rows


def hold_rows(run: Runner, desk: str) -> list[str]:
    if not desk:
        return []
    code, out, _err = run(["hold"])
    rows = _json_objects(out)
    if code != 0 or not rows:
        return []
    result = rows[-1].get("result")
    holds = result.get("holds") if isinstance(result, dict) else result
    return [
        str(h.get("resource"))
        for h in holds or []
        if isinstance(h, dict) and str(h.get("owner") or "") == desk
    ]


def lease_args() -> list[str]:
    lease = str(os.environ.get("MILL_LEASE") or "").strip()
    return ["--lease", lease] if LEASE_RE.match(lease) else []


def check(run: Runner, *, close_noop: bool, dry_run: bool, desk: str) -> tuple[int, dict[str, Any]]:
    inbox, err = read_pages(run, ["inbox"])
    if err:
        return 1, {"ok": False, "error": err}
    mine, err = read_pages(run, ["todo", "--mine"])
    if err:
        return 1, {"ok": False, "error": err}
    mail = mail_rows(inbox)
    cards = card_rows(mine)
    noop = not mail and not cards
    out: dict[str, Any] = {"noop": noop, "unread": len(mail), "cards": len(cards)}
    if mail:
        out["mail"] = mail[:LIST_CAP]
    if cards:
        out["todo"] = cards[:LIST_CAP]
    if len(mail) > LIST_CAP or len(cards) > LIST_CAP:
        out["more"] = "mill inbox; mill todo --mine"
    held = hold_rows(run, desk)
    if held:
        out["holds"] = held[:LIST_CAP]
    if noop and close_noop:
        cmd = ["wake-done", *lease_args(), "--note", "no-op"]
        if dry_run:
            out["would_run"] = " ".join(["mill", *cmd])
            return 0, out
        code, wd_out, wd_err = run(cmd)
        rows = _json_objects(wd_out)
        ok = code == 0 and bool(rows) and rows[-1].get("ok") is not False
        out["wake_done"] = ok
        if not ok:
            out["error"] = (wd_err.strip() or wd_out.strip())[:200]
            return 1, out
    elif noop and dry_run:
        out["would_run"] = None
    return 0, out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mill-wake-check",
        description="One compact JSON line of this desk's unread mail and cards, for a webhook wake run "
        "inside mill connect DESK -- ...",
    )
    parser.add_argument("--close-noop", action="store_true",
                        help="when nothing waits, end the wake lease with mill wake-done --note no-op")
    parser.add_argument("--dry-run", action="store_true",
                        help="change nothing; with --close-noop show the wake-done it would run")
    parser.add_argument("--desk", default="",
                        help="also list holds this desk owns (holds never make a run actionable)")
    args = parser.parse_args(argv)
    code, out = check(run_mill, close_noop=args.close_noop, dry_run=args.dry_run, desk=args.desk)
    print(json.dumps(out, separators=(",", ":"), ensure_ascii=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
