"""Talk MCP to a built container over stdio and check that it really drives its screen.

    python tests/container_smoke.py ghcr.io/su-mi-ka/vm-hands:v0.1.1
"""
import base64
import json
import subprocess
import sys
import threading

image = sys.argv[1]
proc = subprocess.Popen(["docker", "run", "-i", "--rm", "--shm-size=1g", image],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
watchdog = threading.Timer(240, proc.kill)
watchdog.start()


def send(message):
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
    proc.stdin.flush()


def ask(number, method, params):
    send({"id": number, "method": method, "params": params})
    for line in proc.stdout:
        answer = json.loads(line)
        if answer.get("id") == number:
            assert "result" in answer, answer
            return answer["result"]
    raise SystemExit(f"the container closed before answering {method}")


def call(number, name, arguments):
    result = ask(number, "tools/call", {"name": name, "arguments": arguments})
    text = " ".join(part.get("text", "") for part in result["content"])
    assert not result.get("isError"), text
    return result, text


try:
    hello = ask(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "container-smoke", "version": "1"}})
    print("server", hello["serverInfo"]["name"], hello["serverInfo"]["version"])
    send({"method": "notifications/initialized"})
    names = {tool["name"] for tool in ask(2, "tools/list", {})["tools"]}
    assert names == {"computer", "browser", "shell"}, names
    result, _ = call(3, "computer", {"actions": [{"type": "screenshot"}]})
    pictures = [part for part in result["content"] if part["type"] == "image"]
    assert pictures and base64.b64decode(pictures[0]["data"]).startswith(b"\x89PNG"), "no PNG came back"
    _, text = call(4, "shell", {"cmd": "echo $((6*7))"})
    assert "42" in text, text
    call(5, "browser", {"op": "open", "url": "https://example.com"})
    _, text = call(6, "browser", {"op": "text"})
    assert "Example Domain" in text, text
    print("ok: three tools, a screenshot, a shell answer, and a page read in Firefox")
finally:
    watchdog.cancel()
    proc.kill()
