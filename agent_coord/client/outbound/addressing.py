"""Mail To: parse and addr_kind (pure; no DB)."""
from __future__ import annotations


from agent_coord.const import CONST_DESK, CONST_ROSTER


def parse_mail_to(raw: str, *, project_id: str = "") -> list[dict[str, str]]:
    """Parse send To: tokens. Comma = multi-To.

    To sets:
      *                      -> everyone on the letter project
      the-mill               -> that project mailbox when it is the letter project
      the-mill:builders      -> roster builders
      build-presence         -> desk (the server falls back to a live roster of that name)
    A bare human badge is not a To target. No hardcoded role names (0.7.0).
    """
    from agent_coord.helpers.errors import CoordError
    from agent_coord.helpers.ident import STABLE_HUMANS, slug

    s = (raw or "").strip()
    if not s:
        raise CoordError("send: To required")
    pid = slug(project_id) if (project_id or "").strip() else ""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for part in s.split(","):
        tok = part.strip()
        if not tok:
            continue
        if tok == "*":
            kind, dst = "star", "*"
        elif ":" in tok:
            left, right = tok.split(":", 1)
            slug(left)
            kind, dst = CONST_ROSTER, slug(right)
        else:
            bare = slug(tok)
            if bare in STABLE_HUMANS:
                raise CoordError(
                    f"send: To {bare!r} is a human badge, not a desk/role mailbox; "
                    "use a desk id (owner) or role"
                )
            if pid and bare == pid:
                kind, dst = CONST_ROSTER, bare
            else:
                kind, dst = "desk", bare
        if dst in seen:
            continue
        seen.add(dst)
        out.append({"kind": kind, "dst": dst})
    if not out:
        raise CoordError("send: To required")
    return out


def inbox_dst_boxes(
    project_id: str,
    desk: str,
    *,
    role: str = "",
    include_star: bool = False,
    include_product: bool = True,
) -> list[str]:
    """MAIL boxes: desk name + project + project:role + optional * everyone."""
    from agent_coord.helpers.ident import slug

    pid = slug(project_id) if (project_id or "").strip() else ""
    who = (desk or "").strip()
    boxes: set[str] = set()
    if who:
        boxes.add(who)
    role_s = (role or "").strip()
    if role_s:
        role_s = slug(role_s)
        boxes.add(role_s)
        if pid:
            boxes.add(f"{pid}:{role_s}")
    if include_star:
        boxes.add("*")
    if include_product and pid:
        boxes.add(pid)
    return sorted(boxes)


def mail_addr_kind(dst: str) -> str:
    from agent_coord.helpers.ident import STABLE_HUMANS
    from agent_coord.protocol.mail.constants import DEAD_LETTER_DST

    d = (dst or "").strip()
    if d == "*":
        return "star"
    if ":" in d:
        return CONST_ROSTER
    if d == DEAD_LETTER_DST:
        return "dead"
    if d in STABLE_HUMANS:
        return "human"
    return CONST_DESK
