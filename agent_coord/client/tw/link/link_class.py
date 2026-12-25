"""Composed Link class combining lifecycle, reconcile, queue, serve, and event mixins."""

from __future__ import annotations

from .link_lifecycle import LinkLifecycle
from .peer_events import PeerEvents
from .peer_queue import PeerQueue
from .peer_serve import PeerServe
from .reconcile import Reconcile

# Card 1577: the longest a nonzero tw exit waits on the office for its error count.
ERRORS_WAIT_S = 2.0

# Card 1575: the sender's wait between tries of a row that did not go: doubles from the first to the max.
SEND_RETRY_FIRST_S = 0.25

SEND_RETRY_MAX_S = 5.0


class Link(LinkLifecycle, Reconcile, PeerQueue, PeerServe, PeerEvents):
    """Local tw-to-connect socket link."""
