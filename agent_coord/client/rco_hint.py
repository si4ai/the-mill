# -*- coding: utf-8 -*-
"""The rco overlap hint on `mill claim` (card 1446; rco side: card 1229).

A card that carries planned files (a line `Planned files:`, then comma
separated paths and `- path` lines up to a blank line, the convention
`rco merge-check --planned` already parses) gets, on its claim, what rco
says about the other claimed cards of the roster and the open PR branches
that plan or change the same files. The hook runs in the git checkout the
claim was typed in, with `rco` on PATH; any other place gets no hint.

It never blocks, fails or slows a claim: every error is swallowed, the work
runs on a worker thread with a deadline (MILL_RCO_HINT_S, default 10 s), and
the claim has already been made when it starts. The text rides the claim reply
as `rco_overlap_hint`. The wording of HINT_NOTE is a placeholder: the
user-facing text is Gardener's (card 1446).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

HINT_NOTE = (
    "rco overlap hint (placeholder wording, pending Gardener): other claimed cards and open "
    "branches that plan or change the same files. A hint only; your claim stands."
)
MAX_OTHERS = 30       # claimed cards of the roster read for their planned files
MAX_HINT_CHARS = 4000
_PLANNED = re.compile(r"(?im)^[ \t]*Planned files:")

Call = Callable[[dict], Any]


def has_planned(detail: object) -> bool:
    """True when the card text has a `Planned files:` line followed by at least one path."""
    text = str(detail or "")
    m = _PLANNED.search(text)
    if not m:
        return False
    rest = text[m.end():].split("\n\n", 1)[0]
    return any(part.strip(" \t-") for part in re.split(r"[,\n]", rest))


def _budget() -> float:
    try:
        return max(0.0, float(os.environ.get("MILL_RCO_HINT_S", "10")))
    except ValueError:
        return 10.0


def _card(call: Call, base: dict, project: str, need: str) -> dict | None:
    got = call({**base, "verb": "todo", "cmd": "todo", "project": project, "need": need})
    res = got.get("result") if isinstance(got, dict) else None
    row = res[0] if isinstance(res, list) and res else None
    return row if isinstance(row, dict) else None


def _others(call: Call, base: dict, project: str, need: str, stop: float) -> list[dict]:
    got = call({**base, "verb": "todo", "cmd": "todo", "project": project, "rosters": [project]})
    res = got.get("result") if isinstance(got, dict) else None
    rows = res.get("cards") if isinstance(res, dict) else res
    out: list[dict] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("status") != "claimed" or row.get("need_id") == need:
            continue
        if len(out) >= MAX_OTHERS or time.monotonic() > stop:
            break
        full = _card(call, base, project, str(row.get("need_id") or ""))
        if full and has_planned(full.get("detail")):
            out.append({"card": str(full.get("id") or full.get("need_id")), "detail": str(full["detail"])})
    return out


def _git(repo: Path, *args: str, timeout: float) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=timeout)
    return done.stdout.strip() if done.returncode == 0 else ""


def _branches(repo: Path, stop: float) -> list[str]:
    """Heads of the open pull requests that this checkout has, as origin/NAME; `gh` is optional."""
    if not shutil.which("gh"):
        return []
    left = max(1.0, stop - time.monotonic())
    done = subprocess.run(["gh", "pr", "list", "--state", "open", "--json", "headRefName", "--limit", "50"],
                          cwd=repo, capture_output=True, text=True, timeout=left)
    if done.returncode:
        return []
    names = [str(p.get("headRefName") or "") for p in json.loads(done.stdout or "[]")]
    return [f"origin/{n}" for n in names if n and _git(repo, "rev-parse", "--verify", "-q", f"origin/{n}", timeout=5)]


def _target(repo: Path) -> str:
    head = _git(repo, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD", timeout=5)
    return os.environ.get("MILL_RCO_ONTO") or head or "HEAD"


def hint(call: Call, base: dict, project: str, need: str, stop: float) -> str:
    """The hint text for a claimed card, or "" when there is nothing to say."""
    rco = shutil.which("rco")
    if not rco:
        return ""
    card = _card(call, base, project, need)
    if not card or not has_planned(card.get("detail")):
        return ""
    cwd = Path.cwd()
    top = _git(cwd, "rev-parse", "--show-toplevel", timeout=5)
    if not top:
        return ""
    repo = Path(top)
    others = _others(call, base, project, need, stop)
    onto = _target(repo)
    branches = _branches(repo, stop) or [onto]
    with tempfile.TemporaryDirectory(prefix="mill-rco-hint-") as tmp:
        plan = Path(tmp) / "card.txt"
        plan.write_text(str(card["detail"]), encoding="utf-8")
        peers = Path(tmp) / "others.json"
        peers.write_text(json.dumps({"schema": "rco.plans/1", "cards": others}), encoding="utf-8")
        name = str(card.get("id") or need)
        cmd = [rco, "merge-check", *branches, "--planned", str(plan), "--card", name,
               "--others", str(peers), "--onto", onto, "--format", "markdown"]
        done = subprocess.run(cmd, cwd=repo, capture_output=True, text=True,
                              timeout=max(1.0, stop - time.monotonic()))
    text = done.stdout.strip() if done.returncode == 0 else ""
    return text[:MAX_HINT_CHARS]


def attach(row: Any, args: Any, call: Call, body: dict) -> Any:
    """Add `rco_overlap_hint` to a successful claim reply. Returns row unchanged on any trouble."""
    try:
        if not isinstance(row, dict) or row.get("ok") is not True:
            return row
        if str(getattr(args, "cmd", "") or "") != "claim" or bool(getattr(args, "raw", False)):
            return row
        project, need = str(getattr(args, "project", "") or ""), str(getattr(args, "need", "") or "")
        if not project or not need or _budget() <= 0:
            return row
        base = {k: v for k, v in body.items() if k in ("owner", "sender_desk")}
        out: list[str] = []
        stop = time.monotonic() + _budget()

        def work() -> None:
            try:
                out.append(hint(call, base, project, need, stop))
            except Exception:  # a hint never fails or blocks a claim
                pass

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(_budget())
        text = out[0] if out else ""
        return dict(row, rco_overlap_hint=f"{HINT_NOTE}\n\n{text}") if text else row
    except Exception:
        return row
