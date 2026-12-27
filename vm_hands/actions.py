"""Host-side view of the GPT computer-use action handling.

The implementation lives in ``vm_hands.agent`` (which is copied alone into the VM);
this module re-exports the same objects so host and VM share one source of truth.
"""
from __future__ import annotations

from .agent import (ACTION_TYPES, BUTTON_MAP, KEY_MAP, MOUSE_TYPES, WAIT_SECONDS, SafetyCheckPending,
                    button_number, drag_points, normalize_actions, normalize_key, scroll_buttons, xdotool_plan)

__all__ = ["ACTION_TYPES", "BUTTON_MAP", "KEY_MAP", "MOUSE_TYPES", "WAIT_SECONDS", "SafetyCheckPending",
           "button_number", "drag_points", "normalize_actions", "normalize_key", "scroll_buttons", "xdotool_plan"]
