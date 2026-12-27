"""Fence: vm_hands.viewer — pure helpers (frame framing, coordinate scaling, Tk event mapping) and the window's words.

Live frames: a 4-byte big-endian length, then the PNG bytes.
Input events sent to the agent's live mode (JSON lines):
  {"kind": "move", "x", "y"} | {"kind": "down"/"up"/"click", "x", "y", "button"} |
  {"kind": "wheel", "x", "y", "dy"} (dy < 0 = up, dy > 0 = down) | {"kind": "key", "keysym"} | {"kind": "text", "text"}
tk_event_to_input(kind, **fields): kind is "move" | "down" | "up" | "wheel" | "key"; fields as Tk gives them
(x, y, button, delta for MouseWheel or num 4/5 for X11 wheel buttons, keysym, char). x, y are passed through.
"""
from __future__ import annotations

import io
import struct

import pytest

from fence_util import PKG, STDLIB, imported_modules, make_png, parse


def _v():
    import vm_hands.viewer as viewer
    return viewer


class Trickle(io.RawIOBase):
    """A stream that hands out at most `step` bytes per read (like a pipe)."""

    def __init__(self, data: bytes, step: int = 1):
        self.data, self.pos, self.step = data, 0, step

    def readable(self):
        return True

    def read(self, n=-1):
        if n is None or n < 0:
            n = len(self.data) - self.pos
        n = min(n, self.step, len(self.data) - self.pos)
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def readinto(self, b):
        chunk = self.read(len(b))
        b[:len(chunk)] = chunk
        return len(chunk)


# ── framing ──────────────────────────────────────────────────────────────────
def test_encode_frame_is_length_prefixed_big_endian():
    """encode_frame: 4-byte big-endian length followed by the PNG bytes."""
    png = make_png(3, 2)
    assert _v().encode_frame(png) == struct.pack(">I", len(png)) + png


def test_read_frame_round_trip():
    """read_frame(encode_frame(png)) gives the PNG back."""
    v = _v()
    png = make_png(5, 4)
    assert v.read_frame(io.BytesIO(v.encode_frame(png))) == png


def test_read_frame_survives_partial_reads():
    """read_frame: assembles a frame delivered a byte at a time."""
    v = _v()
    png = make_png(7, 3)
    assert v.read_frame(Trickle(v.encode_frame(png), step=1)) == png


def test_read_frame_reads_consecutive_frames_then_eof():
    """read_frame: back-to-back frames come out in order; then EOF gives None."""
    v = _v()
    a, b = make_png(1, 1), make_png(2, 2)
    stream = Trickle(v.encode_frame(a) + v.encode_frame(b), step=3)
    assert v.read_frame(stream) == a
    assert v.read_frame(stream) == b
    assert v.read_frame(stream) is None


def test_read_frame_eof_at_start_is_none():
    """read_frame: an empty stream gives None."""
    assert _v().read_frame(io.BytesIO(b"")) is None


@pytest.mark.parametrize("cut", ["header", "body"])
def test_read_frame_eof_mid_frame_is_none(cut):
    """read_frame: a stream that ends inside the header or the body gives None."""
    v = _v()
    data = v.encode_frame(make_png(4, 4))
    data = data[:2] if cut == "header" else data[:-5]
    assert v.read_frame(Trickle(data, step=2)) is None


# ── coordinates ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("win, vm", [((640, 400), (1280, 800)), ((2560, 1600), (1280, 800)),
                                     ((1280, 800), (1280, 800)), ((320, 240), (1024, 768))])
def test_window_to_vm_corners_and_centre(win, vm):
    """window_to_vm: corners map to the VM corners, the centre to the centre, results are ints."""
    w2v = _v().window_to_vm
    (ww, wh), (vw, vh) = win, vm
    top_left = w2v(0, 0, ww, wh, vw, vh)
    bottom_right = w2v(ww - 1, wh - 1, ww, wh, vw, vh)
    centre = w2v(ww // 2, wh // 2, ww, wh, vw, vh)
    assert top_left == (0, 0)
    assert all(isinstance(c, int) for c in top_left + bottom_right + centre)
    tol_x, tol_y = max(1, vw // ww), max(1, vh // wh)
    assert vw - 1 - tol_x <= bottom_right[0] <= vw - 1 and vh - 1 - tol_y <= bottom_right[1] <= vh - 1
    assert abs(centre[0] - vw // 2) <= tol_x and abs(centre[1] - vh // 2) <= tol_y


def test_window_to_vm_identity_when_sizes_match():
    """window_to_vm: equal sizes map every point to itself."""
    w2v = _v().window_to_vm
    for x, y in ((0, 0), (17, 33), (640, 400), (1279, 799)):
        assert w2v(x, y, 1280, 800, 1280, 800) == (x, y)


def test_window_to_vm_clamps_outside_points():
    """window_to_vm: points outside the window are clamped into the VM screen."""
    w2v = _v().window_to_vm
    assert w2v(-10, -10, 640, 400, 1280, 800) == (0, 0)
    assert w2v(10_000, 10_000, 640, 400, 1280, 800) == (1279, 799)


# ── Tk events ────────────────────────────────────────────────────────────────
def _has(got, want):
    return all(got.get(k) == v for k, v in want.items())


def test_tk_motion_becomes_move():
    """tk_event_to_input: motion -> {"kind": "move", x, y}."""
    got = _v().tk_event_to_input("move", x=5, y=6)
    assert _has(got, {"kind": "move", "x": 5, "y": 6})


@pytest.mark.parametrize("button", [1, 2, 3])
@pytest.mark.parametrize("kind", ["down", "up"])
def test_tk_buttons_pass_through(kind, button):
    """tk_event_to_input: mouse buttons 1/2/3 press/release -> down/up with the same button."""
    got = _v().tk_event_to_input(kind, x=7, y=8, button=button)
    assert _has(got, {"kind": kind, "x": 7, "y": 8, "button": button})


@pytest.mark.parametrize("fields, sign", [({"delta": 120}, -1), ({"delta": -120}, 1), ({"num": 4}, -1),
                                          ({"num": 5}, 1)])
def test_tk_wheel_becomes_wheel_with_dy_sign(fields, sign):
    """tk_event_to_input: wheel up -> dy < 0, wheel down -> dy > 0 (Windows delta or X11 buttons 4/5)."""
    got = _v().tk_event_to_input("wheel", x=9, y=10, **fields)
    assert got["kind"] == "wheel" and _has(got, {"x": 9, "y": 10})
    assert got["dy"] * sign > 0


@pytest.mark.parametrize("keysym, char", [("Return", "\r"), ("BackSpace", "\x08"), ("Left", ""), ("F5", ""),
                                          ("Escape", "\x1b"), ("Tab", "\t")])
def test_tk_special_keys_pass_their_keysym(keysym, char):
    """tk_event_to_input: non-printing keys -> {"kind": "key", "keysym": <Tk keysym as X keysym>}."""
    got = _v().tk_event_to_input("key", keysym=keysym, char=char)
    assert _has(got, {"kind": "key", "keysym": keysym})


@pytest.mark.parametrize("keysym, char", [("a", "a"), ("A", "A"), ("space", " "), ("exclam", "!"), ("??", "あ")])
def test_tk_plain_characters_become_text(keysym, char):
    """tk_event_to_input: a printable character -> {"kind": "text", "text": char}."""
    got = _v().tk_event_to_input("key", keysym=keysym, char=char)
    assert _has(got, {"kind": "text", "text": char})


# ── the window's words and dependencies ──────────────────────────────────────
def test_viewer_shows_the_contract_labels():
    """viewer window: Take control / 操作を奪う, Give back / 返す, agent working / idle / human in control."""
    path = PKG / "viewer.py"
    assert path.is_file(), "vm_hands/viewer.py missing"
    text = path.read_text(encoding="utf-8")
    for label in ("Take control", "操作を奪う", "Give back", "返す", "agent working", "idle", "human in control"):
        assert label in text, label


def test_viewer_uses_only_the_standard_library():
    """viewer: tkinter and the stdlib only (no Pillow, no web framework)."""
    path = PKG / "viewer.py"
    assert path.is_file(), "vm_hands/viewer.py missing"
    for name, level in imported_modules(parse(path)):
        if level:
            continue
        top = name.split(".")[0]
        assert top in STDLIB or top == "vm_hands", f"viewer.py imports {name}"


def test_viewer_module_imports_without_a_display():
    """viewer: importing the module does not open a window (pure helpers are usable headless)."""
    v = _v()
    assert callable(v.encode_frame) and callable(v.read_frame) and callable(v.window_to_vm)
    assert callable(v.tk_event_to_input)
