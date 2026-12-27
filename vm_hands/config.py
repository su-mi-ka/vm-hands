"""Settings: VM_HANDS_* environment variables or a TOML file (VM_HANDS_CONFIG or the path argument).

The environment wins over the file. Nothing is guessed: without VM_HANDS_TRANSPORT the
configuration is incomplete and load_config raises NotConfigured naming what to set.
"""
from __future__ import annotations

import dataclasses
import os
import re
import tomllib

DOCS = "see README.md (docs) for the settings"
TRANSPORTS = ("wsl", "docker", "native")
FIELDS = ("transport", "target", "user", "display", "size", "marionette_port", "firefox", "profile", "work", "wm",
          "idle_sec", "shell_timeout")


class NotConfigured(Exception):
    """A required setting is missing."""


@dataclasses.dataclass(frozen=True)
class Config:
    transport: str
    target: str | None = None
    user: str | None = None
    display: str = ":99"
    size: tuple[int, int] = (1280, 800)
    marionette_port: int = 2828
    firefox: str = "firefox"
    profile: str | None = None
    work: str | None = None
    wm: str | None = None
    idle_sec: int = 900
    shell_timeout: int = 60

    def size_text(self) -> str:
        return f"{self.size[0]}x{self.size[1]}"

    def to_agent(self) -> dict:
        """The settings the agent in the VM needs (sent with every request)."""
        out = {"display": self.display, "size": self.size_text(), "marionette_port": self.marionette_port,
               "firefox": self.firefox, "idle_sec": self.idle_sec, "shell_timeout": self.shell_timeout}
        for key in ("profile", "work", "wm"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        return out


def _env_name(field: str) -> str:
    return "VM_HANDS_" + field.upper()


def _name(field: str, from_file: bool) -> str:
    return f"{_env_name(field)} ({field} in the config file)" if from_file else _env_name(field)


def _int(field, value, lo, hi, from_file):
    try:
        if isinstance(value, bool):
            raise ValueError
        n = int(str(value).strip())
    except ValueError:
        raise ValueError(f"{_name(field, from_file)} must be a whole number, got {value!r}") from None
    if not lo <= n <= hi:
        raise ValueError(f"{_name(field, from_file)} must be between {lo} and {hi}, got {n}")
    return n


def _posix_abs(field, value, from_file):
    v = str(value)
    if not v.startswith("/"):
        raise ValueError(f"{_name(field, from_file)} must be an absolute path inside the VM (starting with /), "
                         f"got {v!r}")
    return v


def load_config(env: dict | None = None, path: str | None = None) -> Config:
    env = dict(os.environ if env is None else env)
    file_path = path or env.get("VM_HANDS_CONFIG")
    values: dict = {}
    origin: dict = {}
    if file_path:
        with open(file_path, "rb") as f:
            data = tomllib.load(f)
        for key in FIELDS:
            if key in data:
                values[key] = data[key]
                origin[key] = True
    for key in FIELDS:
        v = env.get(_env_name(key))
        if v is not None and str(v) != "":
            values[key] = v
            origin[key] = False

    def frm(k):
        return origin.get(k, False)

    transport = values.get("transport")
    if not transport:
        raise NotConfigured(f"VM_HANDS_TRANSPORT is not set (one of: {', '.join(TRANSPORTS)}); {DOCS}")
    transport = str(transport).strip().lower()
    if transport not in TRANSPORTS:
        raise ValueError(f"{_name('transport', frm('transport'))} must be one of {', '.join(TRANSPORTS)}, "
                         f"got {transport!r}")
    target = values.get("target") or None
    if transport in ("wsl", "docker") and not target:
        raise NotConfigured(f"VM_HANDS_TARGET is required for transport {transport} "
                            f"({'the WSL distribution' if transport == 'wsl' else 'the container'}); {DOCS}")
    out: dict = {"transport": transport, "target": str(target) if target else None}
    if values.get("user"):
        out["user"] = str(values["user"])
    if "display" in values:
        d = str(values["display"]).strip()
        if not re.fullmatch(r":\d+", d):
            raise ValueError(f"{_name('display', frm('display'))} must look like :99, got {d!r}")
        out["display"] = d
    if "size" in values:
        s = str(values["size"]).strip().lower()
        m = re.fullmatch(r"(\d+)x(\d+)", s)
        if not m or int(m.group(1)) < 1 or int(m.group(2)) < 1:
            raise ValueError(f"{_name('size', frm('size'))} must look like 1280x800, got {s!r}")
        out["size"] = (int(m.group(1)), int(m.group(2)))
    if "marionette_port" in values:
        out["marionette_port"] = _int("marionette_port", values["marionette_port"], 1024, 65535,
                                      frm("marionette_port"))
    if "idle_sec" in values:
        out["idle_sec"] = _int("idle_sec", values["idle_sec"], 60, 86400, frm("idle_sec"))
    if "shell_timeout" in values:
        out["shell_timeout"] = _int("shell_timeout", values["shell_timeout"], 1, 600, frm("shell_timeout"))
    if values.get("firefox"):
        out["firefox"] = str(values["firefox"])
    for key in ("profile", "work"):
        if values.get(key):
            out[key] = _posix_abs(key, values[key], frm(key))
    if values.get("wm"):
        out["wm"] = str(values["wm"])
    return Config(**out)
