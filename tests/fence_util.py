"""Shared fakes and helpers for the vm-hands fence (not collected: the name does not start with test_).

Fake interfaces the agent must accept (vm_hands.agent.run(request, x=..., marionette=..., ensure=...)):

FakeX (the X side: xdotool + screen grab)
    run(argv: list[str]) -> str|None   one xdotool command line, called once per argv list that
                                       vm_hands.actions.xdotool_plan() produced, in order. Raises on failure.
    screenshot() -> bytes              PNG bytes of the current screen.

FakeMarionette (an already connected Marionette client for the VM's Firefox)
    navigate(url)                      go to url
    back()                             history back
    current_url() -> str
    title() -> str
    execute(script) -> Any             run JavaScript, return its value
    text(css=None) -> str              innerText of the page (or of the first element matching css)
    has(kind, value) -> bool           kind is "text" | "css" | "url"; polled by wait_for
    focused_is_password() -> bool      True when the focused element is a password field
"""
from __future__ import annotations

import ast
import base64
import os
import struct
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "vm_hands"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def make_png(w: int = 2, h: int = 2) -> bytes:
    """A small valid PNG (red pixels)."""
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * w for _ in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (PNG_MAGIC + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def png_bytes_of(value) -> bytes:
    """The agent returns the screenshot as a file path or as base64 PNG (optionally a data: URL); read either."""
    if isinstance(value, (bytes, bytearray)):
        data = bytes(value)
    elif isinstance(value, str) and value and len(value) < 1024 and os.path.isfile(value):
        data = Path(value).read_bytes()
    elif isinstance(value, str) and value:
        s = value.split(",", 1)[1] if value.startswith("data:") else value
        data = base64.b64decode(s, validate=True)
    else:
        raise AssertionError(f"no screenshot in the result: {value!r:.80}")
    assert data.startswith(PNG_MAGIC), "screenshot is not a PNG"
    return data


class FakeX:
    """Records every xdotool argv; can fail on chosen commands; can run a hook on each call."""

    def __init__(self, fail=None, on_run=None, png=None):
        self.calls: list[list[str]] = []
        self.fail = fail
        self.on_run = on_run
        self.png = png or make_png()
        self.shots = 0

    def run(self, argv, *args, **kwargs):
        argv = list(argv)
        self.calls.append(argv)
        if self.on_run is not None:
            self.on_run(argv, len(self.calls))
        if self.fail is not None and self.fail(argv):
            raise RuntimeError("xdotool failed: " + " ".join(argv))
        return ""

    def screenshot(self, *args, **kwargs):
        self.shots += 1
        return self.png


class FakeMarionette:
    """A connected Marionette client stand-in. has_answers is consumed in order; the last answer repeats."""

    MAX_POLLS = 1000

    def __init__(self, password=False, has_answers=(True,), page_text="page words", js_value=None,
                 url="https://example.com/", title="Example"):
        self.calls: list[tuple] = []
        self.password = password
        self.has_answers = list(has_answers)
        self.page_text = page_text
        self.js_value = js_value
        self._url = url
        self._title = title
        self.polls = 0

    def navigate(self, url, *args, **kwargs):
        self.calls.append(("navigate", url))
        self._url = url

    def back(self, *args, **kwargs):
        self.calls.append(("back",))

    def current_url(self, *args, **kwargs):
        return self._url

    def title(self, *args, **kwargs):
        return self._title

    def execute(self, script, *args, **kwargs):
        self.calls.append(("execute", script))
        return self.js_value

    def text(self, css=None, *args, **kwargs):
        self.calls.append(("text", css))
        return self.page_text

    def has(self, kind, value, *args, **kwargs):
        self.polls += 1
        self.calls.append(("has", kind, value))
        if self.polls > self.MAX_POLLS:
            raise RuntimeError("wait_for polled without ever checking its timeout")
        if len(self.has_answers) > 1:
            return self.has_answers.pop(0)
        return self.has_answers[0]

    def focused_is_password(self, *args, **kwargs):
        self.calls.append(("focused_is_password",))
        return self.password

    def close(self, *args, **kwargs):
        self.calls.append(("close",))


def names_called(fake) -> list[str]:
    return [c[0] for c in fake.calls]


# ── source scanning ───────────────────────────────────────────────────────────
def parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def docstring_nodes(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def code_strings(tree: ast.AST) -> list[str]:
    """String constants in code, docstrings excluded."""
    skip = docstring_nodes(tree)
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip]


def imported_modules(tree: ast.AST) -> list[tuple[str, int]]:
    """(module name, relative level) for every import in the tree."""
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out += [(a.name, 0) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            out.append((n.module or "", n.level))
    return out


def package_sources() -> list[Path]:
    return sorted(PKG.rglob("*.py"))


def repo_files() -> list[Path]:
    """Files that belong to the repository (what would be committed): git's view, honouring .gitignore."""
    try:
        r = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-co", "--exclude-standard", "-z"],
                           capture_output=True, timeout=60)
        if r.returncode == 0:
            names = [n for n in r.stdout.decode("utf-8", "replace").split("\0") if n]
            return [ROOT / n for n in names if (ROOT / n).is_file()]
    except (OSError, subprocess.SubprocessError):
        pass
    skip_dirs = {".venv", ".git", "__pycache__", ".pytest_cache", "dist", "build"}
    out = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.endswith(".egg-info")]
        out += [Path(dirpath) / f for f in filenames if not f.endswith(".pyc")]
    return out


STDLIB = set(sys.stdlib_module_names)
