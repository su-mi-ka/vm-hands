"""Fence setup for vm-hands.

The fence is written before the package. Imports of ``vm_hands`` happen inside the
test functions, so a missing module fails that test instead of the collection.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
for _p in (str(TESTS), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


@pytest.fixture(autouse=True)
def _no_vm_hands_env(monkeypatch):
    """Every test starts without VM_HANDS_* settings leaking in from the developer's shell."""
    for key in list(os.environ):
        if key.upper().startswith("VM_HANDS_"):
            monkeypatch.delenv(key, raising=False)
