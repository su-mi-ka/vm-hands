"""The MCP server: three tools (computer, browser, shell) that drive the VM through the transport."""
from __future__ import annotations

import base64
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, ImageContent, TextContent

from . import __version__
from .actions import SafetyCheckPending, normalize_actions
from .config import Config, NotConfigured, load_config
from .transport import make_transport

INSTRUCTIONS = (
    "vm-hands gives you a virtual machine with its own screen. computer takes the same actions as the "
    "OpenAI computer-use tool (click, double_click, drag, move, scroll, keypress, type, wait, screenshot; "
    "mouse actions may carry keys = held modifier keys) and returns a screenshot. browser drives the VM's "
    "Firefox (open, back, text, js, wait_for). shell runs bash in the VM. When a person takes control in "
    "the viewer, every tool answers 'human in control' until they give it back."
)


def _text(line: str, error: bool = False, image: str | None = None) -> CallToolResult:
    content: list = []
    if image:
        content.append(ImageContent(type="image", data=image, mime_type="image/png"))
    content.append(TextContent(type="text", text=line))
    return CallToolResult(content=content, is_error=error)


def _one_line(s: Any) -> str:
    return " ".join(str(s).split())


def build_server(config: Config | None = None, transport=None) -> MCPServer:
    problem = None
    if config is None:
        try:
            config = load_config()
        except (NotConfigured, ValueError, OSError) as e:
            problem = str(e)
    if problem is None and transport is None:
        transport = make_transport(config)

    server = MCPServer(name="vm-hands", version=__version__, instructions=INSTRUCTIONS)

    def unconfigured() -> CallToolResult:
        return _text(f"vm-hands is not configured: {problem}. Set VM_HANDS_TRANSPORT (wsl | docker | native) "
                     "and the settings it needs; see the README (docs).", error=True)

    @server.tool(description="Drive the VM's screen with GPT computer-use actions and get a screenshot back. "
                             "Pass actions (a list), action (one action) or computer_call (the whole call).")
    def computer(actions: list[dict] | dict | None = None, action: dict | None = None,
                 computer_call: dict | None = None) -> CallToolResult:
        if problem is not None:
            return unconfigured()
        payload: Any = computer_call if computer_call is not None else (
            {"action": action} if action is not None else actions)
        try:
            steps = normalize_actions(payload)
        except SafetyCheckPending as e:
            return _text(f"refused: {e}. Ask the user for approval first.", error=True)
        except ValueError as e:
            return _text(f"refused: {e}", error=True)
        res = transport.run({"tool": "computer", "actions": steps}, timeout=60 + 10 * len(steps))
        done = res.get("done", 0)
        if res.get("ok"):
            line = f"ok: {done} of {len(steps)} step(s) done"
        else:
            line = f"stopped after {done} of {len(steps)} step(s): {_one_line(res.get('error'))}"
        shot = res.get("screenshot")
        if isinstance(shot, str) and shot.startswith("data:"):
            shot = shot.split(",", 1)[1]
        if shot:
            try:
                base64.b64decode(shot, validate=True)
            except ValueError:
                shot = None
        return _text(line, error=not res.get("ok"), image=shot or None)

    @server.tool(description="Drive the VM's Firefox: op is open {url} | back | text {css?} | js {script} | "
                             "wait_for {text|css|url, timeout}.")
    def browser(op: str, url: str | None = None, css: str | None = None, text: str | None = None,
                script: str | None = None, timeout: float | None = None) -> CallToolResult:
        if problem is not None:
            return unconfigured()
        req = {"tool": "browser", "op": op}
        for key, value in (("url", url), ("css", css), ("text", text), ("script", script), ("timeout", timeout)):
            if value is not None:
                req[key] = value
        res = transport.run(req, timeout=(timeout or 30) + 30)
        if not res.get("ok"):
            return _text(f"browser {op} failed: {res.get('error')}", error=True)
        parts = [f"url: {res.get('url')}", f"title: {res.get('title')}"]
        if "value" in res:
            parts.append(f"value: {res.get('value')!r}")
        if res.get("text") is not None:
            parts.append("text:\n" + str(res["text"]))
        return _text("\n".join(parts))

    @server.tool(description="Run a bash command in the VM's work directory; returns exit code, stdout, stderr.")
    def shell(cmd: str, timeout: int | None = None) -> CallToolResult:
        if problem is not None:
            return unconfigured()
        req: dict = {"tool": "shell", "cmd": cmd}
        if timeout is not None:
            req["timeout"] = timeout
        res = transport.run(req, timeout=(timeout or config.shell_timeout) + 10)
        body = [f"exit code: {res.get('exit_code')}"]
        if res.get("stdout"):
            body.append("stdout:\n" + str(res["stdout"]))
        if res.get("stderr"):
            body.append("stderr:\n" + str(res["stderr"]))
        if res.get("error") and not res.get("ok"):
            body.insert(0, f"error: {res['error']}")
        return _text("\n".join(body), error=not res.get("ok"))

    return server
