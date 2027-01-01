"""shadow call sites: wake outcome, letter ingest, card ingest.

each public shadow_* function is the one line added at a live call site. it
catches every exception, returns None, and never changes the caller's result.
the observe_* functions do the work and are also safe to call directly.

text fed to the models matches the training rows:
- mill_wake: letter text (letters only);
- mill_topics letters: letter text;
- mill_topics cards: need with hyphens replaced by spaces, newline, detail.

live decision recorded for comparison:
- wake: the post_desk outcome (sent, skipped, coalesced, ...) and wake reason;
- letter / card: the shipped card-976 phrase-tagger tags for the same text.
"""
from __future__ import annotations

from typing import Any

from agent_coord.server.hc_shadow import config as cfg
from agent_coord.server.hc_shadow import dispatch


def _enabled() -> cfg.ShadowConfig | None:
    conf = cfg.load_shadow_config()
    return conf if conf.enabled else None


def wake_text(frame: dict[str, Any] | None) -> str:
    f = frame or {}
    body = f.get("body")
    if isinstance(body, str) and body.strip():
        return body
    parts = [str(f.get(k) or "").strip() for k in ("hint", "detail")]
    return "\n".join(p for p in parts if p)


def card_text(need: str, detail: str) -> str:
    return (str(need or "").replace("-", " ") + "\n" + str(detail or "")).strip()


def _phrase_tags(text: str) -> dict[str, Any]:
    from agent_coord.server.concepts.matcher import default_tagger

    tags = default_tagger().top_tags([text])
    return {"phrase_tags": [str(t.get("function")) for t in tags]}


def observe_wake(
    desk: str,
    frame: dict[str, Any] | None,
    outcome: str,
    *,
    reason: str = "",
    hint_id: int | None = None,
) -> bool:
    """queue a mill_wake shadow row for a letter wake evaluation."""
    try:
        f = frame or {}
        if str(f.get("kind") or "") != "mail":
            return False
        if _enabled() is None:
            return False
        text = wake_text(f)
        if not text.strip():
            return False
        mid = f.get("id") or hint_id or 0
        return dispatch.submit(
            dispatch.ShadowJob(
                item_kind="wake",
                item_id=f"mail-{mid}",
                text=text,
                classifiers=("mill_wake",),
                live={"wake_outcome": str(outcome), "wake_reason": str(reason or "")},
                desk=str(desk or ""),
            )
        )
    except Exception:
        return False


def observe_letter(mail_id: int, text: str, *, reply: bool = False) -> bool:
    """queue mill_topics (and mill_wake) shadow rows for a new letter."""
    try:
        if not int(mail_id or 0) or not str(text or "").strip():
            return False
        if _enabled() is None:
            return False
        body = str(text)
        return dispatch.submit(
            dispatch.ShadowJob(
                item_kind="letter",
                item_id=f"mail-{int(mail_id)}",
                text=body,
                classifiers=("mill_topics", "mill_wake"),
                live={"reply": bool(reply)},
                live_fn=lambda: _phrase_tags(body),
            )
        )
    except Exception:
        return False


def observe_card(todo_id: int, need: str, detail: str) -> bool:
    """queue a mill_topics shadow row for a new card."""
    try:
        if not int(todo_id or 0):
            return False
        text = card_text(need, detail)
        if not text:
            return False
        if _enabled() is None:
            return False
        return dispatch.submit(
            dispatch.ShadowJob(
                item_kind="card",
                item_id=f"card-{int(todo_id)}",
                text=text,
                classifiers=("mill_topics",),
                live_fn=lambda: _phrase_tags(text),
            )
        )
    except Exception:
        return False


def shadow_wake_outcome(desk: str, frame: Any, outcome: str, reason: str = "", hint_id: Any = None) -> None:
    try:
        observe_wake(desk, frame if isinstance(frame, dict) else {}, outcome, reason=reason, hint_id=hint_id)
    except Exception:
        return None
    return None


def shadow_letter_sent(cn: Any, mail_id: Any, text: Any, reply: bool = False) -> None:
    """after the request transaction commits, queue letter shadow rows."""
    try:
        mid = int(mail_id or 0)
        body = str(text or "")
        is_reply = bool(reply)
        if _enabled() is None:
            return None
        from agent_coord.server.records.db import after_commit

        after_commit(cn, lambda: observe_letter(mid, body, reply=is_reply))
    except Exception:
        return None
    return None


def shadow_card_created(cn: Any, todo_id: Any, need: Any, detail: Any) -> None:
    """after the request transaction commits, queue a card shadow row."""
    try:
        tid = int(todo_id or 0)
        n, d = str(need or ""), str(detail or "")
        if _enabled() is None:
            return None
        from agent_coord.server.records.db import after_commit

        after_commit(cn, lambda: observe_card(tid, n, d))
    except Exception:
        return None
    return None
