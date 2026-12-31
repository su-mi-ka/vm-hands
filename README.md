# vm-hands

[![vm-hands MCP server](https://glama.ai/mcp/servers/su-mi-ka/vm-hands/badges/score.svg)](https://glama.ai/mcp/servers/su-mi-ka/vm-hands)

Give any AI agent a virtual machine it can see and drive: the mouse and keyboard
(the same actions as the OpenAI computer-use tool), the VM's Firefox, and a Linux shell,
served over MCP. A small viewer window shows the VM's screen while the agent works, and
lets you **Take control** at any moment and **Give back** when you are done.

[日本語の説明は README_ja.md](README_ja.md)

- Works with any MCP client (Claude Code, Codex, other agents): the tools are plain MCP.
- `computer` accepts a model's `computer_call` as is, including batched `actions`.
- Runs nothing on your own desktop: everything happens on a separate X screen inside the VM.

## Quick start (Docker, Claude Code)

One line. The image already holds the screen, Firefox and the MCP server; nothing to clone, build or configure.

```
claude mcp add vm-hands -- docker run -i --rm --shm-size=1g ghcr.io/su-mi-ka/vm-hands:0.1.1
```

Run `docker pull ghcr.io/su-mi-ka/vm-hands:0.1.1` first: a client may give up if the very first
start has to download the image. Then ask your agent to open a page in the VM and show you the screen.
`--rm` gives you a fresh machine every time, so files made inside are gone when the session ends.

## Quick start with the viewer

To watch the screen in a window and **Take control** yourself, keep the VM as its own container. The
first line builds it and takes a few minutes; the image is about 1.4 GB.

```
docker build -t vm-hands-vm https://github.com/su-mi-ka/vm-hands.git
docker run -d --name vm-hands-vm --shm-size=1g vm-hands-vm
pip install git+https://github.com/su-mi-ka/vm-hands
claude mcp add vm-hands -e VM_HANDS_TRANSPORT=docker -e VM_HANDS_TARGET=vm-hands-vm -e VM_HANDS_USER=agent -e VM_HANDS_WM=openbox -- vm-hands serve
```

Start the window with `vm-hands view` (same `VM_HANDS_*` settings). If the client cannot find
`vm-hands`, write the full path of the installed command instead.

## How it fits together

```
MCP client ──(stdio or --http)──> vm-hands serve ──(wsl.exe / docker exec / python)──> agent.py in the VM
                                       │                                                 ├ Xvfb + window manager
vm-hands view (Take control) ──────────┘                                                 ├ xdotool / import
                                                                                         └ Firefox (Marionette)
```

`vm_hands/agent.py` is copied alone into the VM and run with `python3`; it uses the
standard library only. The VM needs `Xvfb`, a window manager, `xdotool`, ImageMagick
(`import`) and Firefox. The shipped `Dockerfile` builds exactly that on Debian slim.

## Install

```
pip install git+https://github.com/su-mi-ka/vm-hands   # Python 3.11+, one dependency: mcp>=2.4,<3
```

## Configure

Settings come from `VM_HANDS_*` environment variables, or a TOML file named by
`VM_HANDS_CONFIG` (keys are the lower-case names below). The environment wins.
Nothing is guessed: without `VM_HANDS_TRANSPORT` the tools only explain what to set.

| setting | default | meaning |
|---|---|---|
| `VM_HANDS_TRANSPORT` | (required) | `wsl`, `docker` or `native` |
| `VM_HANDS_TARGET` | (required for wsl/docker) | the WSL distribution or the container |
| `VM_HANDS_USER` | the default user | user inside the VM |
| `VM_HANDS_DISPLAY` | `:99` | X display of the agent's own screen |
| `VM_HANDS_SIZE` | `1280x800` | screen size |
| `VM_HANDS_MARIONETTE_PORT` | `2828` | Firefox remote port (1024-65535) |
| `VM_HANDS_FIREFOX` | `firefox` | Firefox command in the VM |
| `VM_HANDS_PROFILE` | `~/.vm-hands/profile-<display>` | Firefox profile (absolute path in the VM) |
| `VM_HANDS_WORK` | `~/vm-hands-work` | shell working directory (absolute path in the VM) |
| `VM_HANDS_WM` | none | window manager to start, e.g. `openbox` |
| `VM_HANDS_IDLE_SEC` | `900` | stop the agent's own processes after this long unused (60-86400) |
| `VM_HANDS_SHELL_TIMEOUT` | `60` | default shell timeout in seconds (up to 600) |

Transports:

- **wsl** - a WSL distribution: `wsl.exe -d <target> [-u <user>] -- python3 <agent>`.
- **docker** - a container: `docker exec -i [-u <user>] <target> python3 <agent>`.
- **native** - this machine is the VM (a Linux box with X tools installed).

Use a **disposable** VM or container. The agent can do anything its user can do there.

## Run

```
vm-hands check                     # is the VM ready? (lists missing tools)
vm-hands serve                     # MCP over stdio (what most clients start)
vm-hands serve --http 127.0.0.1:8765   # MCP over streamable HTTP
vm-hands view                      # the viewer window
```

Keep `--http` on 127.0.0.1 unless you put authentication in front of it.

## Tools

- `computer(actions | action | computer_call)` - runs the actions in order on the VM's
  screen and returns a PNG screenshot plus one line (`ok: 3 of 3 step(s) done` or where it stopped).
- `browser(op, url, css, text, script, timeout)` - `open {url}`, `back`, `text {css?}`,
  `js {script}` (returns the value), `wait_for {text | css | url, timeout}`.
- `shell(cmd, timeout)` - `bash -lc` in the work directory, in its own process group;
  a timeout kills the whole group. Long output is truncated and says so.

## Parity with the OpenAI computer-use guide

The xdotool commands are the ones the guide's modifier-aware handler issues, and the
test suite checks them against a transcription of the guide.

| action | fields | xdotool |
|---|---|---|
| `click` | `x, y, button` (left, right, wheel, back, forward), `keys` | `mousemove x y click <1/3/2/8/9>` |
| `double_click` | `x, y, keys` | `mousemove x y click --repeat 2 1` |
| `drag` | `path` (two or more `[x, y]` or `{x, y}`), `keys` | `mousemove mousedown 1`, `mousemove`..., `mouseup 1` |
| `move` | `x, y, keys` | `mousemove x y` |
| `scroll` | `x, y, scroll_x, scroll_y` (pixels), `keys` | `mousemove x y`, then `click 4/5` (y) and `click 6/7` (x), `max(1, abs(round(d/100)))` times |
| `keypress` | `keys` | `key a+b+c` (pressed together) |
| `type` | `text` | `type --delay 0 -- text` |
| `wait` | | sleeps 2 s |
| `screenshot` | | captures the screen |

`keys` on a mouse action are held modifiers: `keydown` in order, the action, `keyup` in
reverse order, released even when the action fails. A `computer_call` with non-empty
`pending_safety_checks` is refused without running anything: ask the user first.

## The viewer: Take control / Give back

`vm-hands view` shows the VM's screen about twice a second with a status line
(agent working, idle, human in control).

- **Take control** takes the display's human-control lock. The agent checks the lock
  before every step, so it stops before its next step, and every tool answers
  "human in control" until you give control back. Your mouse and keyboard in the window
  go to the VM.
- **Give back** (or closing the window) releases the lock. If the viewer dies, its
  heartbeat stops and the lock is released by itself after 5 seconds.

## Safety

- Commands are argv lists; nothing goes through a shell on the host.
- The agent stops only the processes it started itself (recorded per display), never by name.
- Typing into a focused password field is refused.
- Idle processes are stopped after `VM_HANDS_IDLE_SEC`.

## License

MIT, see [LICENSE](LICENSE).
