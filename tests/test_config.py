"""Fence: vm_hands.config — load_config(env, path) -> Config, NotConfigured, validation.

Settings come from the environment (VM_HANDS_*) or a TOML file (named by VM_HANDS_CONFIG
or the path argument); the environment wins.
"""
from __future__ import annotations

import dataclasses

import pytest

FIELDS = {"transport", "target", "user", "display", "size", "marionette_port", "firefox", "profile", "work", "wm",
          "idle_sec", "shell_timeout"}


def _c():
    import vm_hands.config as config
    return config


def _wh(size):
    """Config.size may be kept as "WxH" or as (W, H); compare as a pair."""
    if isinstance(size, str):
        w, h = size.lower().split("x")
        return int(w), int(h)
    return tuple(int(v) for v in size)


def _load(**env):
    return _c().load_config(env={k: str(v) for k, v in env.items()})


def _native(**extra):
    return _load(VM_HANDS_TRANSPORT="native", **extra)


# ── required settings ────────────────────────────────────────────────────────
def test_missing_transport_raises_not_configured_naming_the_setting():
    """load_config: no transport raises NotConfigured whose message names VM_HANDS_TRANSPORT."""
    c = _c()
    assert issubclass(c.NotConfigured, Exception)
    with pytest.raises(c.NotConfigured) as e:
        c.load_config(env={})
    assert "VM_HANDS_TRANSPORT" in str(e.value)


def test_missing_transport_reads_os_environ_when_env_is_none(monkeypatch):
    """load_config(env=None) reads os.environ (here: nothing set -> NotConfigured)."""
    c = _c()
    with pytest.raises(c.NotConfigured):
        c.load_config()
    monkeypatch.setenv("VM_HANDS_TRANSPORT", "native")
    assert c.load_config().transport == "native"


@pytest.mark.parametrize("transport", ["wsl", "docker", "native"])
def test_transport_values_accepted(transport):
    """transport: wsl | docker | native."""
    cfg = _load(VM_HANDS_TRANSPORT=transport, VM_HANDS_TARGET="my-vm")
    assert cfg.transport == transport


@pytest.mark.parametrize("value", ["ssh", "vnc", "kvm"])
def test_unknown_transport_rejected(value):
    """transport: any other value raises ValueError naming VM_HANDS_TRANSPORT."""
    with pytest.raises(ValueError) as e:
        _load(VM_HANDS_TRANSPORT=value, VM_HANDS_TARGET="my-vm")
    assert "VM_HANDS_TRANSPORT" in str(e.value)


@pytest.mark.parametrize("transport", ["wsl", "docker"])
def test_wsl_and_docker_require_target(transport):
    """target: required for wsl and docker; the error names VM_HANDS_TARGET."""
    c = _c()
    with pytest.raises((c.NotConfigured, ValueError)) as e:
        _load(VM_HANDS_TRANSPORT=transport)
    assert "VM_HANDS_TARGET" in str(e.value)


def test_native_needs_no_target():
    """target: not required for native."""
    cfg = _native()
    assert cfg.transport == "native" and not cfg.target


# ── defaults ─────────────────────────────────────────────────────────────────
def test_defaults():
    """Defaults: display :99, size 1280x800, port 2828, firefox, idle 900, shell timeout 60."""
    cfg = _native()
    assert cfg.display == ":99"
    assert _wh(cfg.size) == (1280, 800)
    assert cfg.marionette_port == 2828
    assert cfg.firefox == "firefox"
    assert cfg.idle_sec == 900
    assert cfg.shell_timeout == 60
    assert not cfg.user and not cfg.wm


def test_default_profile_and_work_are_under_the_vm_home():
    """Defaults: profile under the VM home ".vm-hands/profile-<display digits>", work "vm-hands-work"."""
    cfg = _native(VM_HANDS_DISPLAY=":42")
    assert cfg.profile is None or str(cfg.profile).replace("\\", "/").endswith(".vm-hands/profile-42")
    assert cfg.work is None or str(cfg.work).replace("\\", "/").endswith("vm-hands-work")
    default = _native()
    assert default.profile is None or str(default.profile).replace("\\", "/").endswith(".vm-hands/profile-99")


def test_config_is_a_frozen_dataclass_with_the_contract_fields():
    """Config: a frozen dataclass carrying every contract field."""
    cfg = _native()
    assert dataclasses.is_dataclass(cfg)
    assert FIELDS <= {f.name for f in dataclasses.fields(cfg)}
    with pytest.raises(dataclasses.FrozenInstanceError):
        cfg.display = ":1"


def test_every_setting_is_read_from_env():
    """Each VM_HANDS_* setting lands in its Config field."""
    cfg = _load(VM_HANDS_TRANSPORT="wsl", VM_HANDS_TARGET="MyDistro", VM_HANDS_USER="agent",
                VM_HANDS_DISPLAY=":31", VM_HANDS_SIZE="1024x768", VM_HANDS_MARIONETTE_PORT="2900",
                VM_HANDS_FIREFOX="/opt/firefox/firefox", VM_HANDS_PROFILE="/srv/prof", VM_HANDS_WORK="/srv/work",
                VM_HANDS_WM="openbox", VM_HANDS_IDLE_SEC="120", VM_HANDS_SHELL_TIMEOUT="30")
    assert (cfg.transport, cfg.target, cfg.user, cfg.display) == ("wsl", "MyDistro", "agent", ":31")
    assert _wh(cfg.size) == (1024, 768)
    assert cfg.marionette_port == 2900 and cfg.idle_sec == 120 and cfg.shell_timeout == 30
    assert (cfg.firefox, cfg.profile, cfg.work, cfg.wm) == ("/opt/firefox/firefox", "/srv/prof", "/srv/work",
                                                            "openbox")


# ── validation ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, value", [
    ("VM_HANDS_DISPLAY", "99"), ("VM_HANDS_DISPLAY", ":x"), ("VM_HANDS_DISPLAY", ":1.0"),
    ("VM_HANDS_SIZE", "big"), ("VM_HANDS_SIZE", "1280"), ("VM_HANDS_SIZE", "1280x"),
    ("VM_HANDS_MARIONETTE_PORT", "1023"), ("VM_HANDS_MARIONETTE_PORT", "65536"), ("VM_HANDS_MARIONETTE_PORT", "x"),
    ("VM_HANDS_IDLE_SEC", "59"), ("VM_HANDS_IDLE_SEC", "86401"), ("VM_HANDS_IDLE_SEC", "soon"),
    ("VM_HANDS_SHELL_TIMEOUT", "601"), ("VM_HANDS_SHELL_TIMEOUT", "-1"), ("VM_HANDS_SHELL_TIMEOUT", "long"),
    ("VM_HANDS_PROFILE", "relative/prof"), ("VM_HANDS_PROFILE", "C:/prof"),
    ("VM_HANDS_WORK", "work"), ("VM_HANDS_WORK", "D:\\work"),
])
def test_invalid_values_raise_value_error_naming_the_setting(name, value):
    """Invalid values raise ValueError naming the setting."""
    with pytest.raises(ValueError) as e:
        _native(**{name: value})
    assert name in str(e.value)


@pytest.mark.parametrize("name, value", [
    ("VM_HANDS_DISPLAY", ":0"), ("VM_HANDS_DISPLAY", ":1234"),
    ("VM_HANDS_MARIONETTE_PORT", "1024"), ("VM_HANDS_MARIONETTE_PORT", "65535"),
    ("VM_HANDS_IDLE_SEC", "60"), ("VM_HANDS_IDLE_SEC", "86400"),
    ("VM_HANDS_SHELL_TIMEOUT", "600"),
])
def test_boundary_values_accepted(name, value):
    """Range limits are inclusive: port 1024-65535, idle 60-86400, shell timeout up to 600."""
    _native(**{name: value})


# ── TOML file ────────────────────────────────────────────────────────────────
TOML = """\
transport = "docker"
target = "my-vm"
user = "agent"
display = ":50"
size = "1024x768"
marionette_port = 2900
firefox = "/opt/firefox/firefox"
idle_sec = 120
shell_timeout = 30
"""


def test_toml_file_named_by_vm_hands_config(tmp_path):
    """VM_HANDS_CONFIG names a TOML file whose keys fill the Config."""
    f = tmp_path / "vm-hands.toml"
    f.write_text(TOML, encoding="utf-8")
    cfg = _c().load_config(env={"VM_HANDS_CONFIG": str(f)})
    assert (cfg.transport, cfg.target, cfg.user, cfg.display) == ("docker", "my-vm", "agent", ":50")
    assert _wh(cfg.size) == (1024, 768) and cfg.marionette_port == 2900
    assert cfg.firefox == "/opt/firefox/firefox" and cfg.idle_sec == 120 and cfg.shell_timeout == 30


def test_toml_file_from_path_argument(tmp_path):
    """load_config(path=...) reads the TOML file."""
    f = tmp_path / "vm-hands.toml"
    f.write_text(TOML, encoding="utf-8")
    cfg = _c().load_config(env={}, path=str(f))
    assert cfg.transport == "docker" and cfg.display == ":50"


def test_env_wins_over_file(tmp_path):
    """Environment values override the TOML file; file-only keys still apply."""
    f = tmp_path / "vm-hands.toml"
    f.write_text(TOML, encoding="utf-8")
    cfg = _c().load_config(env={"VM_HANDS_CONFIG": str(f), "VM_HANDS_DISPLAY": ":51",
                                "VM_HANDS_TARGET": "other-vm"})
    assert cfg.display == ":51" and cfg.target == "other-vm"
    assert cfg.firefox == "/opt/firefox/firefox" and cfg.transport == "docker"


def test_invalid_value_in_file_names_the_setting(tmp_path):
    """A bad value in the TOML file raises ValueError naming the setting."""
    f = tmp_path / "vm-hands.toml"
    f.write_text('transport = "native"\nmarionette_port = 80\n', encoding="utf-8")
    with pytest.raises(ValueError) as e:
        _c().load_config(env={}, path=str(f))
    assert "marionette_port" in str(e.value) or "VM_HANDS_MARIONETTE_PORT" in str(e.value)


def test_file_without_transport_is_not_configured(tmp_path):
    """A TOML file without transport (and no env) raises NotConfigured naming VM_HANDS_TRANSPORT."""
    f = tmp_path / "vm-hands.toml"
    f.write_text('display = ":50"\n', encoding="utf-8")
    c = _c()
    with pytest.raises(c.NotConfigured) as e:
        c.load_config(env={"VM_HANDS_CONFIG": str(f)})
    assert "VM_HANDS_TRANSPORT" in str(e.value)
