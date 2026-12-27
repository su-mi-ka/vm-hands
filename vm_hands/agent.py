"""vm-hands agent: the part that runs INSIDE the VM (or container).

This file is copied alone into the VM and run there with ``python3``. It uses the
standard library only and imports nothing from the package. The host side
(``vm_hands.actions``, ``vm_hands.control``) re-exports the pure functions from
here, so there is exactly one implementation of the GPT computer-use action
handling.

Command lines:
  python3 agent.py                 read one JSON request on stdin, print one JSON result line
  python3 agent.py --live <json>   live mode for the viewer (frames on stdout, input on stdin)
  python3 agent.py --reaper <json> stop this display's own processes after idle_sec without use
"""
from __future__ import annotations

import base64
import json
import os
import queue
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

# ══ pure functions: parity with the OpenAI computer-use guide ═══════════════════

KEY_MAP = {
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
BUTTON_MAP = {"left": 1, "wheel": 2, "right": 3, "back": 8, "forward": 9}
WAIT_SECONDS = 2
ACTION_TYPES = ("click", "double_click", "drag", "move", "scroll", "keypress", "type", "wait", "screenshot")
MOUSE_TYPES = ("click", "double_click", "drag", "move", "scroll")


class SafetyCheckPending(Exception):
    """A computer_call still carries pending_safety_checks: a person has to approve it first."""


def normalize_key(key):
    """The guide's xdotool key map, matched on the upper-cased key; anything else passes through."""
    return KEY_MAP.get(str(key).upper(), key)


def button_number(name="left"):
    """left 1, wheel 2, right 3, back 8, forward 9; anything else is a ValueError."""
    if name not in BUTTON_MAP:
        raise ValueError(f"unknown mouse button: {name!r} (use one of {', '.join(BUTTON_MAP)})")
    return BUTTON_MAP[name]


def scroll_buttons(scroll_x, scroll_y):
    """Pixels to wheel clicks: y first (4 up / 5 down), then x (6 left / 7 right)."""
    buttons = []
    for delta, negative_button, positive_button in ((scroll_y, 4, 5), (scroll_x, 6, 7)):
        if not delta:
            continue
        button = negative_button if delta < 0 else positive_button
        clicks = max(1, abs(round(delta / 100)))
        buttons.extend([button] * clicks)
    return buttons


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def drag_points(path):
    """[x, y] pairs and {"x", "y"} objects (mixed allowed) to (x, y) tuples; at least two points."""
    if not isinstance(path, (list, tuple)) or len(path) < 2:
        raise ValueError("drag needs a path of at least two points")
    out = []
    for p in path:
        if isinstance(p, dict) and "x" in p and "y" in p:
            out.append((p["x"], p["y"]))
        elif isinstance(p, (list, tuple)) and len(p) == 2:
            out.append((p[0], p[1]))
        else:
            raise ValueError(f"drag point is neither [x, y] nor {{x, y}}: {p!r}")
    for x, y in out:
        if not (_is_number(x) and _is_number(y)):
            raise ValueError(f"drag point coordinates must be numbers: {(x, y)!r}")
    return out


def _check_action(action):
    if not isinstance(action, dict):
        raise ValueError(f"an action must be an object: {action!r}")
    t = action.get("type")
    if t not in ACTION_TYPES:
        raise ValueError(f"unknown action type: {t!r}")
    if t in ("click", "double_click", "move", "scroll"):
        for k in ("x", "y"):
            if not _is_number(action.get(k)):
                raise ValueError(f"{t} needs a number {k}")
    if t == "click":
        button_number(action.get("button", "left"))
    if t == "drag":
        drag_points(action.get("path"))
    if t == "keypress":
        keys = action.get("keys")
        if not isinstance(keys, (list, tuple)) or not keys:
            raise ValueError("keypress needs a non-empty keys list")
    if t == "type" and not isinstance(action.get("text"), str):
        raise ValueError("type needs text")
    if t in MOUSE_TYPES and action.get("keys") is not None and not isinstance(action.get("keys"), (list, tuple)):
        raise ValueError(f"{t}: keys must be a list of held modifier keys")
    return dict(action)


def normalize_actions(payload):
    """A list of actions, {"actions": [...]}, the old {"action": {...}} or a whole computer_call -> ordered list.

    A computer_call with non-empty pending_safety_checks raises SafetyCheckPending; any unknown type
    or missing field raises ValueError, so nothing runs from a batch that is not valid as a whole.
    """
    if isinstance(payload, dict):
        if payload.get("pending_safety_checks"):
            raise SafetyCheckPending("user approval required: the computer_call has pending safety checks")
        if isinstance(payload.get("actions"), list):
            items = payload["actions"]
        elif isinstance(payload.get("action"), dict):
            items = [payload["action"]]
        else:
            raise ValueError("expected actions, action or a computer_call")
    elif isinstance(payload, (list, tuple)):
        items = list(payload)
    else:
        raise ValueError("expected a list of actions")
    return [_check_action(a) for a in items]


def xdotool_plan(action):
    """The xdotool argv lists for one action, exactly as the guide's modifier-aware handler issues them."""
    a = dict(action)
    t = a.get("type")
    cmds = []

    def xdo(*args):
        cmds.append(["xdotool", *[str(v) for v in args]])

    body = []

    def bdo(*args):
        body.append(["xdotool", *[str(v) for v in args]])

    if t == "click":
        bdo("mousemove", a["x"], a["y"], "click", button_number(a.get("button", "left")))
    elif t == "double_click":
        bdo("mousemove", a["x"], a["y"], "click", "--repeat", 2, 1)
    elif t == "drag":
        pts = drag_points(a["path"])
        sx, sy = pts[0]
        bdo("mousemove", sx, sy, "mousedown", 1)
        for x, y in pts[1:]:
            bdo("mousemove", x, y)
        bdo("mouseup", 1)
    elif t == "move":
        bdo("mousemove", a["x"], a["y"])
    elif t == "scroll":
        buttons = scroll_buttons(a.get("scroll_x"), a.get("scroll_y"))
        bdo("mousemove", a["x"], a["y"])
        for b in buttons:
            bdo("click", b)
    elif t == "keypress":
        xdo("key", "+".join(str(normalize_key(k)) for k in a["keys"]))
        return cmds
    elif t == "type":
        xdo("type", "--delay", 0, "--", a["text"])
        return cmds
    elif t in ("wait", "screenshot"):
        return []
    else:
        raise ValueError(f"unknown action type: {t!r}")
    held = [normalize_key(k) for k in (a.get("keys") or [])]
    for k in held:
        xdo("keydown", k)
    cmds.extend(body)
    for k in reversed(held):
        xdo("keyup", k)
    return cmds


# ══ per-display state files ════════════════════════════════════════════════════

STATE_DIR = "/tmp" if os.name != "nt" else tempfile.gettempdir()
HUMAN_STALE_SEC = 5
LIVE_INTERVAL = 0.5
HUMAN_MESSAGE = "human in control: 人が操作中 (the agent waits until the person gives control back)"
MAX_OUTPUT = 64 * 1024


def _digits(display):
    d = re.sub(r"\D", "", str(display or ":99"))
    return d or "99"


def _state_file(display, suffix):
    return os.path.join(STATE_DIR, f"vm-hands-{_digits(display)}.{suffix}")


def human_path(display):
    return _state_file(display, "human")


def busy_path(display):
    return _state_file(display, "busy")


def _pids_path(display):
    return _state_file(display, "pids")


def _last_path(display):
    return _state_file(display, "last")


def _write_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


# ── the human-control lock (vm_hands.control re-exports these) ───────────────────

def take(path, now):
    """Take the lock: {"since": now, "beat": now}."""
    _write_json(path, {"since": now, "beat": now})


def beat(path, now):
    """Refresh the heartbeat, keeping since."""
    data = _read_json(path, {}) or {}
    since = data.get("since", now) if isinstance(data, dict) else now
    _write_json(path, {"since": since, "beat": now})


def give(path):
    """Release the lock; releasing twice is harmless."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def held(path, now, stale=HUMAN_STALE_SEC):
    """True while the last beat is no older than stale seconds."""
    data = _read_json(path)
    if not isinstance(data, dict):
        return False
    b = data.get("beat")
    if not _is_number(b):
        return False
    return now - b <= stale


# ── processes the agent itself started ────────────────────────────────────────

def record_pid(display, role, pid):
    pids = recorded_pids(display)
    pids[str(role)] = int(pid)
    _write_json(_pids_path(display), pids)


def recorded_pids(display):
    data = _read_json(_pids_path(display), {})
    return {str(k): int(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False  # never probe 0 or -1: those mean "the whole group" / "every process"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _signal(pid, sig):
    """Signal the process group the agent created for pid, or the process itself."""
    killpg = getattr(os, "killpg", None)
    if killpg is not None:
        try:
            killpg(pid, sig)
            return
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        os.kill(pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def stop_all(display):
    """Stop only the processes recorded for this display (never by name)."""
    term = getattr(signal, "SIGTERM", 15)
    kill = getattr(signal, "SIGKILL", 9)
    me = os.getpid()
    for role, pid in recorded_pids(display).items():
        if pid == me:
            continue
        if not _alive(pid):
            continue
        _signal(pid, term)
        for _ in range(30):
            if not _alive(pid):
                break
            time.sleep(0.1)
        else:
            _signal(pid, kill)
    try:
        os.remove(_pids_path(display))
    except FileNotFoundError:
        pass


def reap_once(config, now):
    """One idle check: idle_sec after the last run, stop this display's own processes."""
    display = (config or {}).get("display", ":99")
    idle = (config or {}).get("idle_sec", 900)
    if os.path.exists(busy_path(display)) or not recorded_pids(display):
        return False
    last = _read_json(_last_path(display))
    if not _is_number(last) or now - last < idle:
        return False
    stop_all(display)
    return True


# ══ the real X side, Marionette client and screen start (used when no fakes are given) ═

def _env_for(config):
    env = dict(os.environ)
    env["DISPLAY"] = (config or {}).get("display", ":99")
    env.pop("WAYLAND_DISPLAY", None)
    env["GDK_BACKEND"] = "x11"
    env["MOZ_ENABLE_WAYLAND"] = "0"
    return env


class RealX:
    def __init__(self, config):
        self.env = _env_for(config)

    def run(self, argv):
        r = subprocess.run(list(argv), env=self.env, capture_output=True, timeout=60)
        if r.returncode != 0:
            raise RuntimeError(f"{argv[1] if len(argv) > 1 else argv[0]} failed: "
                               f"{r.stderr.decode('utf-8', 'replace').strip()[:300]}")
        return r.stdout.decode("utf-8", "replace")

    def screenshot(self):
        r = subprocess.run(["import", "-window", "root", "png:-"], env=self.env, capture_output=True, timeout=60)
        if r.returncode != 0 or not r.stdout.startswith(b"\x89PNG"):
            raise RuntimeError("screen capture failed: " + r.stderr.decode("utf-8", "replace").strip()[:300])
        return r.stdout


class Marionette:
    """A small Marionette (Firefox remote protocol) client: length-prefixed JSON over TCP."""

    def __init__(self, port, host="127.0.0.1", timeout=60):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buf = b""
        self.seq = 0
        self._recv()
        self._cmd("WebDriver:NewSession", {"strictFileInteractability": True})

    def _recv(self):
        while b":" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("Marionette closed the connection")
            self.buf += chunk
        head, rest = self.buf.split(b":", 1)
        n = int(head)
        while len(rest) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("Marionette closed the connection")
            rest += chunk
        self.buf = rest[n:]
        return json.loads(rest[:n].decode("utf-8"))

    def _cmd(self, name, params=None):
        self.seq += 1
        data = json.dumps([0, self.seq, name, params or {}]).encode("utf-8")
        self.sock.sendall(str(len(data)).encode("ascii") + b":" + data)
        while True:
            msg = self._recv()
            if isinstance(msg, list) and len(msg) == 4 and msg[0] == 1 and msg[1] == self.seq:
                if msg[2]:
                    raise RuntimeError(f"{name}: {msg[2].get('message') or msg[2]}")
                res = msg[3]
                return res.get("value") if isinstance(res, dict) and "value" in res else res

    def navigate(self, url):
        self._cmd("WebDriver:Navigate", {"url": url})

    def back(self):
        self._cmd("WebDriver:Back")

    def current_url(self):
        return self._cmd("WebDriver:GetCurrentURL")

    def title(self):
        return self._cmd("WebDriver:GetTitle")

    def execute(self, script, args=None):
        return self._cmd("WebDriver:ExecuteScript", {"script": script, "args": list(args or [])})

    def text(self, css=None):
        value = self.execute("const e = arguments[0] ? document.querySelector(arguments[0]) : document.body;"
                             "return e ? e.innerText : null;", [css])
        if value is None:
            raise LookupError(f"no element matches {css!r}" if css else "the page has no body")
        return value

    def has(self, kind, value):
        if kind == "text":
            return bool(self.execute("return !!document.body && document.body.innerText.includes(arguments[0]);",
                                     [value]))
        if kind == "css":
            return bool(self.execute("return !!document.querySelector(arguments[0]);", [value]))
        if kind == "url":
            return value in (self.current_url() or "")
        raise ValueError(f"unknown wait_for kind: {kind}")

    def focused_is_password(self):
        return bool(self.execute(
            "let e = document.activeElement;"
            "while (e && e.shadowRoot && e.shadowRoot.activeElement) e = e.shadowRoot.activeElement;"
            "return !!e && e.tagName === 'INPUT' && (e.type || '').toLowerCase() === 'password';"))

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def _home():
    return os.path.expanduser("~")


def _profile_dir(config):
    return config.get("profile") or os.path.join(_home(), ".vm-hands", f"profile-{_digits(config.get('display'))}")


def _work_dir(config):
    return config.get("work") or os.path.join(_home(), "vm-hands-work")


def _port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=1):
            return True
    except OSError:
        return False


def _x_up(display):
    """True when an X server answers on this display (a socket file, or the abstract socket WSLg leaves us)."""
    family = getattr(socket, "AF_UNIX", None)
    if family is None:
        return False
    path = f"/tmp/.X11-unix/X{_digits(display)}"
    for addr in (path, "\0" + path):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as s:
                s.settimeout(1)
                s.connect(addr)
                return True
        except OSError:
            continue
    return False


def _start(display, role, argv, env):
    p = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    record_pid(display, role, p.pid)
    return p


def ensure(config, tool):
    """Start this display's own Xvfb, window manager, Firefox and idle reaper when they are not running."""
    if tool not in ("computer", "browser"):
        return
    display = config.get("display", ":99")
    env = _env_for(config)
    pids = recorded_pids(display)
    if not _x_up(display):
        size = str(config.get("size") or "1280x800")
        _start(display, "xvfb", ["Xvfb", display, "-screen", "0", f"{size}x24", "-nolisten", "tcp"], env)
        for _ in range(100):
            if _x_up(display):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError(f"Xvfb did not start on {display}")
    started = False
    if config.get("wm") and not _alive(pids.get("wm", 0)):
        _start(display, "wm", [str(config["wm"])], env)
        started = True
        time.sleep(1)
    port = int(config.get("marionette_port") or 2828)
    if not _port_open(port):
        prof = _profile_dir(config)
        os.makedirs(prof, exist_ok=True)
        with open(os.path.join(prof, "user.js"), "w", encoding="utf-8") as f:
            f.write(f'user_pref("marionette.port", {port});\n'
                    'user_pref("browser.shell.checkDefaultBrowser", false);\n'
                    'user_pref("browser.startup.homepage_override.mstone", "ignore");\n'
                    'user_pref("datareporting.policy.dataSubmissionEnabled", false);\n')
        _start(display, "firefox", [str(config.get("firefox") or "firefox"), "--marionette", "-no-remote",
                                    "-profile", prof], dict(env, MOZ_DISABLE_UPDATE_PROCESSING="1"))
        for _ in range(300):
            if _port_open(port):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError(f"Firefox did not open Marionette on port {port}")
        started = True
    if started:
        try:  # give the browser window the keyboard focus, so keypress / type reach it
            subprocess.run(["xdotool", "search", "--sync", "--onlyvisible", "--class", "firefox", "windowactivate"],
                           env=env, capture_output=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
    if not _alive(recorded_pids(display).get("reaper", 0)):
        _start(display, "reaper", [sys.executable or "python3", os.path.abspath(__file__), "--reaper",
                                   json.dumps(config)], env)


# ══ run: one request ═════════════════════════════════════════════════════════════

def _result(ok, error=None, **extra):
    out = {"ok": bool(ok), "error": error}
    out.update(extra)
    return out


def _human(display, clock):
    return held(human_path(display), clock())


def _screenshot_b64(x):
    return base64.b64encode(x.screenshot()).decode("ascii")


def _split_held(plan):
    """(keydown argvs, body argvs, keyup argvs) of one action's plan."""
    i = 0
    while i < len(plan) and len(plan[i]) > 1 and plan[i][1] == "keydown":
        i += 1
    j = len(plan)
    while j > i and len(plan[j - 1]) > 1 and plan[j - 1][1] == "keyup":
        j -= 1
    return plan[:i], plan[i:j], plan[j:]


def _run_plan(x, plan):
    downs, body, ups = _split_held(plan)
    pressed = []
    error = None
    try:
        for argv in downs:
            x.run(argv)
            pressed.append(argv)
        for argv in body:
            x.run(argv)
    finally:
        for argv in reversed(pressed):
            up = ["xdotool", "keyup", argv[2]]
            try:
                x.run(up)
            except Exception as e:  # noqa: BLE001 - keep releasing the rest
                error = error or e
    if error is not None:
        raise error


def _computer(req, cfg, x, mn, clock, sleep):
    display = cfg.get("display", ":99")
    try:
        actions = normalize_actions(req.get("actions"))
        plans = [xdotool_plan(a) for a in actions]
    except SafetyCheckPending as e:
        return _result(False, str(e), done=0)
    except ValueError as e:
        return _result(False, f"invalid actions: {e}", done=0)
    if _human(display, clock):
        return _result(False, HUMAN_MESSAGE, done=0)
    done, error = 0, None
    try:
        _write_json(busy_path(display), clock())
        for action, plan in zip(actions, plans):
            if _human(display, clock):
                error = HUMAN_MESSAGE
                break
            if action["type"] == "type" and mn is not None:
                try:
                    is_password = mn.focused_is_password()
                except Exception:  # noqa: BLE001 - no browser focus to check
                    is_password = False
                if is_password:
                    error = "refused: the focused field is a password field (パスワードの欄には打ちません)"
                    break
            try:
                if action["type"] == "wait":
                    sleep(WAIT_SECONDS)
                elif plan:
                    _run_plan(x, plan)
            except Exception as e:  # noqa: BLE001
                error = f"step {done + 1} ({action['type']}) failed: {e}"
                break
            done += 1
    finally:
        try:
            os.remove(busy_path(display))
        except FileNotFoundError:
            pass
    shot = None
    try:
        shot = _screenshot_b64(x)
    except Exception as e:  # noqa: BLE001
        error = error or f"screenshot failed: {e}"
    return _result(error is None, error, done=done, screenshot=shot)


def _page(mn):
    out = {}
    for key, fn in (("url", "current_url"), ("title", "title")):
        try:
            out[key] = getattr(mn, fn)()
        except Exception:  # noqa: BLE001
            out[key] = None
    return out


def _browser(req, cfg, mn, clock, sleep):
    display = cfg.get("display", ":99")
    op = req.get("op")
    if op not in ("open", "back", "text", "js", "wait_for"):
        return _result(False, f"unknown browser op: {op!r} (open, back, text, js, wait_for)")
    if op == "open" and not req.get("url"):
        return _result(False, "open needs a url")
    if op == "js" and not req.get("script"):
        return _result(False, "js needs a script")
    if _human(display, clock):
        return _result(False, HUMAN_MESSAGE)
    try:
        _write_json(busy_path(display), clock())
        extra = {}
        if op == "open":
            mn.navigate(req["url"])
        elif op == "back":
            mn.back()
        elif op == "text":
            text = mn.text(req.get("css"))
            text = text if isinstance(text, str) else str(text or "")
            if len(text) > MAX_OUTPUT:
                extra["truncated"] = True
                text = text[:MAX_OUTPUT] + f"\n…[truncated {len(text) - MAX_OUTPUT} characters]"
            extra["text"] = text
        elif op == "js":
            extra["value"] = mn.execute(req["script"])
        elif op == "wait_for":
            kinds = [k for k in ("text", "css", "url") if req.get(k)]
            if len(kinds) != 1:
                return _result(False, "wait_for needs exactly one of text, css, url")
            kind = kinds[0]
            timeout = float(req.get("timeout") or 30)
            deadline = clock() + timeout
            while True:
                if mn.has(kind, req[kind]):
                    break
                if clock() >= deadline:
                    return _result(False, f"wait_for {kind} {req[kind]!r} timed out after {timeout:g} s",
                                   **_page(mn))
                sleep(0.25)
        return _result(True, None, **_page(mn), **extra)
    except Exception as e:  # noqa: BLE001
        return _result(False, f"browser {op} failed: {e}")
    finally:
        try:
            os.remove(busy_path(display))
        except FileNotFoundError:
            pass


def _clip(data):
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else (data or "")
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + f"\n…[truncated {len(text) - MAX_OUTPUT} characters]", True
    return text, False


def _shell(req, cfg, clock):
    display = cfg.get("display", ":99")
    cmd = req.get("cmd")
    if not isinstance(cmd, str) or not cmd.strip():
        return _result(False, "shell needs cmd")
    if _human(display, clock):
        return _result(False, HUMAN_MESSAGE)
    timeout = req.get("timeout") or cfg.get("shell_timeout") or 60
    work = _work_dir(cfg)
    try:
        os.makedirs(work, exist_ok=True)
    except OSError:
        pass
    try:
        _write_json(busy_path(display), clock())
        p = subprocess.Popen(["bash", "-lc", cmd], cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, start_new_session=True, env=_env_for(cfg))
        timed_out = False
        try:
            out, err = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill = getattr(signal, "SIGKILL", 9)
            try:
                os.killpg(os.getpgid(p.pid), kill)
            except (AttributeError, ProcessLookupError, PermissionError, OSError):
                try:
                    p.kill()
                except OSError:
                    pass
            out, err = p.communicate()
        stdout, cut1 = _clip(out)
        stderr, cut2 = _clip(err)
        extra = {"stdout": stdout, "stderr": stderr, "exit_code": p.returncode}
        if cut1 or cut2:
            extra["truncated"] = True
        if timed_out:
            return _result(False, f"timed out after {timeout} s; the process group was killed", **extra)
        rc = p.returncode
        return _result(rc == 0, None if rc == 0 else f"exit code {rc}", **extra)
    except Exception as e:  # noqa: BLE001
        return _result(False, f"shell failed: {e}", exit_code=None, stdout="", stderr="")
    finally:
        try:
            os.remove(busy_path(display))
        except FileNotFoundError:
            pass


def run(request, x=None, marionette=None, ensure=None, clock=time.time, sleep=time.sleep):
    """Handle one request and return a result dict with "ok" and "error". Never raises."""
    try:
        if not isinstance(request, dict):
            return _result(False, "the request must be an object")
        tool = request.get("tool")
        if tool not in ("computer", "browser", "shell"):
            return _result(False, f"unknown tool: {tool!r} (computer, browser, shell)")
        cfg = dict(request.get("config") or {})
        display = cfg.setdefault("display", ":99")
        try:
            _write_json(_last_path(display), clock())
        except OSError:
            pass
        starter = ensure if ensure is not None else globals()["ensure"]
        try:
            starter(cfg, tool)
        except Exception as e:  # noqa: BLE001
            return _result(False, f"could not start the screen: {e}", done=0)
        if tool == "shell":
            return _shell(request, cfg, clock)
        made = None
        if marionette is None:
            try:
                made = marionette = Marionette(int(cfg.get("marionette_port") or 2828))
            except Exception as e:  # noqa: BLE001
                if tool == "browser":
                    return _result(False, f"could not reach Firefox (Marionette): {e}")
                marionette = None
        try:
            if tool == "browser":
                return _browser(request, cfg, marionette, clock, sleep)
            return _computer(request, cfg, x if x is not None else RealX(cfg), marionette, clock, sleep)
        finally:
            if made is not None:
                made.close()
    except Exception as e:  # noqa: BLE001 - run never raises
        return _result(False, f"agent error: {e}")


# ══ live mode: the viewer's stream ═══════════════════════════════════════════════

def live_state(config):
    cfg = dict(config or {})
    cfg.setdefault("display", ":99")
    return {"config": cfg, "holding": False}


def _live_argv(ev):
    kind = ev.get("kind")
    if kind in ("move", "down", "up", "click", "wheel"):
        x, y = ev.get("x"), ev.get("y")
        if not (_is_number(x) and _is_number(y)):
            return None
        pos = ["mousemove", str(int(x)), str(int(y))]
        if kind == "move":
            return ["xdotool", *pos]
        if kind == "wheel":
            dy = ev.get("dy")
            if not _is_number(dy) or dy == 0:
                return None
            return ["xdotool", *pos, "click", "4" if dy < 0 else "5"]
        b = ev.get("button", 1)
        if b not in (1, 2, 3, 8, 9):
            return None
        verb = {"down": "mousedown", "up": "mouseup", "click": "click"}[kind]
        return ["xdotool", *pos, verb, str(b)]
    if kind == "key":
        keysym = ev.get("keysym")
        if not isinstance(keysym, str) or not keysym:
            return None
        return ["xdotool", "key", "--", keysym]
    if kind == "text":
        text = ev.get("text")
        if not isinstance(text, str) or not text:
            return None
        return ["xdotool", "type", "--delay", "0", "--", text]
    return None


def live_step(state, line, x, clock):
    """Handle one stdin line of live mode ("" is a tick) and return the new state."""
    st = dict(state)
    path = human_path(st["config"].get("display"))
    now = clock()
    try:
        ev = json.loads(line) if line and line.strip() else None
    except ValueError:
        ev = None
    if isinstance(ev, dict):
        if ev.get("take"):
            if st["holding"] or not held(path, now):
                take(path, now)
                st["holding"] = True
        elif ev.get("give"):
            if st["holding"]:
                give(path)
                st["holding"] = False
        elif st["holding"] and held(path, now):
            argv = _live_argv(ev)
            if argv is not None:
                try:
                    x.run(argv)
                except Exception:  # noqa: BLE001 - one lost input event is not fatal
                    pass
    if st["holding"]:
        beat(path, now)
    return st


def _encode_frame(data):
    return struct.pack(">I", len(data)) + data


def live_main(config):
    """Stream PNG frames (and small JSON status frames) to stdout; take input lines from stdin."""
    cfg = dict(config or {})
    cfg.setdefault("display", ":99")
    ensure(cfg, "computer")
    x = RealX(cfg)
    lines = queue.Queue()

    def reader():
        for raw in sys.stdin:
            lines.put(raw)
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    st = live_state(cfg)
    out = sys.stdout.buffer
    last_status = None
    try:
        while True:
            try:
                line = lines.get(timeout=LIVE_INTERVAL)
            except queue.Empty:
                line = ""
            if line is None:
                break
            st = live_step(st, line.rstrip("\n"), x, time.time)
            while not lines.empty():
                more = lines.get_nowait()
                if more is None:
                    lines.put(None)
                    break
                st = live_step(st, more.rstrip("\n"), x, time.time)
            status = {"holding": st["holding"], "human": held(human_path(cfg["display"]), time.time()),
                      "busy": os.path.exists(busy_path(cfg["display"]))}
            if status != last_status:
                out.write(_encode_frame(json.dumps(status).encode("utf-8")))
                last_status = status
            try:
                out.write(_encode_frame(x.screenshot()))
            except Exception:  # noqa: BLE001
                pass
            out.flush()
    except BrokenPipeError:
        pass
    finally:
        if st["holding"]:
            give(human_path(cfg["display"]))


def reaper_main(config):
    while True:
        time.sleep(30)
        if reap_once(config, time.time()) or not recorded_pids(config.get("display", ":99")):
            return


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) >= 2 and args[0] == "--live":
        live_main(json.loads(args[1]))
        return 0
    if len(args) >= 2 and args[0] == "--reaper":
        reaper_main(json.loads(args[1]))
        return 0
    try:
        request = json.loads(sys.stdin.read() or "{}")
    except ValueError as e:
        request = None
        result = _result(False, f"the request is not JSON: {e}")
    else:
        result = run(request)
    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
