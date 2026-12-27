"""Fence: vm_hands.server — build_server(config=None, transport=None) -> MCPServer with computer / browser / shell.

Driven through the MCP SDK 2.x in-memory client (mcp.Client(server)). The fake transport
answers like the agent: computer -> {"ok", "done", "error", "screenshot": base64 PNG};
browser -> {"ok", "error", "url", "title", "text", "value"}; shell -> {"ok", "error", "exit_code", "stdout", "stderr"}.

Note for the implementer: in MCPServer 2.x a plain exception raised inside a tool reaches the
client only as "Error executing tool <name>" (the message is dropped); raise ToolError or
return an is_error result so the text survives.
"""
from __future__ import annotations

import base64
import subprocess

import pytest

from fence_util import make_png

PNG = make_png(4, 3)
PNG_B64 = base64.b64encode(PNG).decode("ascii")
HUMAN = "human in control: 人が操作中"


class FakeTransport:
    def __init__(self, result=None):
        self.calls = []
        self.result = result if result is not None else {"ok": True, "done": 1, "error": None,
                                                         "screenshot": PNG_B64}

    def run(self, request, timeout=None, *args, **kwargs):
        self.calls.append(request)
        return dict(self.result)

    def argv(self, agent_args):
        return ["fake-agent", *agent_args]

    def open_live(self):
        raise AssertionError("tools must not open the live stream")


def _server(transport=None, **env):
    from vm_hands.config import load_config
    from vm_hands.server import build_server
    env = {"VM_HANDS_TRANSPORT": "native", **env}
    return build_server(config=load_config(env=env), transport=transport or FakeTransport())


def _call(server, name, args):
    import anyio
    from mcp import Client

    async def go():
        async with Client(server) as client:
            return await client.call_tool(name, args)

    return anyio.run(go)


def _list(server):
    import anyio
    from mcp import Client

    async def go():
        async with Client(server) as client:
            return await client.list_tools()

    return anyio.run(go)


def _texts(result):
    return "\n".join(b.text for b in result.content if getattr(b, "type", None) == "text")


def _images(result):
    return [b for b in result.content if getattr(b, "type", None) == "image"]


def _unconfigured(monkeypatch):
    """No VM_HANDS_* at all; any transport construction or process start is recorded."""
    import vm_hands.server as server_mod
    import vm_hands.transport as transport_mod
    made, runs, procs = [], [], []

    class Spy(FakeTransport):
        def run(self, request, timeout=None, *a, **k):
            runs.append(request)
            return super().run(request, timeout)

    def spy_make(cfg, *a, **k):
        made.append(cfg)
        return Spy()

    def no_proc(*args, **kwargs):
        procs.append(args[0] if args else kwargs)
        raise AssertionError("unconfigured server started a process")

    monkeypatch.setattr(transport_mod, "make_transport", spy_make)
    monkeypatch.setattr(server_mod, "make_transport", spy_make, raising=False)
    for name in ("run", "Popen", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, no_proc)
    return server_mod.build_server(), runs, procs


# ── shape ────────────────────────────────────────────────────────────────────
def test_build_server_works_unconfigured(monkeypatch):
    """build_server(): does not raise without any configuration and returns an MCPServer."""
    from mcp.server.mcpserver import MCPServer
    server, runs, procs = _unconfigured(monkeypatch)
    assert isinstance(server, MCPServer)


def test_exactly_three_tools(monkeypatch):
    """build_server: the tool list is exactly computer, browser, shell."""
    server, *_ = _unconfigured(monkeypatch)
    names = [t.name for t in _list(server).tools]
    assert sorted(names) == ["browser", "computer", "shell"]


def test_tool_parameters_follow_the_contract(monkeypatch):
    """Tool signatures: computer(actions, action, computer_call); browser(op, url, css, text, script, timeout);
    shell(cmd, timeout)."""
    server, *_ = _unconfigured(monkeypatch)
    tools = {t.name: t.input_schema for t in _list(server).tools}
    props = {name: set((schema or {}).get("properties", {})) for name, schema in tools.items()}
    required = {name: set((schema or {}).get("required") or []) for name, schema in tools.items()}
    assert {"actions", "action", "computer_call"} <= props["computer"] and not required["computer"]
    assert {"op", "url", "css", "text", "script", "timeout"} <= props["browser"] and required["browser"] == {"op"}
    assert {"cmd", "timeout"} <= props["shell"] and required["shell"] == {"cmd"}


# ── not configured ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, args", [
    ("computer", {"actions": [{"type": "screenshot"}]}),
    ("browser", {"op": "open", "url": "https://example.com/"}),
    ("shell", {"cmd": "echo hi"}),
])
def test_unconfigured_tools_explain_and_touch_nothing(monkeypatch, name, args):
    """Not configured: each tool answers with guidance naming VM_HANDS_TRANSPORT and the docs; no transport call."""
    server, runs, procs = _unconfigured(monkeypatch)
    result = _call(server, name, args)
    text = _texts(result)
    assert "VM_HANDS_TRANSPORT" in text
    assert "readme" in text.lower() or "docs" in text.lower()
    assert runs == [] and procs == []


# ── computer ─────────────────────────────────────────────────────────────────
def test_computer_returns_an_image_and_one_short_line():
    """computer: the screenshot comes back as an MCP PNG image plus one short text line."""
    t = FakeTransport({"ok": True, "done": 2, "error": None, "screenshot": PNG_B64})
    result = _call(_server(t), "computer", {"actions": [{"type": "move", "x": 1, "y": 2}, {"type": "wait"}]})
    images = _images(result)
    assert len(images) == 1
    assert images[0].mime_type == "image/png" and base64.b64decode(images[0].data) == PNG
    text = _texts(result).strip()
    assert text and "\n" not in text and "2" in text


def test_computer_failure_line_names_the_error_and_keeps_the_image():
    """computer: a failed step still returns the image; the line carries the error."""
    t = FakeTransport({"ok": False, "done": 1, "error": "xdotool: boom", "screenshot": PNG_B64})
    result = _call(_server(t), "computer", {"actions": [{"type": "move", "x": 1, "y": 2},
                                                        {"type": "click", "x": 3, "y": 4}]})
    assert len(_images(result)) == 1
    text = _texts(result).strip()
    assert "boom" in text and "\n" not in text


@pytest.mark.parametrize("args, types", [
    ({"actions": [{"type": "click", "x": 1, "y": 2}, {"type": "type", "text": "penguin"}]}, ["click", "type"]),
    ({"action": {"type": "keypress", "keys": ["ENTER"]}}, ["keypress"]),
    ({"computer_call": {"type": "computer_call", "call_id": "call_002", "pending_safety_checks": [],
                        "actions": [{"type": "click", "button": "left", "x": 405, "y": 157},
                                    {"type": "type", "text": "penguin"}, {"type": "screenshot"}]}},
     ["click", "type", "screenshot"]),
    ({"computer_call": {"type": "computer_call", "call_id": "c1", "action": {"type": "wait"}}}, ["wait"]),
], ids=["actions", "action", "computer_call-batch", "computer_call-single"])
def test_computer_accepts_the_gpt_forms(args, types):
    """computer: an actions list, a single action, or the whole computer_call; one agent run, order kept."""
    t = FakeTransport()
    _call(_server(t), "computer", args)
    assert len(t.calls) == 1
    request = t.calls[0]
    assert request["tool"] == "computer"
    assert [a["type"] for a in request["actions"]] == types


def test_pending_safety_checks_refused_without_transport_call():
    """computer: pending_safety_checks -> refused, says user approval is required, no transport call."""
    t = FakeTransport()
    call = {"type": "computer_call", "call_id": "c1", "actions": [{"type": "click", "x": 1, "y": 2}],
            "pending_safety_checks": [{"id": "sc_1", "code": "malicious_instructions", "message": "check"}]}
    result = _call(_server(t), "computer", {"computer_call": call})
    assert t.calls == []
    assert "approval" in _texts(result).lower()


def test_invalid_action_refused_without_transport_call():
    """computer: an unknown action type is refused before anything is sent to the VM."""
    t = FakeTransport()
    result = _call(_server(t), "computer", {"actions": [{"type": "fly"}]})
    assert t.calls == [] and "fly" in _texts(result)


def test_computer_human_in_control_text_passes_through():
    """computer: a human-in-control result is reported with "human" and 人が操作中."""
    t = FakeTransport({"ok": False, "done": 0, "error": HUMAN, "screenshot": PNG_B64})
    text = _texts(_call(_server(t), "computer", {"actions": [{"type": "wait"}]}))
    assert "human" in text.lower() and "人が操作中" in text


# ── browser / shell ──────────────────────────────────────────────────────────
def test_browser_forwards_the_op_and_returns_the_page_text():
    """browser: op and its arguments go to the agent; the page text comes back."""
    t = FakeTransport({"ok": True, "error": None, "url": "https://example.com/", "title": "Example",
                       "text": "page words"})
    result = _call(_server(t), "browser", {"op": "text", "css": "main"})
    (request,) = t.calls
    assert request["tool"] == "browser" and request["op"] == "text" and request["css"] == "main"
    assert "page words" in _texts(result)


def test_browser_open_forwards_the_url():
    """browser open: the url reaches the agent."""
    t = FakeTransport({"ok": True, "error": None, "url": "https://example.com/", "title": "Example"})
    _call(_server(t), "browser", {"op": "open", "url": "https://example.com/"})
    (request,) = t.calls
    assert request["op"] == "open" and request["url"] == "https://example.com/"


def test_shell_forwards_cmd_and_timeout_and_returns_the_output():
    """shell: cmd and timeout go to the agent; stdout comes back."""
    t = FakeTransport({"ok": True, "error": None, "exit_code": 0, "stdout": "hello from the vm", "stderr": ""})
    result = _call(_server(t), "shell", {"cmd": "echo hello", "timeout": 5})
    (request,) = t.calls
    assert request["tool"] == "shell" and request["cmd"] == "echo hello" and request.get("timeout") == 5
    assert "hello from the vm" in _texts(result)


@pytest.mark.parametrize("name, args", [("browser", {"op": "open", "url": "https://example.com/"}),
                                        ("shell", {"cmd": "echo hi"})])
def test_human_in_control_is_a_normal_tool_error(name, args):
    """browser/shell: a human-in-control result is a tool error whose text has "human" and 人が操作中."""
    t = FakeTransport({"ok": False, "error": HUMAN})
    result = _call(_server(t), name, args)
    text = _texts(result)
    assert result.is_error is True
    assert "human" in text.lower() and "人が操作中" in text
