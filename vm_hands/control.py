"""The human-control lock: a JSON heartbeat file {"since": t, "beat": t} per display.

It counts as held while the last beat is no older than HUMAN_STALE_SEC. The viewer
beats it every LIVE_INTERVAL while a person holds control; if the viewer goes away
the beat stops and the lock is released by itself after HUMAN_STALE_SEC.
The agent in the VM reads the same file, so the functions live in ``vm_hands.agent``.
"""
from __future__ import annotations

from .agent import HUMAN_STALE_SEC, beat, give, held, take

__all__ = ["HUMAN_STALE_SEC", "beat", "give", "held", "take"]
