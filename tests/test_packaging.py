"""Fence: packaging and the console script — pyproject (vm-hands, Python >= 3.11, MIT, mcp>=2.4,<3),
the "vm-hands" command (serve [--http HOST:PORT] / view / check) and the shipped Dockerfile.
"""
from __future__ import annotations

import importlib
import re
import sys
import tomllib


from fence_util import ROOT, repo_files


def _pyproject():
    path = ROOT / "pyproject.toml"
    assert path.is_file(), "pyproject.toml missing"
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _dep_name(spec):
    return re.split(r"[<>=!~;\[\s(]", spec.strip(), maxsplit=1)[0].strip().lower()


def test_project_metadata():
    """pyproject: distribution vm-hands, requires-python >= 3.11, MIT."""
    project = _pyproject()["project"]
    assert project["name"] == "vm-hands"
    assert ">=3.11" in project["requires-python"].replace(" ", "")
    lic = project.get("license")
    classifiers = " ".join(project.get("classifiers", []))
    ok = (isinstance(lic, str) and "MIT" in lic) or \
         (isinstance(lic, dict) and ("MIT" in str(lic.get("text", "")) or lic.get("file") == "LICENSE")) or \
         "License :: OSI Approved :: MIT License" in classifiers
    assert ok, lic


def test_the_only_runtime_dependency_is_mcp_2():
    """pyproject: the one runtime dependency is mcp>=2.4,<3 (viewer is tkinter only: no Pillow, no web framework)."""
    deps = _pyproject()["project"].get("dependencies", [])
    assert [_dep_name(d) for d in deps] == ["mcp"], deps
    spec = deps[0].replace(" ", "")
    assert ">=2.4" in spec and "<3" in spec, spec


def _main():
    scripts = _pyproject()["project"].get("scripts", {})
    assert "vm-hands" in scripts, scripts
    module, _, attr = scripts["vm-hands"].partition(":")
    fn = importlib.import_module(module.strip())
    for part in attr.strip().split("."):
        fn = getattr(fn, part)
    assert callable(fn)
    return fn


def _invoke(monkeypatch, capsys, *args):
    main = _main()
    monkeypatch.setattr(sys, "argv", ["vm-hands", *args])
    try:
        code = main()
    except SystemExit as e:
        code = e.code
    out = capsys.readouterr()
    return code, out.out + out.err


def test_console_script_lists_the_subcommands(monkeypatch, capsys):
    """vm-hands --help: serve, view and check."""
    code, out = _invoke(monkeypatch, capsys, "--help")
    assert code in (0, None)
    for sub in ("serve", "view", "check"):
        assert sub in out, out


def test_serve_has_the_http_option(monkeypatch, capsys):
    """vm-hands serve --help: offers --http (streamable HTTP; stdio otherwise)."""
    code, out = _invoke(monkeypatch, capsys, "serve", "--help")
    assert code in (0, None) and "--http" in out, out


def test_view_has_the_exit_after_option(monkeypatch, capsys):
    """vm-hands view --help: offers --exit-after for smoke tests."""
    code, out = _invoke(monkeypatch, capsys, "view", "--help")
    assert code in (0, None) and "--exit-after" in out, out


def test_check_without_configuration_names_the_missing_setting(monkeypatch, capsys):
    """vm-hands check with nothing configured: says VM_HANDS_TRANSPORT is missing (no traceback)."""
    code, out = _invoke(monkeypatch, capsys, "check")
    assert "VM_HANDS_TRANSPORT" in out, out


def test_dockerfile_builds_the_vm_side_on_debian_slim():
    """Dockerfile: Debian slim with Xvfb, a window manager, Firefox, xdotool, ImageMagick and python3."""
    files = [p for p in repo_files() if p.name == "Dockerfile"]
    assert files, "no Dockerfile in the repository"
    text = files[0].read_text(encoding="utf-8")
    low = text.lower()
    froms = [line for line in low.splitlines() if line.strip().startswith("from ")]
    assert froms and "debian" in froms[0] and "slim" in froms[0], froms
    for pkg in ("xvfb", "xdotool", "imagemagick", "firefox", "python3"):
        assert pkg in low, pkg
    assert any(wm in low for wm in ("xfwm4", "openbox", "fluxbox", "matchbox-window-manager")), "no window manager"


def test_quick_start_works_from_nothing():
    """README (both languages): the Docker quick start needs no clone, and the container it makes is the one it hands to the client."""
    for name in ("README.md", "README_ja.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        built = re.search(r"^docker build -t (\S+) https://github\.com/su-mi-ka/vm-hands\.git$", text, re.M)
        assert built, f"{name}: no clone-free docker build line"
        ran = re.search(r"^docker run -d --name (\S+) --shm-size=1g (\S+)$", text, re.M)
        assert ran, f"{name}: no docker run line"
        assert ran.group(2) == built.group(1), name
        added = re.search(r"^claude mcp add vm-hands (.+) -- vm-hands serve$", text, re.M)
        assert added, f"{name}: no claude mcp add line"
        env = dict(re.findall(r"-e (VM_HANDS_\w+)=(\S+)", added.group(1)))
        assert env.get("VM_HANDS_TRANSPORT") == "docker", name
        assert env.get("VM_HANDS_TARGET") == ran.group(1), name
        assert text.index(built.group(0)) < text.index(ran.group(0)) < text.index(added.group(0)), name
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        assert f"USER {env.get('VM_HANDS_USER')}" in dockerfile, name
        assert env.get("VM_HANDS_WM", "?") in dockerfile, name
