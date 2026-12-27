"""Fence: vm_hands.control — the human-control lock (take / beat / give / held), injectable clock.

The lock file holds a JSON heartbeat {"since": t, "beat": t}. It is held while the last beat
is newer than HUMAN_STALE_SEC (5 s); an older beat counts as released.
"""
from __future__ import annotations

import json

import pytest

from fence_util import STDLIB, PKG, imported_modules, parse

T = 1000.0   # a clock far from the wall clock: the helpers must use the injected time


def _k():
    import vm_hands.control as control
    return control


def test_stale_seconds_is_five():
    """HUMAN_STALE_SEC = 5."""
    assert _k().HUMAN_STALE_SEC == 5


def test_take_writes_a_json_heartbeat(tmp_path):
    """take(path, now) writes {"since": now, "beat": now}."""
    p = tmp_path / "vm-hands-42.human"
    _k().take(str(p), T)
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["since"] == T and data["beat"] == T


def test_held_while_the_beat_is_fresh(tmp_path):
    """held: True while now - beat is within HUMAN_STALE_SEC."""
    k = _k()
    p = str(tmp_path / "h")
    k.take(p, T)
    assert k.held(p, T) is True
    assert k.held(p, T + k.HUMAN_STALE_SEC - 1) is True


def test_stale_lock_counts_as_released(tmp_path):
    """held: False once the beat is older than HUMAN_STALE_SEC."""
    k = _k()
    p = str(tmp_path / "h")
    k.take(p, T)
    assert k.held(p, T + k.HUMAN_STALE_SEC + 1) is False


def test_beat_refreshes_and_keeps_since(tmp_path):
    """beat(path, now) moves the beat forward and keeps since."""
    k = _k()
    p = tmp_path / "h"
    k.take(str(p), T)
    later = T + k.HUMAN_STALE_SEC - 1
    k.beat(str(p), later)
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["since"] == T and data["beat"] == later
    assert k.held(str(p), later + k.HUMAN_STALE_SEC - 1) is True


def test_give_releases_and_is_idempotent(tmp_path):
    """give(path) removes the lock; giving again is harmless."""
    k = _k()
    p = tmp_path / "h"
    k.take(str(p), T)
    k.give(str(p))
    assert not p.exists()
    assert k.held(str(p), T) is False
    k.give(str(p))


def test_missing_lock_is_not_held(tmp_path):
    """held: a missing file is not held."""
    assert _k().held(str(tmp_path / "nothing-here"), T) is False


def test_stale_parameter_is_respected(tmp_path):
    """held(path, now, stale=...) uses the given staleness."""
    k = _k()
    p = str(tmp_path / "h")
    k.take(p, T)
    wide = k.HUMAN_STALE_SEC * 3
    assert k.held(p, T + k.HUMAN_STALE_SEC + 1, stale=wide) is True
    assert k.held(p, T + wide + 1, stale=wide) is False


@pytest.mark.parametrize("now", [T, T * 1000, 5.0])
def test_helpers_use_the_injected_clock_only(tmp_path, now):
    """take/beat/held work from the given time alone (no wall clock)."""
    k = _k()
    p = str(tmp_path / "h")
    k.take(p, now)
    assert k.held(p, now) is True
    assert k.held(p, now + k.HUMAN_STALE_SEC + 1) is False


def test_control_is_stdlib_only():
    """control.py imports only the standard library (or package-relative modules)."""
    path = PKG / "control.py"
    assert path.is_file(), "vm_hands/control.py missing"
    for name, level in imported_modules(parse(path)):
        if level:
            continue
        top = name.split(".")[0]
        assert top in STDLIB or top == "vm_hands", f"control.py imports {name}"
