"""The vm-hands command: serve (MCP, stdio or --http) / view (the viewer window) / check (is the VM ready?)."""
from __future__ import annotations

import argparse
import sys

from .config import NotConfigured, load_config


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vm-hands", description="Give any AI agent a virtual machine it can see and "
                                "drive: serve the MCP tools, view the screen, check the setup.")
    sub = p.add_subparsers(dest="command", metavar="{serve,view,check}")
    s = sub.add_parser("serve", help="run the MCP server (stdio by default)")
    s.add_argument("--http", metavar="HOST:PORT", help="serve streamable HTTP on HOST:PORT instead of stdio "
                   "(keep HOST at 127.0.0.1 unless you put authentication in front)")
    v = sub.add_parser("view", help="open the viewer window (watch the VM; Take control / Give back)")
    v.add_argument("--exit-after", type=float, metavar="SECONDS", help="close the window after SECONDS "
                   "(for smoke tests)")
    sub.add_parser("check", help="check the configuration and the tools inside the VM")
    return p


def _config_or_message():
    try:
        return load_config(), None
    except (NotConfigured, ValueError, OSError) as e:
        return None, str(e)


def main(argv=None) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    if args.command is None:
        _parser().print_help()
        return 0
    if args.command == "serve":
        from .server import build_server
        server = build_server()
        if args.http:
            host, _, port = args.http.rpartition(":")
            server.run("streamable-http", host=host or "127.0.0.1", port=int(port))
        else:
            server.run("stdio")
        return 0
    cfg, problem = _config_or_message()
    if problem is not None:
        print(f"vm-hands is not configured: {problem}", file=sys.stderr)
        return 2
    from .transport import make_transport
    transport = make_transport(cfg)
    if args.command == "view":
        from .viewer import run_viewer
        return run_viewer(cfg, transport, exit_after=args.exit_after)
    tools = ["Xvfb", "xdotool", "import", cfg.firefox, "bash"]
    probe = " ; ".join(f"command -v {t} >/dev/null && echo 'ok  {t}' || echo 'missing  {t}'" for t in tools)
    res = transport.run({"tool": "shell", "cmd": probe, "timeout": 30}, timeout=60)
    print(f"transport: {cfg.transport}  target: {cfg.target or '-'}  display: {cfg.display}")
    if res.get("error") and res.get("exit_code") is None:
        print(f"could not reach the agent: {res['error']}", file=sys.stderr)
        return 1
    out = res.get("stdout") or ""
    print(out.rstrip())
    return 1 if "missing" in out else 0


if __name__ == "__main__":
    sys.exit(main())
