"""Room read cursor reads and advances."""

from __future__ import annotations

from ..db import call


def read_cursor(cn, desk_id: int, tree_id: int) -> int:
    """Last id this desk read on this tree (tree_id = tree.name_id). 0 when unset."""
    rows = call(cn, "mill_read_cursor", [int(desk_id), int(tree_id)])
    return int((rows[0].get("last_id") if rows else 0) or 0)


def advance_read_cursor(cn, desk_id: int, tree_id: int, last_id: int) -> None:
    """Move the cursor forward, never back (#867: an SP, not an upsert)."""
    call(cn, "cmd_read_upto", [int(desk_id), int(tree_id), int(last_id)])
