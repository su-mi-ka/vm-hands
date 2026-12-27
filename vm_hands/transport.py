"""How the host reaches the agent: wsl.exe, docker exec, or a local python (native).

Every command is an argv list; nothing goes through a shell. For wsl and docker the
agent file is copied into the VM once (its name carries a hash of its contents).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys

from .config import Config

AGENT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent.py")


def _agent_hash() -> str:
    with open(AGENT_FILE, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:12]


class Transport:
    def __init__(self, config: Config):
        self.config = config
        self._staged = False

    def prefix(self) -> list[str]:
        """The argv that runs a program inside the VM (empty for native)."""
        c = self.config
        if c.transport == "wsl":
            head = ["wsl.exe", "-d", str(c.target)]
            if c.user:
                head += ["-u", c.user]
            return head + ["--"]
        if c.transport == "docker":
            head = ["docker", "exec", "-i"]
            if c.user:
                head += ["-u", c.user]
            return head + [str(c.target)]
        return []

    def agent_path(self) -> str:
        if self.config.transport == "native":
            return AGENT_FILE
        return f"/tmp/vm-hands-agent-{_agent_hash()}.py"

    def argv(self, agent_args: list[str]) -> list[str]:
        python = "python3" if self.config.transport != "native" else (sys.executable or "python3")
        return [*self.prefix(), python, self.agent_path(), *[str(a) for a in agent_args]]

    def stage(self, timeout: float = 60) -> None:
        """Copy the agent file into the VM when it is not there yet."""
        if self._staged or self.config.transport == "native":
            return
        path = self.agent_path()
        probe = subprocess.run([*self.prefix(), "test", "-f", path], capture_output=True, timeout=timeout)
        if probe.returncode != 0:
            with open(AGENT_FILE, "rb") as f:
                source = f.read()
            copy = subprocess.run([*self.prefix(), "tee", path], input=source, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.PIPE, timeout=timeout)
            if copy.returncode != 0:
                raise RuntimeError("could not copy the agent into the VM: "
                                   + (copy.stderr or b"").decode("utf-8", "replace").strip()[:300])
        self._staged = True

    def run(self, request: dict, timeout: float = 120) -> dict:
        req = dict(request)
        req["config"] = self.config.to_agent()
        limit = float(timeout) + 30
        try:
            self.stage()
            r = subprocess.run(self.argv([]), input=(json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"),
                               capture_output=True, timeout=limit)
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"the agent did not answer within {limit:g} s"}
        except (OSError, RuntimeError) as e:
            return {"ok": False, "error": f"could not start the agent: {e}"}
        out = r.stdout.decode("utf-8", "replace") if isinstance(r.stdout, bytes) else (r.stdout or "")
        for line in reversed(out.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    return json.loads(line)
                except ValueError:
                    break
        err = r.stderr.decode("utf-8", "replace") if isinstance(r.stderr, bytes) else (r.stderr or "")
        return {"ok": False, "error": f"no result from the agent (exit {r.returncode}): {err.strip()[-500:]}"}

    def open_live(self):
        self.stage()
        return subprocess.Popen(self.argv(["--live", json.dumps(self.config.to_agent())]), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def make_transport(config: Config) -> Transport:
    return Transport(config)
