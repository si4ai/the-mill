"""shadow-mode scoring with the bundled hc candidates mill_wake and mill_topics.

stage 1 of the rollout (shadow -> active -> default). The live wake path and
the live card/letter routing stay the decision makers. Shadow mode only
appends JSONL rows that put a candidate prediction beside the live decision,
so later offline review can compare them. Nothing here changes a return value,
and every public entry point swallows its own errors (fail-open).

modules:
- config.py:    on/off switch, model dir and log path (env over config.toml).
- artifact.py:  load and validate one bundled or external hc artifact version.
- scoring.py:   pure-python hash projection, logistic head, isotonic calibration,
                and profile bands, matching hybrid-classifier 0.2.1.
- telemetry.py: bounded JSONL shadow log (no item text, content hash only).
- dispatch.py:  bounded queue plus one daemon worker, off the request path.
- hooks.py:     the three call sites (wake outcome, letter ingest, card ingest).

hybrid-classifier is not imported and no judge is ever called.
"""
from __future__ import annotations

from agent_coord.server.hc_shadow.hooks import (
    observe_card,
    observe_letter,
    observe_wake,
    shadow_card_created,
    shadow_letter_sent,
    shadow_wake_outcome,
)

__all__ = [
    "observe_card",
    "observe_letter",
    "observe_wake",
    "shadow_card_created",
    "shadow_letter_sent",
    "shadow_wake_outcome",
]
