"""The viewer window: watch the VM while the agent works, and take control when you want to.

Pure helpers at the top (framing, coordinates, Tk events) are usable without a display.
The window opens the agent's live mode through the transport:
  agent -> viewer: frames (4-byte big-endian length + bytes). PNG frames are the screen;
                   frames starting with "{" are a small JSON status {"holding", "human", "busy"}.
  viewer -> agent: JSON lines ({"take": true}, {"give": true} and input events).
"Take control" holds the human-control lock: the agent stops before its next step and
every tool answers "human in control" until you press "Give back" (or close the window;
the lock is released by itself a few seconds after the viewer goes away).
"""
from __future__ import annotations

import base64
import json
import queue
import struct
import threading
import time

LABEL_TAKE = "Take control / 操作を奪う"
LABEL_GIVE = "Give back / 返す"
STATUS_WORKING = "agent working"
STATUS_IDLE = "idle"
STATUS_HUMAN = "human in control"


# ── framing ────────────────────────────────────────────────────────────────────
def encode_frame(data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + data


def _read_exact(stream, n: int):
    buf = b""
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def read_frame(stream):
    """One frame from a stream (partial reads are joined); None at EOF or inside a cut frame."""
    head = _read_exact(stream, 4)
    if head is None:
        return None
    (n,) = struct.unpack(">I", head)
    if n == 0:
        return b""
    return _read_exact(stream, n)


# ── coordinates ────────────────────────────────────────────────────────────────
def window_to_vm(x, y, win_w, win_h, vm_w, vm_h):
    """A point in the window to a point on the VM screen (clamped, ints)."""
    x = min(max(int(x), 0), max(int(win_w) - 1, 0))
    y = min(max(int(y), 0), max(int(win_h) - 1, 0))
    vx = round(x * (vm_w - 1) / (win_w - 1)) if win_w > 1 else 0
    vy = round(y * (vm_h - 1) / (win_h - 1)) if win_h > 1 else 0
    return vx, vy


# ── Tk events ──────────────────────────────────────────────────────────────────
def tk_event_to_input(kind, **f):
    """A Tk event (as fields) to one live-mode input event."""
    if kind == "move":
        return {"kind": "move", "x": f.get("x"), "y": f.get("y")}
    if kind in ("down", "up"):
        return {"kind": kind, "x": f.get("x"), "y": f.get("y"), "button": f.get("button", 1)}
    if kind == "wheel":
        if f.get("delta"):
            dy = -1 if f["delta"] > 0 else 1
        else:
            dy = -1 if f.get("num") == 4 else 1
        return {"kind": "wheel", "x": f.get("x"), "y": f.get("y"), "dy": dy}
    if kind == "key":
        char = f.get("char") or ""
        if len(char) == 1 and char.isprintable():
            return {"kind": "text", "text": char}
        return {"kind": "key", "keysym": f.get("keysym")}
    raise ValueError(f"unknown Tk event kind: {kind}")


# ── the window ─────────────────────────────────────────────────────────────────
def run_viewer(config, transport, exit_after: float | None = None) -> int:
    import tkinter as tk

    proc = transport.open_live()
    frames: queue.Queue = queue.Queue()

    def reader():
        while True:
            data = read_frame(proc.stdout)
            if data is None:
                frames.put(None)
                return
            frames.put(data)

    threading.Thread(target=reader, daemon=True).start()

    vm_w, vm_h = config.size
    root = tk.Tk()
    root.title(f"vm-hands {config.display}")
    bar = tk.Frame(root)
    bar.pack(side="top", fill="x")
    status = tk.StringVar(value=STATUS_IDLE)
    state = {"holding": False, "image": None, "shown": (vm_w, vm_h), "closed": False}

    def send(obj):
        try:
            proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()
        except (OSError, ValueError):
            pass

    def take():
        send({"take": True})

    def give():
        send({"give": True})

    tk.Button(bar, text=LABEL_TAKE, command=take).pack(side="left")
    tk.Button(bar, text=LABEL_GIVE, command=give).pack(side="left")
    tk.Label(bar, textvariable=status).pack(side="left", padx=12)
    screen = tk.Label(root, bg="black", width=vm_w, height=vm_h)
    screen.pack(side="top")

    def vm_point(event):
        sw, sh = state["shown"]
        return window_to_vm(event.x, event.y, sw, sh, vm_w, vm_h)

    def forward(kind, event, **extra):
        if not state["holding"]:
            return
        fields = dict(extra)
        if kind != "key":
            fields["x"], fields["y"] = vm_point(event)
        send(tk_event_to_input(kind, **fields))

    screen.bind("<Motion>", lambda e: forward("move", e))
    screen.bind("<ButtonPress>", lambda e: forward("down", e, button=e.num) if e.num in (1, 2, 3) else
                forward("wheel", e, num=e.num) if e.num in (4, 5) else None)
    screen.bind("<ButtonRelease>", lambda e: forward("up", e, button=e.num) if e.num in (1, 2, 3) else None)
    screen.bind("<MouseWheel>", lambda e: forward("wheel", e, delta=e.delta))
    root.bind("<KeyPress>", lambda e: forward("key", e, keysym=e.keysym, char=e.char))

    def pump():
        latest = None
        while True:
            try:
                data = frames.get_nowait()
            except queue.Empty:
                break
            if data is None:
                status.set("the agent's live stream ended")
                break
            if data[:1] == b"{":
                try:
                    st = json.loads(data.decode("utf-8"))
                except ValueError:
                    continue
                state["holding"] = bool(st.get("holding"))
                status.set(STATUS_HUMAN if st.get("human") else STATUS_WORKING if st.get("busy") else STATUS_IDLE)
            elif data.startswith(b"\x89PNG"):
                latest = data
        if latest is not None:
            img = tk.PhotoImage(data=base64.b64encode(latest).decode("ascii"))
            state["image"] = img
            screen.configure(image=img, width=img.width(), height=img.height())
            state["shown"] = (img.width(), img.height())
        if not state["closed"]:
            root.after(100, pump)

    def close():
        state["closed"] = True
        if state["holding"]:
            give()
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.terminate()
        except OSError:
            pass
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    if exit_after:
        started = time.monotonic()

        def check_exit():
            if time.monotonic() - started >= exit_after:
                close()
            elif not state["closed"]:
                root.after(200, check_exit)

        root.after(200, check_exit)
    root.after(100, pump)
    root.mainloop()
    return 0
