# -*- coding: utf-8 -*-
"""mill-wake-check: one compact read of what a webhook wake left for this desk.

Runs inside `mill connect DESK -- ...`, so it uses that connect's session.
It reads `mill inbox --full` (unread letters, every field) and every page of
`mill todo --mine` (this desk's cards).

Card 1614: by default it marks the clear FYI letters handled (`mill mark`)
and, when nothing actionable is left, ends the wake lease itself
(`mill wake-done --note "no-op"`, with --lease when MILL_LEASE is 12 hex).
A clear FYI is one of:
  - the body opens with the word FYI (any case, after an optional "From:" or
    "role," prefix), e.g. "FYI the-mill 0.8.25rc1 ..." or "fyi rco 0.3.2: ...";
  - with --desk DESK, this desk got the letter only as a room copy
    (DESK is in the letter's "copied" list: it reached this desk with no ring).
A letter with --receipt (mail_tos receipt 1) is never auto-marked unless its
body opens with FYI: a required receipt can carry a request.
Every other unread letter stays unread and is listed as actionable.

Output is one JSON line:
  nothing left:  {"noop": true, "unread": 0, "cards": 0, "marked_fyi": [ids],
                  "wake_done": true}
  still waiting: {"noop": false, "unread": N, "mail": [ids], "cards": M,
                  "todo": [ids], "marked_fyi": [ids], "holds": [names]}
"marked_fyi" is present only when a letter was marked (or, with --dry-run,
would be). --keep-fyi marks nothing. --close-noop is kept for older prompts
and does nothing extra, because closing a no-op lease is now the default.
--dry-run prints what the run would mark and whether it would run wake-done,
and changes nothing.
Exit 0 on success, 1 when a mill read, a mark, or the wake-done fails. A
failed read never marks or ends the lease. When the lease cannot be ended,
the run exits 1 so the desk ends it with its own mill wake-done.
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
INBOX_LIMIT = 1000
# "FYI ...", "fyi: ...", "[FYI] ...", "From: release FYI ...", "release, fyi ...".
FYI_RE = re.compile(
    r"^\s*(?:from:\s*[\w.-]+\s*[:,]?\s*|[\w.-]+\s*[:,]\s*)?(?:\[|\()?fyi\b",
    re.IGNORECASE,
)

Runner = Callable[[list[str]], "tuple[int, str, str]"]


def run_mill(args: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(["mill", "--json", *args], capture_output=True, text=True, encoding="utf-8")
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


def _reply(code: int, out: str, err: str, what: str) -> tuple[dict[str, Any] | None, str]:
    rows = _json_objects(out)
    row = rows[-1] if rows else None
    if code != 0 or row is None or row.get("ok") is False:
        why = (row or {}).get("error") or (row or {}).get("refusal") or (row or {}).get("next") \
            or err.strip() or out.strip()
        return None, "%s failed: %s" % (what, str(why)[:200])
    return row, ""


def read_inbox(run: Runner) -> tuple[list[dict[str, Any]], str]:
    """Unread letters with every field (mail_tos, copied), deduplicated by id."""
    code, out, err = run(["inbox", "--full", "--limit", str(INBOX_LIMIT)])
    row, why = _reply(code, out, err, "mill inbox --full")
    if row is None:
        return [], why
    result = row.get("result")
    items: list[Any] = []
    if isinstance(result, dict):
        for group in result.get("groups") or []:
            if isinstance(group, dict):
                items.extend(group.get("items") or [])
        items.extend(result.get("items") or [])
    elif isinstance(result, list):
        items.extend(result)
    rows: list[dict[str, Any]] = []
    seen: set[Any] = set()
    for item in items:
        if not isinstance(item, dict) or item.get("id") is None or item.get("id") in seen:
            continue
        seen.add(item.get("id"))
        rows.append(item)
    return rows, ""


def read_pages(run: Runner, args: list[str]) -> tuple[list[Any], str]:
    """Every page of a paged mill read. Returns (results per page, error)."""
    results: list[Any] = []
    page = 1
    for _ in range(MAX_PAGES):
        code, out, err = run([*args, "--page", str(page)])
        row, why = _reply(code, out, err, " ".join(["mill", *args]))
        if row is None:
            return results, why
        results.append(row.get("result"))
        info = row.get("page") or {}
        total = info.get("of") if isinstance(info, dict) else None
        if not isinstance(total, int) or page >= total:
            break
        page += 1
    return results, ""


def card_rows(results: list[Any]) -> list[Any]:
    rows: list[Any] = []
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


def _receipt_required(item: dict[str, Any]) -> bool:
    for to in item.get("mail_tos") or []:
        if isinstance(to, dict) and int(to.get("receipt") or 0) == 1:
            return True
    return int(item.get("receipt") or 0) == 1 if str(item.get("receipt") or "0").isdigit() else False


def fyi_reason(item: dict[str, Any], desk: str) -> str:
    """Why this unread letter is a clear FYI ("" when it is not)."""
    body = str(item.get("body") or "")
    if FYI_RE.match(body):
        return "fyi-word"
    if _receipt_required(item):
        return ""
    copied = item.get("copied") or []
    if desk and isinstance(copied, list) and desk in [str(d) for d in copied]:
        return "room-copy"
    return ""


def lease_args() -> list[str]:
    lease = str(os.environ.get("MILL_LEASE") or "").strip()
    return ["--lease", lease] if LEASE_RE.match(lease) else []


def check(
    run: Runner, *, dry_run: bool, desk: str, keep_fyi: bool = False
) -> tuple[int, dict[str, Any]]:
    letters, err = read_inbox(run)
    if err:
        return 1, {"ok": False, "error": err}
    mine, err = read_pages(run, ["todo", "--mine"])
    if err:
        return 1, {"ok": False, "error": err}
    fyi: list[Any] = []
    mail: list[Any] = []
    for item in letters:
        if not keep_fyi and fyi_reason(item, desk):
            fyi.append(item.get("id"))
        else:
            mail.append(item.get("id"))
    cards = card_rows(mine)
    out: dict[str, Any] = {}
    if fyi and not dry_run:
        code, mk_out, mk_err = run(["mark", *[str(i) for i in fyi]])
        row, why = _reply(code, mk_out, mk_err, "mill mark")
        if row is None:
            # Nothing was confirmed marked: the FYI letters are still unread.
            return 1, {"ok": False, "error": why, "unmarked_fyi": fyi[:LIST_CAP]}
    noop = not mail and not cards
    out.update({"noop": noop, "unread": len(mail), "cards": len(cards)})
    if mail:
        out["mail"] = mail[:LIST_CAP]
    if cards:
        out["todo"] = cards[:LIST_CAP]
    if len(mail) > LIST_CAP or len(cards) > LIST_CAP:
        out["more"] = "mill inbox; mill todo --mine"
    if fyi:
        out["marked_fyi"] = fyi[:LIST_CAP]
    held = hold_rows(run, desk)
    if held:
        out["holds"] = held[:LIST_CAP]
    if noop:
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
    elif dry_run:
        out["would_run"] = None
    return 0, out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mill-wake-check",
        description="One compact JSON line of this desk's unread mail and cards, for a webhook wake run "
        "inside mill connect DESK -- ... Marks clear FYI letters handled and ends the wake lease "
        "when nothing actionable is left.",
    )
    parser.add_argument("--close-noop", action="store_true",
                        help="kept for older prompts; a no-op lease is ended by default")
    parser.add_argument("--keep-fyi", action="store_true",
                        help="do not mark FYI letters; list them as unread")
    parser.add_argument("--dry-run", action="store_true",
                        help="change nothing; show the FYI letters it would mark and the wake-done it would run")
    parser.add_argument("--desk", default="",
                        help="this desk's name: also treats letters this desk got only as a room copy as FYI, "
                        "and lists holds this desk owns (holds never make a run actionable)")
    args = parser.parse_args(argv)
    code, out = check(run_mill, dry_run=args.dry_run, desk=args.desk, keep_fyi=args.keep_fyi)
    print(json.dumps(out, separators=(",", ":"), ensure_ascii=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
