"""Fence: vm_hands.actions — parity with the OpenAI computer-use guide (host side, pure functions).

The tables and the reference handler below are transcribed from the guide
"tools-computer-use-integration" (Python xdotool helpers normalize_xdotool_key,
normalize_xdotool_button, get_xdotool_scroll_buttons; the modifier-aware xdotool
handler with_modifiers + handle_computer_actions) and "tools-computer-use"
(the batched computer_call example). One deliberate difference decided by the
requester: key names are matched on the upper-cased key.
"""
from __future__ import annotations

import pytest

# ── the guide, transcribed ───────────────────────────────────────────────────
GUIDE_KEY_MAP = {
    "ENTER": "Return",
    "RETURN": "Return",
    "ESC": "Escape",
    "ESCAPE": "Escape",
    "TAB": "Tab",
    "SPACE": "space",
    "BACKSPACE": "BackSpace",
    "DELETE": "Delete",
    "DEL": "Delete",
    "HOME": "Home",
    "END": "End",
    "PAGEUP": "Page_Up",
    "PAGEDOWN": "Page_Down",
    "UP": "Up",
    "DOWN": "Down",
    "LEFT": "Left",
    "RIGHT": "Right",
    "ARROWUP": "Up",
    "ARROWDOWN": "Down",
    "ARROWLEFT": "Left",
    "ARROWRIGHT": "Right",
    "CTRL": "ctrl",
    "CONTROL": "ctrl",
    "SHIFT": "shift",
    "OPTION": "alt",
    "ALT": "alt",
    "META": "super",
    "CMD": "super",
    "COMMAND": "super",
}
GUIDE_BUTTON_MAP = {"left": 1, "wheel": 2, "right": 3, "back": 8, "forward": 9}


def guide_key(key):
    return GUIDE_KEY_MAP.get(str(key).upper(), key)


def guide_scroll_buttons(scroll_x, scroll_y):
    buttons = []
    for delta, negative_button, positive_button in ((scroll_y, 4, 5), (scroll_x, 6, 7)):
        if not delta:
            continue
        button = negative_button if delta < 0 else positive_button
        clicks = max(1, abs(round(delta / 100)))
        buttons.extend([button] * clicks)
    return buttons


def guide_points(path):
    out = []
    for p in path:
        if isinstance(p, dict):
            out.append((p["x"], p["y"]))
        else:
            out.append((p[0], p[1]))
    return out


def guide_commands(action):
    """The guide's modifier-aware xdotool handler with docker_exec replaced by a recorder (numbers as str)."""
    out = []

    def xdo(args):
        out.append(["xdotool", *[str(a) for a in args]])

    def with_modifiers(keys, callback):
        normalized = [guide_key(k) for k in (keys or [])]
        pressed = []
        try:
            for k in normalized:
                xdo(["keydown", k])
                pressed.append(k)
            callback()
        finally:
            for k in reversed(pressed):
                xdo(["keyup", k])

    t = action["type"]
    keys = action.get("keys")
    if t == "click":
        button = GUIDE_BUTTON_MAP[action.get("button", "left")]
        with_modifiers(keys, lambda: xdo(["mousemove", action["x"], action["y"], "click", button]))
    elif t == "double_click":
        with_modifiers(keys, lambda: xdo(["mousemove", action["x"], action["y"], "click", "--repeat", 2, 1]))
    elif t == "drag":
        path = guide_points(action["path"])

        def do_drag():
            sx, sy = path[0]
            xdo(["mousemove", sx, sy, "mousedown", 1])
            for x, y in path[1:]:
                xdo(["mousemove", x, y])
            xdo(["mouseup", 1])

        with_modifiers(keys, do_drag)
    elif t == "move":
        with_modifiers(keys, lambda: xdo(["mousemove", action["x"], action["y"]]))
    elif t == "scroll":
        buttons = guide_scroll_buttons(action.get("scroll_x"), action.get("scroll_y"))

        def do_scroll():
            xdo(["mousemove", action["x"], action["y"]])
            for b in buttons:
                xdo(["click", b])

        with_modifiers(keys, do_scroll)
    elif t == "keypress":
        xdo(["key", "+".join(guide_key(k) for k in action["keys"])])
    elif t == "type":
        xdo(["type", "--delay", 0, "--", action["text"]])
    elif t in ("wait", "screenshot"):
        pass
    else:
        raise ValueError(t)
    return out


def _a():
    import vm_hands.actions as actions
    return actions


# ── normalize_key ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("key, want", sorted(GUIDE_KEY_MAP.items()))
def test_normalize_key_guide_table(key, want):
    """normalize_key: every entry of the guide's xdotool key map."""
    assert _a().normalize_key(key) == want


@pytest.mark.parametrize("key, want", [("enter", "Return"), ("Esc", "Escape"), ("ctrl", "ctrl"), ("Cmd", "super"),
                                       ("arrowLeft", "Left"), ("pageDown", "Page_Down"), ("Return", "Return"),
                                       ("space", "space"), ("Option", "alt"), ("backspace", "BackSpace")])
def test_normalize_key_matches_upper_cased(key, want):
    """normalize_key: matching is done on the upper-cased key."""
    assert _a().normalize_key(key) == want


@pytest.mark.parametrize("key", ["a", "L", "F5", "slash", "/", "Insert", "INSERT", "PAGE_UP", "WIN", "SUPER",
                                 "CAPSLOCK", "KP_Enter", "あ"])
def test_normalize_key_passes_anything_else_unchanged(key):
    """normalize_key: keys outside the guide's map pass through unchanged (no extra entries)."""
    assert _a().normalize_key(key) == key


# ── button_number ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, number", sorted(GUIDE_BUTTON_MAP.items()))
def test_button_number_guide_table(name, number):
    """button_number: left 1, wheel 2, right 3, back 8, forward 9."""
    assert _a().button_number(name) == number


def test_button_number_defaults_to_left():
    """button_number: the default button is left (1)."""
    assert _a().button_number() == 1


@pytest.mark.parametrize("name", ["middle", "up", "", "primary"])
def test_button_number_rejects_unknown(name):
    """button_number: anything else raises ValueError."""
    with pytest.raises(ValueError):
        _a().button_number(name)


# ── scroll_buttons ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("sx, sy, want", [
    (0, 300, [5, 5, 5]),
    (0, -300, [4, 4, 4]),
    (200, 0, [7, 7]),
    (-200, 0, [6, 6]),
    (0, 30, [5]),
    (0, -30, [4]),
    (-49, 0, [6]),
    (100, 100, [5, 7]),
    (-100, -200, [4, 4, 6]),
    (0, 150, [5, 5]),
    (0, 250, [5, 5]),
    (0, 350, [5, 5, 5, 5]),
    (0, -250, [4, 4]),
    (0, 0, []),
    (None, None, []),
    (None, 100, [5]),
    (100, None, [7]),
])
def test_scroll_buttons_table(sx, sy, want):
    """scroll_buttons: y first (4 up / 5 down), then x (6 left / 7 right); clicks = max(1, |round(d/100)|)."""
    assert _a().scroll_buttons(sx, sy) == want


def test_scroll_buttons_matches_guide_over_a_sweep():
    """scroll_buttons: identical to the guide's get_xdotool_scroll_buttons across both axes and signs."""
    deltas = [d for d in range(-1050, 1051, 25)] + [-1, 1, 49, 51, -51, 99, 101, 149.5, 150.0, -0.5]
    a = _a()
    for dy in deltas:
        for dx in (0, None, 60, -260):
            assert a.scroll_buttons(dx, dy) == guide_scroll_buttons(dx, dy), (dx, dy)


# ── drag_points ──────────────────────────────────────────────────────────────
def test_drag_points_pairs():
    """drag_points: [x, y] pairs become (x, y) tuples."""
    assert _a().drag_points([[1, 2], [3, 4]]) == [(1, 2), (3, 4)]


def test_drag_points_objects_and_mixed():
    """drag_points: {"x":..,"y":..} objects and mixed forms are accepted, order kept."""
    got = _a().drag_points([{"x": 1, "y": 2}, [30, 40], {"x": 50, "y": 60}])
    assert got == [(1, 2), (30, 40), (50, 60)]
    assert all(isinstance(p, tuple) for p in got)


@pytest.mark.parametrize("path", [[], [[1, 2]], [{"x": 1, "y": 2}], None])
def test_drag_points_needs_two_points(path):
    """drag_points: fewer than 2 points raises ValueError."""
    with pytest.raises(ValueError):
        _a().drag_points(path)


@pytest.mark.parametrize("path", [[[1, 2], {"x": 3}], [[1, 2], "3,4"], [[1, 2], [3]]])
def test_drag_points_rejects_unreadable_points(path):
    """drag_points: a point that is neither a pair nor an {x, y} object raises ValueError."""
    with pytest.raises(ValueError):
        _a().drag_points(path)


# ── normalize_actions ────────────────────────────────────────────────────────
GUIDE_BATCH = {
    "type": "computer_call",
    "call_id": "call_002",
    "actions": [
        {"type": "click", "button": "left", "x": 405, "y": 157},
        {"type": "type", "text": "penguin"},
        {"type": "screenshot"},
    ],
    "pending_safety_checks": [],
    "status": "completed",
}


def _types(actions):
    return [a["type"] for a in actions]


def test_normalize_actions_list_form():
    """normalize_actions: a plain list of actions keeps its order."""
    got = _a().normalize_actions([{"type": "move", "x": 1, "y": 2}, {"type": "wait"}, {"type": "screenshot"}])
    assert _types(got) == ["move", "wait", "screenshot"]
    assert got[0]["x"] == 1 and got[0]["y"] == 2


def test_normalize_actions_actions_object_form():
    """normalize_actions: {"actions": [...]} is accepted."""
    got = _a().normalize_actions({"actions": [{"type": "keypress", "keys": ["ENTER"]}, {"type": "wait"}]})
    assert _types(got) == ["keypress", "wait"]


def test_normalize_actions_old_single_action_form():
    """normalize_actions: the old single form {"action": {...}} becomes a one-item list."""
    got = _a().normalize_actions({"action": {"type": "click", "x": 3, "y": 4}})
    assert _types(got) == ["click"] and got[0]["x"] == 3


def test_normalize_actions_computer_call_batch_in_order():
    """normalize_actions: a computer_call's ordered actions array (the guide's batch example) keeps its order."""
    got = _a().normalize_actions(GUIDE_BATCH)
    assert _types(got) == ["click", "type", "screenshot"]
    assert (got[0]["x"], got[0]["y"]) == (405, 157) and got[1]["text"] == "penguin"


def test_normalize_actions_computer_call_single_action():
    """normalize_actions: a computer_call carrying one "action" is accepted."""
    got = _a().normalize_actions({"type": "computer_call", "call_id": "c1", "action": {"type": "wait"},
                                  "pending_safety_checks": []})
    assert _types(got) == ["wait"]


def test_normalize_actions_pending_safety_checks_refused():
    """normalize_actions: non-empty pending_safety_checks raises SafetyCheckPending."""
    a = _a()
    assert issubclass(a.SafetyCheckPending, Exception)
    call = dict(GUIDE_BATCH, pending_safety_checks=[{"id": "sc_1", "code": "malicious_instructions",
                                                     "message": "check"}])
    with pytest.raises(a.SafetyCheckPending):
        a.normalize_actions(call)


@pytest.mark.parametrize("action", [{"type": "fly"}, {"type": "launch", "app": "xterm"}, {"type": "shell", "cmd": "ls"},
                                    {"x": 1, "y": 2}, {"type": ""}])
def test_normalize_actions_unknown_type_rejected(action):
    """normalize_actions: an unknown or missing action type raises ValueError."""
    with pytest.raises(ValueError):
        _a().normalize_actions([action])


@pytest.mark.parametrize("action", [
    {"type": "click", "y": 2}, {"type": "click", "x": 1},
    {"type": "double_click", "x": 1},
    {"type": "move", "y": 2},
    {"type": "scroll", "y": 2, "scroll_y": 100}, {"type": "scroll", "x": 1, "scroll_y": 100},
    {"type": "drag"},
    {"type": "keypress"},
    {"type": "type"},
])
def test_normalize_actions_missing_required_fields_rejected(action):
    """normalize_actions: missing required fields raise ValueError."""
    with pytest.raises(ValueError):
        _a().normalize_actions([action])


def test_normalize_actions_accepts_every_allowed_type():
    """normalize_actions: click, double_click, drag, move, scroll, keypress, type, wait, screenshot are allowed."""
    batch = [
        {"type": "click", "x": 1, "y": 2, "button": "left"},
        {"type": "double_click", "x": 1, "y": 2},
        {"type": "drag", "path": [[1, 2], [3, 4]]},
        {"type": "move", "x": 1, "y": 2},
        {"type": "scroll", "x": 1, "y": 2, "scroll_x": 0, "scroll_y": 100},
        {"type": "keypress", "keys": ["CTRL", "L"]},
        {"type": "type", "text": "hi"},
        {"type": "wait"},
        {"type": "screenshot"},
    ]
    assert _types(_a().normalize_actions(batch)) == [b["type"] for b in batch]


def test_unknown_button_is_rejected_before_running():
    """click with a button outside the guide's map raises ValueError (normalize or plan)."""
    a = _a()
    with pytest.raises(ValueError):
        for act in a.normalize_actions([{"type": "click", "x": 1, "y": 1, "button": "middle"}]):
            a.xdotool_plan(act)


# ── xdotool_plan ─────────────────────────────────────────────────────────────
PLAN_CASES = [
    {"type": "click", "x": 405, "y": 157, "button": "left"},
    {"type": "click", "x": 0, "y": 0},
    {"type": "click", "x": 10, "y": 20, "button": "right", "keys": ["SHIFT"]},
    {"type": "click", "x": 10, "y": 20, "button": "back"},
    {"type": "click", "x": 10, "y": 20, "button": "forward"},
    {"type": "click", "x": 10, "y": 20, "button": "wheel"},
    {"type": "double_click", "x": 5, "y": 6},
    {"type": "double_click", "x": 5, "y": 6, "keys": ["CTRL", "SHIFT"]},
    {"type": "drag", "path": [[1, 2], [3, 4]]},
    {"type": "drag", "path": [{"x": 1, "y": 2}, {"x": 30, "y": 40}, [50, 60]], "keys": ["ALT"]},
    {"type": "move", "x": 7, "y": 8},
    {"type": "move", "x": 7, "y": 8, "keys": ["META"]},
    {"type": "scroll", "x": 100, "y": 200, "scroll_x": 0, "scroll_y": 300},
    {"type": "scroll", "x": 100, "y": 200, "scroll_x": -150, "scroll_y": -250, "keys": ["CTRL"]},
    {"type": "scroll", "x": 1, "y": 1, "scroll_x": 0, "scroll_y": 0},
    {"type": "keypress", "keys": ["CTRL", "L"]},
    {"type": "keypress", "keys": ["ENTER"]},
    {"type": "keypress", "keys": ["ctrl", "shift", "t"]},
    {"type": "type", "text": "penguin"},
    {"type": "type", "text": "--not-an-option"},
    {"type": "wait"},
    {"type": "screenshot"},
]


@pytest.mark.parametrize("action", PLAN_CASES, ids=lambda a: a["type"] + ("+keys" if a.get("keys") else ""))
def test_xdotool_plan_matches_guide_handler(action):
    """xdotool_plan: the exact argv lists of the guide's modifier-aware xdotool handler."""
    assert _a().xdotool_plan(dict(action)) == guide_commands(action)


def test_xdotool_plan_literal_forms():
    """xdotool_plan: literal argv for click, double_click, drag, move, scroll, keypress, type."""
    p = _a().xdotool_plan
    assert p({"type": "click", "x": 10, "y": 20, "button": "right"}) == [
        ["xdotool", "mousemove", "10", "20", "click", "3"]]
    assert p({"type": "double_click", "x": 5, "y": 6}) == [
        ["xdotool", "mousemove", "5", "6", "click", "--repeat", "2", "1"]]
    assert p({"type": "drag", "path": [[1, 2], {"x": 3, "y": 4}, [5, 6]]}) == [
        ["xdotool", "mousemove", "1", "2", "mousedown", "1"],
        ["xdotool", "mousemove", "3", "4"],
        ["xdotool", "mousemove", "5", "6"],
        ["xdotool", "mouseup", "1"]]
    assert p({"type": "move", "x": 7, "y": 8}) == [["xdotool", "mousemove", "7", "8"]]
    assert p({"type": "scroll", "x": 100, "y": 200, "scroll_x": 0, "scroll_y": 300}) == [
        ["xdotool", "mousemove", "100", "200"], ["xdotool", "click", "5"], ["xdotool", "click", "5"],
        ["xdotool", "click", "5"]]
    assert p({"type": "keypress", "keys": ["CTRL", "L"]}) == [["xdotool", "key", "ctrl+L"]]
    assert p({"type": "type", "text": "hello world"}) == [["xdotool", "type", "--delay", "0", "--", "hello world"]]
    assert p({"type": "wait"}) == [] and p({"type": "screenshot"}) == []


@pytest.mark.parametrize("base", [
    {"type": "click", "x": 3, "y": 4, "button": "left"},
    {"type": "double_click", "x": 3, "y": 4},
    {"type": "drag", "path": [[1, 1], [2, 2]]},
    {"type": "move", "x": 3, "y": 4},
    {"type": "scroll", "x": 3, "y": 4, "scroll_x": 0, "scroll_y": 100},
], ids=lambda a: a["type"])
def test_mouse_action_keys_are_held_modifiers(base):
    """xdotool_plan: a mouse action's keys are held: keydown in order, the action, keyup in reverse order."""
    p = _a().xdotool_plan
    plain = p(dict(base))
    held = p(dict(base, keys=["SHIFT", "ctrl", "Alt"]))
    assert held[:3] == [["xdotool", "keydown", "shift"], ["xdotool", "keydown", "ctrl"], ["xdotool", "keydown", "alt"]]
    assert held[3:-3] == plain
    assert held[-3:] == [["xdotool", "keyup", "alt"], ["xdotool", "keyup", "ctrl"], ["xdotool", "keyup", "shift"]]


def test_keypress_keys_are_pressed_together_not_held():
    """xdotool_plan: keypress joins normalized keys with + in one xdotool key; no keydown/keyup."""
    plan = _a().xdotool_plan({"type": "keypress", "keys": ["CTRL", "SHIFT", "TAB"]})
    assert plan == [["xdotool", "key", "ctrl+shift+Tab"]]


def test_xdotool_plan_argv_are_lists_of_str_starting_with_xdotool():
    """xdotool_plan: every command is a list of str whose first item is "xdotool"."""
    p = _a().xdotool_plan
    for action in PLAN_CASES:
        for argv in p(dict(action)):
            assert isinstance(argv, list) and argv and argv[0] == "xdotool"
            assert all(isinstance(s, str) for s in argv), argv


def test_xdotool_plan_does_not_mutate_the_action():
    """xdotool_plan: the caller's action dict is left as it was."""
    action = {"type": "click", "x": 1, "y": 2, "keys": ["SHIFT"], "button": "right"}
    before = repr(action)
    _a().xdotool_plan(action)
    assert repr(action) == before


def test_wait_seconds_is_two():
    """WAIT_SECONDS: the guide sleeps 2 s for wait."""
    assert _a().WAIT_SECONDS == 2
