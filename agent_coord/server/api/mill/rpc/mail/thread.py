# -*- coding: utf-8 -*-
"""mail-thread resolution, scoping, paging, and size guards."""
from __future__ import annotations

from typing import Any

from agent_coord.const import (
    CONST_DESK,
    CONST_MAIL,
    CONST_ROSTER,
)
from agent_coord.helpers.errors import CoordError
from agent_coord.helpers.ident import desk as desk_stem
from agent_coord.server.book import Book

import agent_coord.server.api.mill.rpc as _rpc
from ..rosters import _connect_roster, _live_dest_kind, _next, _stored
from .reply import _ends_read, _read_redact


def _mail_thread_resolve(c: Book, body: dict[str, Any]) -> tuple[int, bool]:
    """(mail id, by_name). mail id int, or TREE/room name -> root mail id on that forest."""
    from agent_coord.server.records import tree as rec_tree

    tree_raw = body.get("tree") or body.get("room") or ""
    mid_raw = body.get("mail_id") if body.get("mail_id") is not None else body.get("id")
    # Non-numeric mail_id also means room/TREE handle (CLI string path).
    if not tree_raw and mid_raw is not None and str(mid_raw).strip() and not str(mid_raw).strip().isdigit():
        tree_raw = str(mid_raw).strip()
    if tree_raw:
        name = _stored(str(tree_raw).strip())
        if len(name) > MAIL_ROOM_NAME_MAX:
            raise CoordError(
                f"mail-thread: no mail room named {name[:MAIL_ROOM_NAME_MAX]}"
            )
        nodes = rec_tree.select(c._cn, name) or []
        mail_nodes = [
            n
            for n in nodes
            if str(n.get("type") or "") == CONST_MAIL and int(n.get("id") or 0)
        ]
        if not mail_nodes:
            raise CoordError(f"mail-thread: no mail room named {name}")
        root = min(
            mail_nodes,
            key=lambda n: (int(n.get("lft") or 0), int(n.get("id") or 0)),
        )
        return int(root["id"]), True
    try:
        mid = int(mid_raw or 0)
    except (TypeError, ValueError) as e:
        raise CoordError("mail-thread: mail_id or TREE/room name required") from e
    if not mid:
        raise CoordError("mail-thread: mail_id or TREE/room name required")
    return mid, False

# mail-thread read scopes (#148, #155). branch is the default for a mail id
# and is narrowed by the per-desk cursor. full is the whole branch.
# A later branch read skips letters this desk sent (#222).
# a bare room name gives a summary; --after implies room (catch-up).
MAIL_THREAD_SCOPES = ("branch", "full", "subtree", "room", "summary")

MAIL_THREAD_SUMMARY_LATEST = 3

# Card 999: one mail-thread reply must fit the smallest client socket frame (the
# websockets default is 1 MiB; a bigger frame closes the whole sitting socket).
MAIL_THREAD_REPLY_BYTES = 900_000

# Card 999: a --room read that names room_page gets that page cut here, short.
MAIL_THREAD_PAGE = 50

# p_tree is VARCHAR(64). A longer room name must not reach MySQL (#208).
MAIL_ROOM_NAME_MAX = 64

def _branch_since(ordered: list[int], asked: int, last: int) -> list[int]:
    """Letters on this branch this desk has not been served (#190).

    A re-read of a letter already served returns that letter alone.
    Already-served ancestors are not printed again.
    """
    ids = [int(i) for i in ordered]
    newer = [i for i in ids if i > int(last or 0)]
    if newer:
        return newer
    if asked in ids:
        return [int(asked)]
    return [int(asked)] if asked else []

def _omit_own_sent(cn, pick: list[int], asked: int, desk: str) -> list[int]:
    """A later branch read skips letters this desk sent (#222).

    The asked letter stays, so a re-read of your own letter still returns it.
    The first read (cursor still 0) is unchanged and keeps the whole branch.
    """
    if not desk or not pick:
        return pick
    from agent_coord.server.records import mail as rec_mail

    rows = rec_mail.letters_by_id(cn, [int(i) for i in pick])
    kept: list[int] = []
    for i in pick:
        iid = int(i)
        if iid == int(asked):
            kept.append(iid)
            continue
        sender = str((rows.get(iid) or {}).get("desk") or "")
        if sender == desk:
            continue
        kept.append(iid)
    return kept or ([int(asked)] if asked else [])

def _mail_thread_scope(body: dict[str, Any], by_name: bool, after_id: int) -> str:
    raw = str(body.get("scope") or "").strip().lower()
    if raw == "all":
        raise CoordError("mail-thread: --all is not a flag; use --room")
    if raw and raw not in MAIL_THREAD_SCOPES:
        raise CoordError(
            "mail-thread: scope must be branch, full, subtree, room, or summary"
        )
    if raw:
        return raw
    if after_id:
        return "room"
    return "summary" if by_name else "branch"

def _mail_thread_pick(nodes: list[dict], mid: int, scope: str) -> list[int]:
    """Mail ids for one read scope, from room nodes {id, lft, rgt} in lft order."""
    if not nodes:
        return [mid]
    me = next((n for n in nodes if int(n["id"]) == mid), None)
    if me is None:
        return [int(n["id"]) for n in nodes]
    if scope == "room":
        return [int(n["id"]) for n in nodes]
    if scope == "branch":
        return [int(n["id"]) for n in nodes if n["lft"] <= me["lft"] and n["rgt"] >= me["rgt"]]
    if scope == "subtree":
        return [int(n["id"]) for n in nodes if me["lft"] <= n["lft"] <= me["rgt"]]
    # summary: root plus the latest few letters by id, oldest first
    root_id = int(nodes[0]["id"])
    rest = sorted(int(n["id"]) for n in nodes if int(n["id"]) != root_id)
    return [root_id] + rest[-MAIL_THREAD_SUMMARY_LATEST:]

def _mark_shown(c: Book, ids: list[int], desk: str) -> list[int]:
    """Stamp opened on this desk's unread rows among ids; return those ids, in order."""
    from agent_coord.server.records import opened as rec_opened
    from agent_coord.server.records.name import get as name_get

    want = [int(i) for i in ids if int(i or 0)]
    did = name_get(c._cn, desk, CONST_DESK) if desk and want else None
    if not did:
        return []
    marks = ",".join(["%s"] * len(want))
    cur = c._cn.cursor()
    try:
        cur.execute(
            "SELECT id FROM mail_to WHERE type = 'mail' AND desk_id = %s AND opened IS NULL"
            " AND id IN (" + marks + ")",
            (int(did), *want),
        )
        unread = {int(r[0]) for r in cur.fetchall()}
    finally:
        cur.close()
    done = [i for i in want if i in unread]
    for mid in done:
        rec_opened.insert(c._cn, mid, desk)
    if done:
        # Card 1451: the log follows mail_to. Each row this read stamped is one unread -> handled.
        try:
            from agent_coord.server import mail_activity as ma

            for mid in done:
                ma.emit_thread_read(c._cn, mail_id=mid, desk_id=int(did))
        except Exception:
            pass
    return done

def _mail_thread_room_page(body: dict[str, Any]) -> int:
    """room_page from the client: 0 = whole room (today's read), N >= 1 = page N."""
    raw = body.get("room_page")
    if raw is None or raw == "":
        return 0
    try:
        n = int(raw)
    except (TypeError, ValueError) as e:
        raise CoordError("mail-thread: room_page must be a page number") from e
    if n < 0:
        raise CoordError("mail-thread: room_page must be a page number")
    return n

def _mail_thread_cut_page(pick: list[int], page: int) -> tuple[list[int], dict[str, Any]]:
    """The letters of room page `page`: page 1 is the newest, kept oldest first (#295)."""
    total = len(pick)
    of = max(1, -(-total // MAIL_THREAD_PAGE))
    if page > of:
        raise CoordError(f"mail-thread --page {page}: {total} letter(s) make {of} page(s)")
    hi = total - (page - 1) * MAIL_THREAD_PAGE
    lo = max(0, hi - MAIL_THREAD_PAGE)
    return pick[lo:hi], {"n": page, "of": of, "size": MAIL_THREAD_PAGE, "letters": total}

def _mail_thread_size_guard(
    out: dict[str, Any], mid: int, root_id: int, by_name: bool, room_total: int
) -> None:
    """Refuse a reply over MAIL_THREAD_REPLY_BYTES, naming its size and the next command."""
    import json

    size = len(json.dumps(out, default=str).encode("utf-8"))
    if size <= MAIL_THREAD_REPLY_BYTES:
        return
    handle = str(out.get("tree") or root_id) if by_name else str(root_id)
    letters = len(out.get("chain") or [])
    raise CoordError(
        _next(
            f"mail-thread: this read is {size} bytes ({letters} of {room_total} letters), "
            f"over the {MAIL_THREAD_REPLY_BYTES} byte reply limit; read the room in pages "
            f"of {MAIL_THREAD_PAGE} short rows",
            f"mill mail-thread {handle} --room --page 1 (one letter whole: mill mail-thread <id>)",
        )
    )

@_ends_read
def _h_mail_thread(c: Book, body: dict[str, Any], project: str, owner: str | None) -> Any:
    """Read a room by mail id or TREE/room name. Lean MAIL rows only (no opened).

    Safe single-id fetch.
    Host lock: TREE name = room name handle for agents.
    Scopes (#148): mail id default = branch (the letter plus its parent chain);
    scope=subtree = the letter and every reply under it; scope=room =
    whole TREE; a bare room name = summary (root plus latest few, counts).
    --after <id> keeps catch-up: id > after, and with no scope it means room.
    Read access (#672, S-3): every seated desk reads every letter and room,
    named or opened by reply, participant or not. Nothing is private between
    desks in an office. A read adds no participant, delivers nothing to an inbox
    and wakes no one; a desk joins by replying (#149) or by mill add mail:ID.
    latest_id, room_letters, ids, and hints count the whole room (#206).
    """
    from agent_coord.server.records import mail as rec_mail

    if not owner:
        raise CoordError("mail-thread: owner required")
    mid, by_name = _mail_thread_resolve(c, body)
    rows = rec_mail.get(c._cn, mid)
    if not rows:
        raise CoordError(_next(f"mail-thread: no such mail {mid}", f"mill trail mail:{mid}"))

    after_raw = body.get("after", body.get("after_id", 0))
    if after_raw is None or after_raw == "":
        after_id = 0
    else:
        try:
            after_id = int(after_raw)
        except (TypeError, ValueError) as e:
            raise CoordError("mail-thread: after must be a mail id") from e
    if after_id < 0:
        raise CoordError("mail-thread: after must be a mail id")
    scope = _mail_thread_scope(body, by_name, after_id)

    self_bare = _stored(_stored(owner) or "")
    # One read of the room per request: crumbs, nodes and tree id all come from it.
    room = rec_mail.RoomRead(c._cn, mid)
    nodes = room.nodes
    root_id = int(nodes[0]["id"]) if nodes else mid
    # Read rule (#sec S-3, #672): collaboration by default. Every desk holding
    # minted access to this office (the Bearer desk; the wall refuses a caller
    # with none before this) reads every letter and room, named or opened by
    # reply, whole, at any trust level. A read adds no participant, lands nothing
    # in an inbox and wakes no one. Bodies are redacted when stored (S-6) and
    # again on this read (_read_redact), for letters stored before #504.

    all_ids = [int(n["id"]) for n in nodes] or [mid]
    if after_id and after_id not in set(all_ids):
        raise CoordError(
            f"mail-thread: after {after_id} not on same TREE/chain as mail {mid}"
        )
    pick_scope = "branch" if scope == "full" else scope
    pick = _rpc._mail_thread_pick(nodes, mid, pick_scope)
    branch_last = 0
    cursor_step: tuple[int, int, int] | None = None
    page_block: dict[str, Any] | None = None
    room_page = _mail_thread_room_page(body) if scope == "room" and not after_id else 0
    if room_page:
        # Card 999: cut the page here, so the reply is one page, not the whole room.
        pick, page_block = _mail_thread_cut_page(pick, room_page)
    elif after_id:
        pick = [i for i in pick if i > after_id]
    elif scope in ("branch", "full"):
        from agent_coord.server.records import name as rec_name

        did = rec_name.get(c._cn, self_bare, CONST_DESK) if self_bare else None
        # Cursor key is the room's tree (tree.name_id). Off-tree letter: no cursor.
        tree_nid = room.tree_id if did else None
        if did and tree_nid:
            last = rec_mail.read_cursor(c._cn, int(did), int(tree_nid))
            if scope == "branch":
                branch_last = int(last or 0)
                pick = _rpc._branch_since(pick, mid, last)
            tip = max([int(last), int(mid)] + [int(i) for i in pick])
            # Card 999: moved to after the size check, so a refused read skips no letters.
            cursor_step = (int(did), int(tree_nid), tip)
    # #672 S-3: every letter of the room is visible to every seated desk, so the
    # #191/#219 per-cast filter is gone; counts cover the whole room (#206).
    visible = list(all_ids)
    # A letter this desk sent is left out of a later branch read (#222).
    if scope == "branch" and branch_last > 0:
        pick = _omit_own_sent(c._cn, pick, mid, self_bare)
    out = rec_mail.public_mail_chain(c._cn, mid, ids=pick, room=room)
    for letter in out.get("chain") or []:
        if isinstance(letter, dict) and isinstance(letter.get("body"), str):
            letter["body"] = _read_redact(letter["body"])
    # Room-name summary is a list: 256-char bodies, no per-letter mail_tos (#154).
    # A paged room read is a list too: the client prints previews, so cut them here.
    if scope == "summary" or page_block is not None:
        for letter in out.get("chain") or []:
            if not isinstance(letter, dict):
                continue
            body, trunc = rec_mail.lean_body(str(letter.get("body") or ""))
            letter["body"] = body
            if trunc:
                letter["body_trunc"] = True
            letter.pop("mail_tos", None)
    if page_block is not None:
        out["room_page"] = page_block
    # Card 999: a reply over the socket frame limit is refused here, naming its size
    # and the next command, before any cursor moves or letter is marked.
    _mail_thread_size_guard(out, mid, root_id, by_name, len(all_ids))
    if cursor_step is not None:
        rec_mail.advance_read_cursor(c._cn, *cursor_step)
    # A4 MAIL Threads SoR: mark thread=1 when envelope carries TREE crumbs.
    if isinstance(out, dict) and out.get("tree"):
        out["thread"] = 1
    # Card 1224: a named room says who holds the turn, until when, the body version and its state.
    if nodes and out.get("tree"):
        from agent_coord.server import room_turn
        from agent_coord.server.records.tree import is_hidden_tree

        if not is_hidden_tree(str(out["tree"])):
            out["room"] = room_turn.status(c._cn, root_id, str(out["tree"]), mid)
            # A reply to the room body says which version it read: `answers v2` (now v4).
            letters = [x for x in out.get("chain") or [] if isinstance(x, dict)]
            stamps = rec_mail.read_stamps(c._cn, [int(x.get("id") or 0) for x in letters])
            now_v = out["room"]["body_version"]
            for x in letters:
                st = stamps.get(int(x.get("id") or 0))
                if st is not None and int(x.get("parent_id") or 0) == int(root_id):
                    x["answers"] = f"v{room_turn.body_version(c._cn, int(root_id), st)} (now v{now_v})"
    # latest_id = max this desk can see. Stable under --after and every scope.
    out["latest_id"] = max(visible) if visible else 0
    out["scope"] = scope
    # Card 843: a read that prints letters whole marks them handled for this desk,
    # the same stamp as mill mark (unread = mail_to.opened NULL, receipts too).
    # Short-row --room previews and a room summary print previews; they do not.
    whole = scope in ("branch", "full", "subtree") or (scope == "room" and after_id > 0)
    out["marked"] = _rpc._mark_shown(c, pick, self_bare) if whole else []
    total = len(visible)
    out["room_letters"] = total
    seen = set(visible)
    if scope != "room" and total > 1:
        handle = str(out.get("tree") or root_id) if by_name else str(root_id)
        if scope == "summary":
            out["hint"] = (
                f"summary: root + latest {len(pick) - 1} of {total} letters; "
                f"mill mail-thread {handle} --room for all, "
                "mill mail-thread <id> for one branch"
            )
        else:
            under = 0
            me = next((n for n in nodes if int(n["id"]) == mid), None)
            if me is not None:
                under = sum(
                    1
                    for n in nodes
                    if me["lft"] < n["lft"] <= me["rgt"] and int(n["id"]) in seen
                )
            if scope == "branch":
                out["replies_under"] = under
            more = []
            if scope == "branch" and under:
                more.append(f"--subtree for {under} replies under {mid}")
            if scope == "branch":
                more.append("--full for the whole branch")
            more.append(f"mill mail-thread {root_id} --room for all {total}")
            out["hint"] = f"{scope}: {len(out.get('chain') or [])} of {total} letters; " + "; ".join(more)
    return out
