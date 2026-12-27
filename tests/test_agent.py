"""Fence: vm_hands.agent — the side that runs INSIDE the VM (stdlib only), driven here with fakes.

Names the agent provides besides run():
  STATE_DIR                          directory of the per-display files (in the VM e.g. "/tmp"); the fence points
                                     it at a temporary directory
  human_path(display) -> str         human-control lock file of that display (e.g. <STATE_DIR>/vm-hands-42.human)
  busy_path(display) -> str          busy marker of that display (e.g. <STATE_DIR>/vm-hands-42.busy)
  record_pid(display, role, pid)     remember a process the agent itself started (role "xvfb", "wm", "firefox", ...)
  recorded_pids(display) -> dict     {role: pid} recorded for that display
  stop_all(display)                  stop only the recorded processes of that display
  reap_once(config, now) -> bool     one idle-reaper check: idle_sec after the last agent.run -> stop_all, True
  live_state(config) -> state        initial state of live mode
  live_step(state, line, x, clock)   handle one stdin line of live mode, return the new state; "" is a tick
                                     (no input; refreshes the heartbeat while this process holds the lock)
  LIVE_INTERVAL = 0.5

Request: {"tool": "computer" | "browser" | "shell", "config": {Config field names, e.g. "display", "work"}, ...}
  computer: {"actions": <anything vm_hands.actions.normalize_actions accepts>}
  browser:  {"op": "open" | "back" | "text" | "js" | "wait_for", "url", "css", "text", "script", "timeout"}
  shell:    {"cmd", "timeout"}
Result: always a dict with "ok" and "error" (run never raises);
  computer adds "done" and "screenshot" (path or base64 PNG); browser adds "url", "title", "text" (op text),
  "value" (op js); shell adds "exit_code", "stdout", "stderr".
Fakes (FakeX, FakeMarionette) are described in fence_util.py. Shell runs through subprocess.Popen(...)
+ communicate(timeout=...), signals through os.kill / os.killpg; liveness is probed with os.kill(pid, 0)
(the fence host has no /proc).
"""
from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

import pytest

from fence_util import (PKG, STDLIB, FakeMarionette, FakeX, code_strings, imported_modules, parse,
                        png_bytes_of)

CFG = {"display": ":42"}
T = 1000.0


def _agent(tmp_path, monkeypatch):
    import vm_hands.agent as agent
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    monkeypatch.setattr(agent, "STATE_DIR", str(state))
    return agent


def _control():
    import vm_hands.control as control
    return control


def _req(tool, config=None, **kw):
    return {"tool": tool, "config": dict(config or CFG), **kw}


def _run(agent, request, x=None, mn=None, clock=None, sleeps=None, ensure=None):
    x = x if x is not None else FakeX()
    mn = mn if mn is not None else FakeMarionette()
    res = agent.run(request, x=x, marionette=mn, ensure=ensure or (lambda *a, **k: None),
                    clock=clock or (lambda: T), sleep=(sleeps.append if sleeps is not None else (lambda s: None)))
    assert isinstance(res, dict) and "ok" in res and "error" in res, res
    return res, x, mn


def _plan(actions):
    from vm_hands.actions import normalize_actions, xdotool_plan
    return [argv for a in normalize_actions(actions) for argv in xdotool_plan(a)]


def _is_human_refusal(res):
    err = str(res.get("error") or "")
    return res["ok"] is False and "human" in err.lower() and "人が操作中" in err


def _xdo(*args):
    return ["xdotool", *[str(a) for a in args]]


_REAL_RUN = subprocess.run
_REAL_POPEN = subprocess.Popen


@pytest.fixture(autouse=True)
def no_subprocess(monkeypatch):
    """Every agent test: any real process start is recorded and refused (tests that need one install a fake)."""
    ran = []

    def refuse(*args, **kwargs):
        ran.append(args[0] if args else kwargs.get("args"))
        raise AssertionError(f"unexpected process start: {ran[-1]!r}")

    for name in ("run", "Popen", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, refuse)
    return ran


# ── computer: GPT computer-use parity through the agent ───────────────────────
FULL_BATCH = [
    {"type": "click", "x": 405, "y": 157, "button": "left", "keys": ["SHIFT"]},
    {"type": "double_click", "x": 5, "y": 6},
    {"type": "drag", "path": [[1, 2], {"x": 3, "y": 4}]},
    {"type": "move", "x": 7, "y": 8},
    {"type": "scroll", "x": 100, "y": 200, "scroll_x": -100, "scroll_y": 300, "keys": ["CTRL"]},
    {"type": "keypress", "keys": ["CTRL", "L"]},
    {"type": "type", "text": "penguin"},
    {"type": "wait"},
    {"type": "screenshot"},
]


def test_computer_runs_exactly_the_actions_plan_in_order(tmp_path, monkeypatch):
    """computer: x.run receives exactly normalize_actions + xdotool_plan, in order; ok, done, screenshot."""
    agent = _agent(tmp_path, monkeypatch)
    res, x, _ = _run(agent, _req("computer", actions=FULL_BATCH))
    assert x.calls == _plan(FULL_BATCH)
    assert res["ok"] is True and res["done"] == len(FULL_BATCH) and not res["error"]
    png_bytes_of(res["screenshot"])


@pytest.mark.parametrize("payload, want", [
    ({"action": {"type": "move", "x": 1, "y": 2}}, [_xdo("mousemove", 1, 2)]),
    ({"type": "computer_call", "call_id": "call_1", "pending_safety_checks": [],
      "actions": [{"type": "move", "x": 1, "y": 2}, {"type": "move", "x": 3, "y": 4}]},
     [_xdo("mousemove", 1, 2), _xdo("mousemove", 3, 4)]),
    ({"actions": [{"type": "keypress", "keys": ["ENTER"]}]}, [_xdo("key", "Return")]),
], ids=["single-action", "computer_call-batch", "actions-object"])
def test_computer_accepts_the_gpt_payload_forms(tmp_path, monkeypatch, payload, want):
    """computer: the old single "action" form, a computer_call batch and {"actions": [...]} all run in order."""
    agent = _agent(tmp_path, monkeypatch)
    res, x, _ = _run(agent, _req("computer", actions=payload))
    assert x.calls == want and res["ok"] is True and res["done"] == len(want)


def test_pending_safety_checks_run_nothing(tmp_path, monkeypatch):
    """computer: a computer_call with pending_safety_checks executes nothing and says approval is needed."""
    agent = _agent(tmp_path, monkeypatch)
    call = {"type": "computer_call", "call_id": "c1", "actions": [{"type": "click", "x": 1, "y": 2}],
            "pending_safety_checks": [{"id": "sc_1", "code": "malicious_instructions", "message": "check"}]}
    res, x, _ = _run(agent, _req("computer", actions=call))
    assert x.calls == [] and res["ok"] is False and not res.get("done")
    err = str(res["error"]).lower()
    assert "approv" in err or "safety" in err


def test_invalid_batch_runs_nothing(tmp_path, monkeypatch):
    """computer: an unknown action anywhere in the batch means nothing runs (validated before the first step)."""
    agent = _agent(tmp_path, monkeypatch)
    res, x, _ = _run(agent, _req("computer", actions=[{"type": "move", "x": 1, "y": 2}, {"type": "fly"}]))
    assert x.calls == [] and res["ok"] is False and not res.get("done")


def test_steps_stop_at_the_first_failure_and_the_screenshot_is_still_returned(tmp_path, monkeypatch):
    """computer: the first failing step stops the rest; done counts finished steps; the screenshot still comes back."""
    agent = _agent(tmp_path, monkeypatch)
    x = FakeX(fail=lambda argv: "click" in argv)
    batch = [{"type": "move", "x": 1, "y": 2}, {"type": "click", "x": 3, "y": 4}, {"type": "move", "x": 5, "y": 6}]
    res, x, _ = _run(agent, _req("computer", actions=batch), x=x)
    assert x.calls == [_xdo("mousemove", 1, 2), _xdo("mousemove", 3, 4, "click", 1)]
    assert res["ok"] is False and res["done"] == 1 and res["error"]
    png_bytes_of(res["screenshot"])


def test_held_modifiers_are_released_even_when_the_action_fails(tmp_path, monkeypatch):
    """computer: keydown in order, the failing action, then keyup in reverse order (the guide's finally)."""
    agent = _agent(tmp_path, monkeypatch)
    x = FakeX(fail=lambda argv: "click" in argv)
    batch = [{"type": "click", "x": 3, "y": 4, "keys": ["SHIFT", "CTRL"]}, {"type": "move", "x": 5, "y": 6}]
    res, x, _ = _run(agent, _req("computer", actions=batch), x=x)
    assert x.calls == [_xdo("keydown", "shift"), _xdo("keydown", "ctrl"), _xdo("mousemove", 3, 4, "click", 1),
                       _xdo("keyup", "ctrl"), _xdo("keyup", "shift")]
    assert res["ok"] is False and res["done"] == 0
    png_bytes_of(res["screenshot"])


def test_wait_sleeps_wait_seconds(tmp_path, monkeypatch):
    """computer: wait sleeps WAIT_SECONDS through the injected sleep and runs no xdotool."""
    from vm_hands.actions import WAIT_SECONDS
    agent = _agent(tmp_path, monkeypatch)
    sleeps = []
    res, x, _ = _run(agent, _req("computer", actions=[{"type": "wait"}]), sleeps=sleeps)
    assert WAIT_SECONDS in sleeps and x.calls == []
    assert res["ok"] is True and res["done"] == 1


def test_screenshot_action_only_captures_the_screen(tmp_path, monkeypatch):
    """computer: a lone screenshot action changes nothing and returns the current screen."""
    agent = _agent(tmp_path, monkeypatch)
    res, x, _ = _run(agent, _req("computer", actions=[{"type": "screenshot"}]))
    assert x.calls == [] and res["ok"] is True and res["done"] == 1
    png_bytes_of(res["screenshot"])
    assert x.shots >= 1


def test_screen_start_failure_is_a_result_not_an_exception(tmp_path, monkeypatch):
    """run never raises: when the screen cannot be started, ok=false carries the reason and nothing runs."""
    agent = _agent(tmp_path, monkeypatch)

    def broken(*a, **k):
        raise RuntimeError("Xvfb did not start")

    res, x, _ = _run(agent, _req("computer", actions=[{"type": "move", "x": 1, "y": 2}]), ensure=broken)
    assert res["ok"] is False and "Xvfb did not start" in str(res["error"]) and x.calls == []


@pytest.mark.parametrize("request_", [{"tool": "teleport", "config": CFG}, {"config": CFG}, {}],
                         ids=["unknown-tool", "no-tool", "empty"])
def test_unknown_request_is_refused(tmp_path, monkeypatch, request_):
    """run: an unknown or missing tool comes back as ok=false."""
    agent = _agent(tmp_path, monkeypatch)
    res, x, mn = _run(agent, dict(request_))
    assert res["ok"] is False and x.calls == []


# ── human control ────────────────────────────────────────────────────────────
def test_human_lock_held_before_the_first_step_runs_nothing(tmp_path, monkeypatch):
    """human lock: checked before the first step; while held nothing runs and the error says human / 人が操作中."""
    agent = _agent(tmp_path, monkeypatch)
    _control().take(agent.human_path(":42"), T)
    res, x, _ = _run(agent, _req("computer", actions=[{"type": "move", "x": 1, "y": 2}]))
    assert x.calls == [] and _is_human_refusal(res) and not res.get("done")


def test_human_lock_appearing_between_steps_stops_the_rest(tmp_path, monkeypatch):
    """human lock: checked before EACH step; a lock taken during step 1 stops steps 2.. ."""
    agent = _agent(tmp_path, monkeypatch)
    control = _control()

    def human_grabs(argv, n):
        if n == 1:
            control.take(agent.human_path(":42"), T)

    batch = [{"type": "move", "x": 1, "y": 2}, {"type": "move", "x": 3, "y": 4}, {"type": "move", "x": 5, "y": 6}]
    res, x, _ = _run(agent, _req("computer", actions=batch), x=FakeX(on_run=human_grabs))
    assert x.calls == [_xdo("mousemove", 1, 2)]
    assert _is_human_refusal(res) and res["done"] == 1


def test_stale_human_lock_is_ignored(tmp_path, monkeypatch):
    """human lock: a lock without a beat for more than HUMAN_STALE_SEC counts as released."""
    agent = _agent(tmp_path, monkeypatch)
    control = _control()
    control.take(agent.human_path(":42"), T - control.HUMAN_STALE_SEC - 1)
    res, x, _ = _run(agent, _req("computer", actions=[{"type": "move", "x": 1, "y": 2}]))
    assert x.calls == [_xdo("mousemove", 1, 2)] and res["ok"] is True


def test_human_lock_is_per_display(tmp_path, monkeypatch):
    """human lock: one file per display; a human on :43 does not stop the agent on :42."""
    agent = _agent(tmp_path, monkeypatch)
    assert agent.human_path(":42") != agent.human_path(":43")
    assert "42" in os.path.basename(agent.human_path(":42"))
    _control().take(agent.human_path(":43"), T)
    res, x, _ = _run(agent, _req("computer", actions=[{"type": "move", "x": 1, "y": 2}]))
    assert res["ok"] is True and x.calls == [_xdo("mousemove", 1, 2)]


@pytest.mark.parametrize("request_", [
    {"tool": "browser", "op": "open", "url": "https://example.com/"},
    {"tool": "browser", "op": "back"},
    {"tool": "shell", "cmd": "echo hi", "timeout": 5},
], ids=["browser-open", "browser-back", "shell"])
def test_human_lock_blocks_browser_and_shell(tmp_path, monkeypatch, no_subprocess, request_):
    """human lock: browser and shell run nothing while a human holds the display."""
    agent = _agent(tmp_path, monkeypatch)
    _control().take(agent.human_path(":42"), T)
    res, x, mn = _run(agent, dict(request_, config=dict(CFG)))
    assert _is_human_refusal(res)
    assert not [c for c in mn.calls if c[0] in ("navigate", "back", "execute", "text", "has")]
    assert no_subprocess == []


# ── busy marker ──────────────────────────────────────────────────────────────
def test_busy_file_exists_while_steps_run_and_is_removed_after(tmp_path, monkeypatch):
    """busy marker: present during every step, gone afterwards."""
    agent = _agent(tmp_path, monkeypatch)
    seen = []
    x = FakeX(on_run=lambda argv, n: seen.append(os.path.exists(agent.busy_path(":42"))))
    batch = [{"type": "move", "x": 1, "y": 2}, {"type": "move", "x": 3, "y": 4}]
    res, *_ = _run(agent, _req("computer", actions=batch), x=x)
    assert seen == [True, True]
    assert not os.path.exists(agent.busy_path(":42"))
    assert agent.busy_path(":42") != agent.busy_path(":43")


def test_busy_file_is_removed_after_a_failure(tmp_path, monkeypatch):
    """busy marker: removed even when a step fails."""
    agent = _agent(tmp_path, monkeypatch)
    x = FakeX(fail=lambda argv: True)
    res, *_ = _run(agent, _req("computer", actions=[{"type": "move", "x": 1, "y": 2}]), x=x)
    assert res["ok"] is False and not os.path.exists(agent.busy_path(":42"))


# ── passwords ────────────────────────────────────────────────────────────────
def test_typing_into_a_focused_password_field_is_refused(tmp_path, monkeypatch):
    """password rule: a type action is refused when the focused field is a password field (checked at that step)."""
    agent = _agent(tmp_path, monkeypatch)
    mn = FakeMarionette(password=False)

    def focus_lands_on_password(argv, n):
        if "click" in argv:
            mn.password = True

    batch = [{"type": "click", "x": 1, "y": 2}, {"type": "type", "text": "hunter2"}]
    res, x, mn = _run(agent, _req("computer", actions=batch), x=FakeX(on_run=focus_lands_on_password), mn=mn)
    assert not [argv for argv in x.calls if len(argv) > 1 and argv[1] == "type"]
    assert res["ok"] is False and res["done"] == 1
    err = str(res["error"])
    assert "password" in err.lower() or "パスワード" in err


# ── browser ──────────────────────────────────────────────────────────────────
def test_browser_open_navigates(tmp_path, monkeypatch):
    """browser open {url}: navigates through Marionette and reports the url."""
    agent = _agent(tmp_path, monkeypatch)
    res, x, mn = _run(agent, _req("browser", op="open", url="https://example.com/a"))
    assert ("navigate", "https://example.com/a") in mn.calls
    assert res["ok"] is True and res["url"] == "https://example.com/a"


def test_browser_open_without_url_is_refused(tmp_path, monkeypatch):
    """browser open: a missing url is an error and nothing is navigated."""
    agent = _agent(tmp_path, monkeypatch)
    res, x, mn = _run(agent, _req("browser", op="open"))
    assert res["ok"] is False and not [c for c in mn.calls if c[0] == "navigate"]


def test_browser_back(tmp_path, monkeypatch):
    """browser back: goes back in history."""
    agent = _agent(tmp_path, monkeypatch)
    res, x, mn = _run(agent, _req("browser", op="back"))
    assert ("back",) in mn.calls and res["ok"] is True


@pytest.mark.parametrize("css", [None, "main"])
def test_browser_text(tmp_path, monkeypatch, css):
    """browser text {css?}: returns the page (or element) text in "text"."""
    agent = _agent(tmp_path, monkeypatch)
    extra = {"css": css} if css else {}
    res, x, mn = _run(agent, _req("browser", op="text", **extra), mn=FakeMarionette(page_text="page words"))
    assert ("text", css) in mn.calls
    assert res["ok"] is True and res["text"] == "page words"


def test_browser_js(tmp_path, monkeypatch):
    """browser js {script}: runs the script and returns its value in "value"."""
    agent = _agent(tmp_path, monkeypatch)
    res, x, mn = _run(agent, _req("browser", op="js", script="return 6 * 7"), mn=FakeMarionette(js_value=42))
    assert ("execute", "return 6 * 7") in mn.calls
    assert res["ok"] is True and res["value"] == 42


@pytest.mark.parametrize("kind", ["text", "css", "url"])
def test_browser_wait_for_polls_until_found(tmp_path, monkeypatch, kind):
    """browser wait_for {text|css|url}: polls has(kind, value) until it is true."""
    agent = _agent(tmp_path, monkeypatch)
    mn = FakeMarionette(has_answers=(False, False, True))
    ticks = itertools.count(T, 0.5)
    res, x, mn = _run(agent, _req("browser", op="wait_for", timeout=30, **{kind: "ready"}), mn=mn,
                      clock=lambda: next(ticks))
    assert res["ok"] is True
    assert mn.polls == 3 and ("has", kind, "ready") in mn.calls


def test_browser_wait_for_gives_up_at_its_timeout(tmp_path, monkeypatch):
    """browser wait_for: never true -> ok=false once the injected clock passes the timeout."""
    agent = _agent(tmp_path, monkeypatch)
    mn = FakeMarionette(has_answers=(False,))
    ticks = itertools.count(T, 1.0)
    res, x, mn = _run(agent, _req("browser", op="wait_for", text="never", timeout=3), mn=mn,
                      clock=lambda: next(ticks))
    assert res["ok"] is False and res["error"]
    assert 1 <= mn.polls < FakeMarionette.MAX_POLLS


def test_browser_unknown_op_is_refused(tmp_path, monkeypatch):
    """browser: an unknown op is an error and touches nothing."""
    agent = _agent(tmp_path, monkeypatch)
    res, x, mn = _run(agent, _req("browser", op="fly", url="https://example.com/"))
    assert res["ok"] is False and not [c for c in mn.calls if c[0] in ("navigate", "back", "execute")]


# ── shell ────────────────────────────────────────────────────────────────────
class FakePopen:
    """subprocess.Popen stand-in for the shell tool. hang=True: the first communicate() times out."""

    def __init__(self, out="", err="", rc=0, hang=False):
        self.out, self.err, self.rc, self.hang = out, err, rc, hang
        self.procs = []

    def __call__(self, argv, *args, **kwargs):
        p = _Proc(self, list(argv) if not isinstance(argv, str) else argv, kwargs)
        self.procs.append(p)
        return p


class _Proc:
    def __init__(self, spec, argv, kwargs):
        self.spec, self.argv, self.kwargs = spec, argv, kwargs
        self.pid = 4242
        self.returncode = None
        self.timeouts = []
        self.stdin = self.stdout = self.stderr = None

    def _pack(self):
        out, err = self.spec.out, self.spec.err
        if self.kwargs.get("stderr") == subprocess.STDOUT:
            out, err = out + err, None
        if self.kwargs.get("text") or self.kwargs.get("encoding") or self.kwargs.get("universal_newlines"):
            return out, err
        return out.encode("utf-8"), (None if err is None else err.encode("utf-8"))

    def communicate(self, input=None, timeout=None):
        self.timeouts.append(timeout)
        if self.spec.hang and len(self.timeouts) == 1:
            raise subprocess.TimeoutExpired(self.argv, timeout)
        self.returncode = -9 if self.spec.hang else self.spec.rc
        return self._pack()

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = -9 if self.spec.hang else self.spec.rc
        return self.returncode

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


@pytest.fixture()
def shell_env(monkeypatch, no_subprocess):
    """Popen is faked per test; subprocess.run & co stay refused (run cannot kill a process group)."""
    def install(fake):
        monkeypatch.setattr(subprocess, "Popen", fake)
        return fake
    return install


def test_shell_runs_bash_lc_in_the_work_dir_in_its_own_group(tmp_path, monkeypatch, shell_env):
    """shell {cmd, timeout}: bash -lc in the configured work dir, new process group, the given timeout."""
    agent = _agent(tmp_path, monkeypatch)
    fake = shell_env(FakePopen(out="hello\n", err="warn\n", rc=0))
    work = tmp_path / "w"
    work.mkdir()
    res, *_ = _run(agent, _req("shell", config={"display": ":42", "work": str(work)}, cmd="echo hello", timeout=5))
    (p,) = fake.procs
    assert p.argv == ["bash", "-lc", "echo hello"]
    assert os.path.normcase(os.path.normpath(str(p.kwargs.get("cwd")))) == os.path.normcase(os.path.normpath(str(work)))
    assert (p.kwargs.get("start_new_session") or p.kwargs.get("process_group") == 0
            or p.kwargs.get("preexec_fn") is not None), "the shell must get its own process group"
    assert p.timeouts[0] == 5
    assert res["ok"] is True and res["exit_code"] == 0
    assert "hello" in res["stdout"] and "warn" in (res.get("stderr") or "") + res["stdout"]


def test_shell_reports_a_nonzero_exit_code(tmp_path, monkeypatch, shell_env):
    """shell: the exit code comes back as exit_code."""
    agent = _agent(tmp_path, monkeypatch)
    shell_env(FakePopen(out="", err="no such file\n", rc=3))
    res, *_ = _run(agent, _req("shell", cmd="cat nothing", timeout=5))
    assert res["exit_code"] == 3
    assert "no such file" in (res.get("stderr") or "") + (res.get("stdout") or "")


def test_shell_timeout_kills_the_process_group_and_reports_it(tmp_path, monkeypatch, shell_env):
    """shell: on timeout the whole process group is killed and the result says it timed out."""
    agent = _agent(tmp_path, monkeypatch)
    shell_env(FakePopen(out="partial", hang=True))
    hits = []
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: hits.append(("killpg", pgid, sig)), raising=False)
    monkeypatch.setattr(os, "getpgid", lambda pid: pid, raising=False)
    monkeypatch.setattr(os, "kill", lambda pid, sig: hits.append(("kill", pid, sig)))
    monkeypatch.setattr(signal, "SIGKILL", 9, raising=False)
    res, *_ = _run(agent, _req("shell", cmd="sleep 999", timeout=1))
    assert ("killpg", 4242) in [(h, p) for h, p, _ in hits] or ("kill", -4242) in [(h, p) for h, p, _ in hits], hits
    assert res["ok"] is False
    err = str(res.get("error") or "").lower()
    assert "timeout" in err or "timed out" in err or "time out" in err or "時間" in err


BIG = 4 * 1024 * 1024   # larger than any sensible tool-output limit


def test_shell_output_is_truncated_and_says_so(tmp_path, monkeypatch, shell_env):
    """shell: long output is truncated and the result says so."""
    agent = _agent(tmp_path, monkeypatch)
    shell_env(FakePopen(out="x" * BIG, rc=0))
    res, *_ = _run(agent, _req("shell", cmd="yes x", timeout=5))
    assert len(res["stdout"]) < BIG
    dump = json.dumps(res, ensure_ascii=False).lower()
    assert "truncat" in dump or "略" in dump


# ── process safety ───────────────────────────────────────────────────────────
@pytest.fixture()
def signals(monkeypatch):
    """os.kill / os.killpg recorded; a pid dies on its first real signal; no real process is started."""
    sent, dead, ran = [], set(), []

    def fake_kill(pid, sig):
        sent.append(("kill", pid, sig))
        if sig == 0:
            if abs(pid) in dead:
                raise ProcessLookupError(pid)
            return None
        dead.add(abs(pid))

    def fake_killpg(pgid, sig):
        sent.append(("killpg", pgid, sig))
        if sig == 0:
            if pgid in dead:
                raise ProcessLookupError(pgid)
            return None
        dead.add(pgid)

    class Done:
        returncode = 0
        pid = 1
        stdout = stderr = ""

        def communicate(self, *a, **k):
            return "", ""

        def wait(self, *a, **k):
            return 0

        def poll(self):
            return 0

    def record(*args, **kwargs):
        ran.append(list(args[0]) if args and not isinstance(args[0], str) else (args[0] if args else kwargs))
        return Done()

    monkeypatch.setattr(os, "kill", fake_kill)
    monkeypatch.setattr(os, "killpg", fake_killpg, raising=False)
    monkeypatch.setattr(os, "getpgid", lambda pid: pid, raising=False)
    monkeypatch.setattr(signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    for name in ("run", "Popen", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, record)
    return sent, ran


NAME_KILLERS = re.compile(r"\b(pkill|killall|pgrep|pidof)\b")


def _name_kills(ran):
    return [c for c in ran if NAME_KILLERS.search(" ".join(map(str, c)) if isinstance(c, list) else str(c))]


def test_stop_all_signals_only_its_own_recorded_pids(tmp_path, monkeypatch, signals):
    """process safety: stop_all(display) signals exactly the pids recorded for that display, nothing else."""
    sent, ran = signals
    agent = _agent(tmp_path, monkeypatch)
    for role, pid in (("xvfb", 1001), ("wm", 1002), ("firefox", 1003)):
        agent.record_pid(":42", role, pid)
    for role, pid in (("xvfb", 2001), ("firefox", 2003)):
        agent.record_pid(":43", role, pid)
    assert agent.recorded_pids(":43") == {"xvfb": 2001, "firefox": 2003}
    agent.stop_all(":42")
    hit = {abs(p) for (_, p, s) in sent if s != 0}
    assert hit == {1001, 1002, 1003}, sent
    assert not [s for s in sent if abs(s[1]) in (2001, 2003)], "touched another display's processes"
    assert agent.recorded_pids(":43") == {"xvfb": 2001, "firefox": 2003}
    assert not _name_kills(ran)


def test_idle_reaper_stops_only_own_pids_and_only_after_idle_sec(tmp_path, monkeypatch, signals):
    """process safety: reap_once stops nothing while recently used, then only this display's recorded pids."""
    sent, ran = signals
    agent = _agent(tmp_path, monkeypatch)
    cfg = {"display": ":42", "idle_sec": 60}
    agent.record_pid(":42", "xvfb", 1001)
    agent.record_pid(":42", "firefox", 1003)
    agent.record_pid(":43", "xvfb", 2001)
    res, *_ = _run(agent, _req("computer", config=cfg, actions=[{"type": "wait"}]), clock=time.time)
    now = time.time()
    assert agent.reap_once(dict(cfg), now) is False
    assert not [s for s in sent if s[2] != 0]
    assert agent.reap_once(dict(cfg), now + cfg["idle_sec"] + 5) is True
    assert {abs(p) for (_, p, s) in sent if s != 0} == {1001, 1003}
    assert not [s for s in sent if abs(s[1]) == 2001]
    assert not _name_kills(ran)


@pytest.mark.parametrize("pid", [0, -1, None, "1001"])
def test_liveness_probe_never_signals_a_group_or_everyone(tmp_path, monkeypatch, signals, pid):
    """process safety: a missing or non-positive pid is never probed (os.kill(0 | -1, ...) reaches many processes)."""
    sent, ran = signals
    agent = _agent(tmp_path, monkeypatch)
    agent.record_pid(":42", "wm", 1002)
    cfg = {"display": ":42", "wm": "openbox"}
    assert agent._alive(pid) is False
    assert not [s for s in sent if s[1] in (0, -1)], sent


def test_agent_source_never_kills_by_name():
    """process safety: no pkill / killall / pgrep / pidof anywhere in agent.py code (ast scan, docstrings excluded)."""
    path = PKG / "agent.py"
    assert path.is_file(), "vm_hands/agent.py missing"
    bad = [s for s in code_strings(parse(path)) if NAME_KILLERS.search(s)]
    assert not bad, bad


# ── live mode ────────────────────────────────────────────────────────────────
LIVE_EVENTS = [
    ({"kind": "move", "x": 100, "y": 200}, ["mousemove", "100", "200"]),
    ({"kind": "down", "x": 100, "y": 200, "button": 1}, ["mousedown", "1"]),
    ({"kind": "up", "x": 100, "y": 200, "button": 3}, ["mouseup", "3"]),
    ({"kind": "click", "x": 100, "y": 200, "button": 1}, ["click", "100", "200"]),
    ({"kind": "wheel", "x": 100, "y": 200, "dy": -1}, ["click", "4"]),
    ({"kind": "wheel", "x": 100, "y": 200, "dy": 1}, ["click", "5"]),
    ({"kind": "key", "keysym": "Return"}, ["key", "Return"]),
    ({"kind": "text", "text": "héllo あ"}, ["type", "héllo あ"]),
]


def _live_take(agent, x, now=T):
    st = agent.live_state(dict(CFG))
    return agent.live_step(st, json.dumps({"take": True}), x, lambda: now)


def test_live_input_is_ignored_until_take(tmp_path, monkeypatch):
    """live: input events do nothing unless this live process took control."""
    agent = _agent(tmp_path, monkeypatch)
    x = FakeX()
    st = agent.live_state(dict(CFG))
    for event, _ in LIVE_EVENTS:
        st = agent.live_step(st, json.dumps(event), x, lambda: T)
    assert x.calls == []


def test_live_take_creates_the_human_lock(tmp_path, monkeypatch):
    """live: {"take": true} creates the human lock of this display."""
    agent = _agent(tmp_path, monkeypatch)
    _live_take(agent, FakeX())
    assert _control().held(agent.human_path(":42"), T) is True


@pytest.mark.parametrize("event, tokens", LIVE_EVENTS, ids=[e["kind"] + str(e.get("dy", "")) for e, _ in LIVE_EVENTS])
def test_live_input_runs_xdotool_while_held(tmp_path, monkeypatch, event, tokens):
    """live: while this process holds the lock, move/down/up/click/wheel/key/text run as xdotool commands."""
    agent = _agent(tmp_path, monkeypatch)
    x = FakeX()
    st = _live_take(agent, x)
    agent.live_step(st, json.dumps(event), x, lambda: T)
    assert x.calls and all(argv[0] == "xdotool" for argv in x.calls), x.calls
    words = [w for argv in x.calls for w in argv]
    for token in tokens:
        assert token in words, (token, x.calls)
    if event["kind"] == "wheel":
        other = "5" if event["dy"] < 0 else "4"
        assert other not in words


def test_live_keeps_beating_while_holding(tmp_path, monkeypatch):
    """live: every step (an empty line is a tick) refreshes the heartbeat while holding."""
    agent = _agent(tmp_path, monkeypatch)
    control = _control()
    x = FakeX()
    st = _live_take(agent, x, T)
    later = T + control.HUMAN_STALE_SEC - 1
    agent.live_step(st, "", x, lambda: later)
    assert control.held(agent.human_path(":42"), T + control.HUMAN_STALE_SEC + 2) is True


def test_live_give_releases_and_input_is_ignored_again(tmp_path, monkeypatch):
    """live: {"give": true} removes the lock; afterwards input is ignored again."""
    agent = _agent(tmp_path, monkeypatch)
    x = FakeX()
    st = _live_take(agent, x)
    st = agent.live_step(st, json.dumps({"give": True}), x, lambda: T)
    assert not os.path.exists(agent.human_path(":42"))
    agent.live_step(st, json.dumps({"kind": "click", "x": 1, "y": 2, "button": 1}), x, lambda: T)
    assert x.calls == []


def test_live_input_ignored_while_someone_else_holds_the_lock(tmp_path, monkeypatch):
    """live: a lock held by another process does not let this live process type or click."""
    agent = _agent(tmp_path, monkeypatch)
    control = _control()
    control.take(agent.human_path(":42"), T)
    x = FakeX()
    st = agent.live_state(dict(CFG))
    agent.live_step(st, json.dumps({"kind": "click", "x": 1, "y": 2, "button": 1}), x, lambda: T)
    assert x.calls == []


def test_live_give_does_not_remove_someone_elses_lock(tmp_path, monkeypatch):
    """live: give from a process that never took control leaves the other holder's lock alone."""
    agent = _agent(tmp_path, monkeypatch)
    control = _control()
    control.take(agent.human_path(":42"), T)
    st = agent.live_state(dict(CFG))
    agent.live_step(st, json.dumps({"give": True}), FakeX(), lambda: T)
    assert control.held(agent.human_path(":42"), T) is True


def test_live_malformed_lines_are_ignored(tmp_path, monkeypatch):
    """live: junk lines and unknown kinds are ignored without crashing; the next good event still works."""
    agent = _agent(tmp_path, monkeypatch)
    x = FakeX()
    st = _live_take(agent, x)
    for junk in ("{not json", "[]", "42", '{"kind": "fly"}', '{"kind": "move"}'):
        st = agent.live_step(st, junk, x, lambda: T)
    assert x.calls == []
    agent.live_step(st, json.dumps({"kind": "move", "x": 100, "y": 200}), x, lambda: T)
    assert x.calls


def test_agent_run_refuses_while_the_viewer_holds_control(tmp_path, monkeypatch):
    """live + run: after the viewer takes control, agent.run runs nothing and says a human is in control."""
    agent = _agent(tmp_path, monkeypatch)
    _live_take(agent, FakeX())
    res, x, _ = _run(agent, _req("computer", actions=[{"type": "move", "x": 1, "y": 2}]))
    assert x.calls == [] and _is_human_refusal(res)


def test_live_interval_is_half_a_second(tmp_path, monkeypatch):
    """live: LIVE_INTERVAL = 0.5 s."""
    agent = _agent(tmp_path, monkeypatch)
    assert agent.LIVE_INTERVAL == 0.5


# ── self-contained, one source of truth ──────────────────────────────────────
def test_agent_imports_only_the_standard_library():
    """agent.py is stdlib only and imports nothing from the package (it is copied into the VM alone)."""
    path = PKG / "agent.py"
    assert path.is_file(), "vm_hands/agent.py missing"
    for name, level in imported_modules(parse(path)):
        assert level == 0, "relative import in agent.py"
        assert name.split(".")[0] in STDLIB, f"agent.py imports {name}"


def test_agent_file_loads_alone_without_site_packages(tmp_path, monkeypatch):
    """agent.py copied alone into an empty directory imports under python -I -S (no site-packages)."""
    # subprocess.run starts its child through subprocess.Popen, which the autouse fixture refuses.
    monkeypatch.setattr(subprocess, "Popen", _REAL_POPEN)
    src = PKG / "agent.py"
    assert src.is_file(), "vm_hands/agent.py missing"
    lone = tmp_path / "lone"
    lone.mkdir()
    copy = lone / "vm-hands-agent-copy.py"
    shutil.copyfile(src, copy)
    code = ("import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('lone_agent', sys.argv[1])\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(m)\n"
            "assert callable(m.run) and callable(m.live_step) and callable(m.live_state)\n"
            "print('loaded')\n")
    r = _REAL_RUN([sys.executable, "-I", "-S", "-c", code, str(copy)], capture_output=True, text=True,
                  timeout=120, cwd=str(lone))
    assert r.returncode == 0 and "loaded" in r.stdout, r.stderr[-2000:]


def test_one_source_of_truth_for_the_pure_functions(tmp_path, monkeypatch):
    """actions and agent share ONE implementation: the agent's normalize_actions / xdotool_plan are the same objects."""
    agent = _agent(tmp_path, monkeypatch)
    import vm_hands.actions as actions
    for name in ("normalize_actions", "xdotool_plan"):
        assert getattr(agent, name) is getattr(actions, name), name
    for name in ("normalize_key", "button_number", "scroll_buttons", "drag_points", "SafetyCheckPending"):
        if hasattr(agent, name):
            assert getattr(agent, name) is getattr(actions, name), name
