"""Fence: vm_hands.transport — make_transport(config) -> Transport (argv / run / open_live).

argv is always a LIST (never a shell string). The fence replaces subprocess.run / Popen /
call / check_call / check_output on the subprocess module, so the transport must call them
through the module (subprocess.run(...)), not through names imported from it.
"""
from __future__ import annotations

import ast
import io
import json
import os
import subprocess
import sys

import pytest

from fence_util import PKG, package_sources, parse

ODD_ARGS = ["--live", '{"display": ":42", "note": "a b; c && d"}', "$(nope)", "it's"]


def _cfg(**env):
    from vm_hands.config import load_config
    return load_config(env={k: str(v) for k, v in env.items()})


def _t(**env):
    from vm_hands.transport import make_transport
    return make_transport(_cfg(**env))


class FakeProc:
    """Stands in for subprocess.Popen: records stdin, replies with one JSON line on stdout."""

    def __init__(self, rec, argv, kwargs):
        self.rec, self.argv, self.kwargs = rec, argv, kwargs
        self.pid = 4242
        self.returncode = None
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(rec.reply_bytes())
        self.stderr = io.BytesIO(b"")

    def communicate(self, input=None, timeout=None):
        self.rec.inputs.append(input)
        self.rec.timeouts.append(timeout)
        self.returncode = 0
        out = self.rec.reply_bytes()
        if self.rec.textish(self.kwargs):
            return out.decode(), ""
        return out, b""

    def wait(self, timeout=None):
        self.returncode = 0
        return 0

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = -9

    def terminate(self):
        self.returncode = -15

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Recorder:
    def __init__(self, reply=None):
        self.reply = reply if reply is not None else {"ok": True, "done": 0, "error": None}
        self.calls = []        # (how, argv, kwargs)
        self.inputs = []
        self.timeouts = []

    @staticmethod
    def textish(kw):
        return bool(kw.get("text") or kw.get("encoding") or kw.get("universal_newlines"))

    def reply_bytes(self):
        return (json.dumps(self.reply, ensure_ascii=False) + "\n").encode("utf-8")

    def run(self, argv, *args, **kw):
        self.calls.append(("run", argv, kw))
        self.inputs.append(kw.get("input"))
        self.timeouts.append(kw.get("timeout"))
        out = self.reply_bytes()
        if self.textish(kw):
            return subprocess.CompletedProcess(argv, 0, out.decode(), "")
        return subprocess.CompletedProcess(argv, 0, out, b"")

    def popen(self, argv, *args, **kw):
        self.calls.append(("popen", argv, kw))
        return FakeProc(self, argv, kw)

    def simple(self, argv, *args, **kw):
        self.calls.append(("call", argv, kw))
        return 0

    def output(self, argv, *args, **kw):
        self.calls.append(("check_output", argv, kw))
        return "" if self.textish(kw) else b""

    def requests(self):
        """Every JSON object the agent was handed (stdin or an argv item)."""
        found = []
        for (_, argv, _kw) in self.calls:
            if isinstance(argv, (list, tuple)):
                for item in argv:
                    if isinstance(item, str) and item.strip().startswith("{"):
                        try:
                            found.append(json.loads(item))
                        except ValueError:
                            pass
        for data in self.inputs:
            if data:
                text = data.decode("utf-8") if isinstance(data, bytes) else data
                for line in text.splitlines():
                    if line.strip().startswith("{"):
                        found.append(json.loads(line))
        return found


@pytest.fixture()
def rec(monkeypatch):
    r = Recorder()
    monkeypatch.setattr(subprocess, "run", r.run)
    monkeypatch.setattr(subprocess, "Popen", r.popen)
    monkeypatch.setattr(subprocess, "call", r.simple)
    monkeypatch.setattr(subprocess, "check_call", r.simple)
    monkeypatch.setattr(subprocess, "check_output", r.output)
    return r


def _agent_file():
    import vm_hands.agent as agent
    return os.path.abspath(agent.__file__)


# ── argv ─────────────────────────────────────────────────────────────────────
def test_wsl_argv_with_user(rec):
    """wsl -> ["wsl.exe","-d",target,"-u",user,"--","python3",<agent path in VM>,*agent_args]."""
    argv = _t(VM_HANDS_TRANSPORT="wsl", VM_HANDS_TARGET="MyDistro", VM_HANDS_USER="agent").argv(["--x", "1"])
    assert argv[:7] == ["wsl.exe", "-d", "MyDistro", "-u", "agent", "--", "python3"]
    assert argv[7].startswith("/") and argv[7].endswith(".py")
    assert argv[8:] == ["--x", "1"]


def test_wsl_argv_without_user(rec):
    """wsl without a user: the distro's default user, no -u."""
    argv = _t(VM_HANDS_TRANSPORT="wsl", VM_HANDS_TARGET="MyDistro").argv(["--x"])
    assert argv[:5] == ["wsl.exe", "-d", "MyDistro", "--", "python3"]
    assert "-u" not in argv
    assert argv[5].startswith("/") and argv[6:] == ["--x"]


def test_docker_argv_with_user(rec):
    """docker -> ["docker","exec","-i","-u",user,target,"python3",<agent path in container>,*agent_args]."""
    argv = _t(VM_HANDS_TRANSPORT="docker", VM_HANDS_TARGET="my-vm", VM_HANDS_USER="agent").argv(["--x"])
    assert argv[:7] == ["docker", "exec", "-i", "-u", "agent", "my-vm", "python3"]
    assert argv[7].startswith("/") and argv[7].endswith(".py")
    assert argv[8:] == ["--x"]


def test_docker_argv_without_user(rec):
    """docker without a user: no -u."""
    argv = _t(VM_HANDS_TRANSPORT="docker", VM_HANDS_TARGET="my-vm").argv([])
    assert argv[:5] == ["docker", "exec", "-i", "my-vm", "python3"]
    assert "-u" not in argv and argv[5].startswith("/") and len(argv) == 6


def test_native_argv_runs_the_packaged_agent_file(rec):
    """native -> [sys.executable or "python3", <the agent file itself>, *agent_args]."""
    argv = _t(VM_HANDS_TRANSPORT="native").argv(["--x"])
    assert argv[0] in (sys.executable, "python3")
    assert os.path.isfile(argv[1]) and os.path.samefile(argv[1], _agent_file())
    assert argv[2:] == ["--x"]


@pytest.mark.parametrize("env", [
    {"VM_HANDS_TRANSPORT": "wsl", "VM_HANDS_TARGET": "MyDistro"},
    {"VM_HANDS_TRANSPORT": "docker", "VM_HANDS_TARGET": "my-vm"},
    {"VM_HANDS_TRANSPORT": "native"},
], ids=["wsl", "docker", "native"])
def test_argv_is_a_list_of_str_and_passes_agent_args_verbatim(rec, env):
    """argv: a list of str; agent args with spaces, quotes and shell characters stay single items, unchanged."""
    argv = _t(**env).argv(list(ODD_ARGS))
    assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
    assert argv[-len(ODD_ARGS):] == ODD_ARGS


# ── run ──────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("env", [
    {"VM_HANDS_TRANSPORT": "native", "VM_HANDS_DISPLAY": ":42"},
    {"VM_HANDS_TRANSPORT": "wsl", "VM_HANDS_TARGET": "MyDistro", "VM_HANDS_DISPLAY": ":42"},
    {"VM_HANDS_TRANSPORT": "docker", "VM_HANDS_TARGET": "my-vm", "VM_HANDS_DISPLAY": ":42"},
], ids=["native", "wsl", "docker"])
def test_run_hands_the_request_with_config_and_returns_the_json_result(rec, env):
    """Transport.run: one agent run per request; the agent gets the request (with "config") and its JSON comes back."""
    rec.reply = {"ok": True, "done": 2, "error": None}
    t = _t(**env)
    got = t.run({"tool": "computer", "actions": [{"type": "wait"}]}, timeout=30)
    assert isinstance(got, dict) and all(got.get(k) == v for k, v in rec.reply.items()), got
    reqs = [r for r in rec.requests() if r.get("tool") == "computer"]
    assert len(reqs) == 1, rec.calls
    assert reqs[0]["actions"] == [{"type": "wait"}]
    assert reqs[0]["config"]["display"] == ":42"
    agent_calls = [c for c in rec.calls if c[0] in ("run", "popen") and _starts_agent(c[1])]
    assert len(agent_calls) == 1, rec.calls
    for _, argv, kw in rec.calls:
        assert isinstance(argv, (list, tuple)), f"command passed as a string: {argv!r}"
        assert not kw.get("shell"), "shell=True"
    assert any(limit is not None and limit >= 30 for limit in rec.timeouts), rec.timeouts


def _starts_agent(argv):
    if not isinstance(argv, (list, tuple)):
        return False
    items = [str(a) for a in argv]
    return "python3" in items or sys.executable in items


def test_run_uses_the_argv_of_its_transport(rec):
    """Transport.run starts the agent with the same command line argv() builds."""
    t = _t(VM_HANDS_TRANSPORT="wsl", VM_HANDS_TARGET="MyDistro", VM_HANDS_USER="agent")
    t.run({"tool": "shell", "cmd": "true"}, timeout=10)
    head = t.argv([])
    assert any(list(argv)[:len(head)] == head for (_, argv, _) in rec.calls), rec.calls


# ── open_live ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("env", [
    {"VM_HANDS_TRANSPORT": "native", "VM_HANDS_DISPLAY": ":42"},
    {"VM_HANDS_TRANSPORT": "wsl", "VM_HANDS_TARGET": "MyDistro", "VM_HANDS_DISPLAY": ":42"},
], ids=["native", "wsl"])
def test_open_live_starts_the_agent_in_live_mode_with_pipes(rec, env):
    """Transport.open_live: a process with stdin/stdout pipes running "agent --live <json config>"."""
    proc = _t(**env).open_live()
    assert proc is not None
    popens = [(argv, kw) for (how, argv, kw) in rec.calls if how == "popen"]
    assert popens, rec.calls
    argv, kw = popens[-1]
    assert isinstance(argv, list) and "--live" in argv
    config = json.loads(argv[argv.index("--live") + 1])
    assert config["display"] == ":42"
    assert kw.get("stdin") == subprocess.PIPE and kw.get("stdout") == subprocess.PIPE
    assert not kw.get("shell")


# ── never a shell string ─────────────────────────────────────────────────────
def test_no_shell_true_or_os_system_anywhere_in_the_package():
    """No shell=True, os.system or os.popen in any vm_hands module (scanned with ast)."""
    sources = package_sources()
    assert sources, "vm_hands package not found"
    for path in sources:
        for node in ast.walk(parse(path)):
            if isinstance(node, ast.keyword) and node.arg == "shell":
                assert not (isinstance(node.value, ast.Constant) and node.value.value), f"{path.name}: shell=True"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "os":
                assert node.func.attr not in ("system", "popen"), f"{path.name}: os.{node.func.attr}"


def test_transport_never_passes_a_command_string_to_subprocess():
    """transport.py hands subprocess an argv list, never a str / f-string command."""
    path = PKG / "transport.py"
    assert path.is_file(), "vm_hands/transport.py missing"
    for node in ast.walk(parse(path)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess" and node.args:
            first = node.args[0]
            assert not isinstance(first, ast.JoinedStr), f"line {node.lineno}: f-string command"
            assert not (isinstance(first, ast.Constant) and isinstance(first.value, str)), \
                f"line {node.lineno}: string command"


def test_transport_contract_names_exist():
    """make_transport returns an object with argv, run and open_live."""
    from vm_hands.transport import make_transport
    t = make_transport(_cfg(VM_HANDS_TRANSPORT="native"))
    assert callable(t.argv) and callable(t.run) and callable(t.open_live)
