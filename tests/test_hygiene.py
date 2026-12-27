"""Fence: repository hygiene — nothing machine- or person-specific ships, identifiers are ASCII,
LICENSE is MIT (su-mi-ka), README.md / README_ja.md cover the contract.

The forbidden words are kept as code points so this file does not carry them itself.
"""
from __future__ import annotations

import ast
import re

import pytest

from fence_util import PKG, ROOT, parse, repo_files


def _w(*codes):
    return "".join(map(chr, codes))


FORBIDDEN = (
    _w(0x43, 0x3a, 0x2f, 0x66, 0x69, 0x6f),                    # drive path of the original install (slash)
    _w(0x43, 0x3a, 0x5c, 0x66, 0x69, 0x6f),                    # the same with a backslash
    _w(0x63, 0x3a, 0x2f, 0x66, 0x69, 0x6f),                    # lower-case drive letter
    _w(0x79, 0x75, 0x6b, 0x69, 0x74),                          # a local account name
    _w(0x2f, 0x68, 0x6f, 0x6d, 0x65, 0x2f, 0x66, 0x69, 0x6f),  # a VM home path
    _w(0x4d, 0x41, 0x53, 0x55, 0x44, 0x41),                    # a machine name
    _w(0x56, 0x6f, 0x69, 0x64, 0x43, 0x72, 0x6f, 0x77, 0x6e),  # a machine name
    _w(0x30d5, 0x30a3, 0x30aa),                                # an assistant's name (katakana)
    _w(0x30a4, 0x30aa),                                        # an assistant's name (katakana)
    _w(0x30a2, 0x30ea, 0x30a2),                                # an assistant's name (katakana)
)
FORBIDDEN_WORD = re.compile(r"(?i)\b" + _w(0x66, 0x69, 0x6f) + r"\b")
WINDOWS_USER_PATH = re.compile(r"(?i)\b[a-z]:[\\/]+" + "users" + r"[\\/]+[^\\/\s\"'`<>]+")
WSL_USER_PATH = re.compile(r"(?i)/mnt/[a-z]/" + "users" + r"/[^/\s\"'`<>]+")


def _files():
    files = repo_files()
    assert files, "no repository files found"
    return files


def _rel(path):
    return path.relative_to(ROOT).as_posix()


def test_no_machine_or_person_specific_strings_in_any_file():
    """hygiene: no file in the repo carries the original install paths, account, machine or assistant names."""
    hits = []
    for path in _files():
        text = path.read_bytes().decode("utf-8", "ignore")
        for word in FORBIDDEN:
            if word in text:
                hits.append((_rel(path), ascii(word)))
        if FORBIDDEN_WORD.search(text):
            hits.append((_rel(path), "word " + ascii(FORBIDDEN_WORD.search(text).group(0))))
    assert not hits, hits


def test_no_windows_user_paths_in_any_file():
    """hygiene: no Windows user-profile path (drive:/Users/<name> or /mnt/<drive>/Users/<name>) in the repo."""
    hits = []
    for path in _files():
        text = path.read_bytes().decode("utf-8", "ignore")
        for rx in (WINDOWS_USER_PATH, WSL_USER_PATH):
            m = rx.search(text)
            if m:
                hits.append((_rel(path), m.group(0)))
    assert not hits, hits


def test_file_names_are_ascii():
    """hygiene: every file name in the repo is ASCII (file names reach shells and other tools)."""
    bad = [_rel(p) for p in _files() if not _rel(p).isascii()]
    assert not bad, bad


def _identifiers(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield node.name
        elif isinstance(node, ast.arg):
            yield node.arg
        elif isinstance(node, ast.Name):
            yield node.id
        elif isinstance(node, ast.Attribute):
            yield node.attr
        elif isinstance(node, ast.keyword) and node.arg:
            yield node.arg
        elif isinstance(node, ast.alias):
            yield node.name
            if node.asname:
                yield node.asname


@pytest.mark.parametrize("where", ["vm_hands", "tests"])
def test_code_identifiers_are_ascii(where):
    """hygiene: identifiers in code are ASCII (Japanese only in strings, comments and README_ja)."""
    base = PKG if where == "vm_hands" else ROOT / "tests"
    sources = sorted(base.rglob("*.py"))
    assert sources, f"{where}: no python files"
    bad = []
    for path in sources:
        for name in _identifiers(parse(path)):
            if not name.isascii():
                bad.append((_rel(path), name))
    assert not bad, bad


# ── license and docs ─────────────────────────────────────────────────────────
def test_license_is_mit_su_mi_ka():
    """LICENSE: MIT, "Copyright (c) 2026 su-mi-ka"."""
    path = ROOT / "LICENSE"
    assert path.is_file(), "LICENSE missing"
    text = path.read_text(encoding="utf-8")
    assert "MIT License" in text
    assert "Copyright (c) 2026 su-mi-ka" in text
    assert "Permission is hereby granted, free of charge" in text


def test_readme_md_covers_the_contract():
    """README.md: transports, configuration, parity table, serve --http, viewer take/give, safety, license."""
    path = ROOT / "README.md"
    assert path.is_file(), "README.md missing"
    text = path.read_text(encoding="utf-8")
    low = text.lower()
    for needle in ("VM_HANDS_TRANSPORT", "--http", "Take control", "Give back", "MIT"):
        assert needle in text, needle
    for needle in ("wsl", "docker", "native", "serve", "view", "check", "disposable", "stdio"):
        assert needle in low, needle
    table_rows = [line for line in text.splitlines() if line.lstrip().startswith("|")]
    for action in ("double_click", "keypress", "scroll", "drag"):
        assert any(action in row for row in table_rows), f"parity table lacks {action}"


def test_readme_ja_md_covers_the_contract():
    """README_ja.md: Japanese text, VM_HANDS_TRANSPORT, 操作を奪う / 返す, license."""
    path = ROOT / "README_ja.md"
    assert path.is_file(), "README_ja.md missing"
    text = path.read_text(encoding="utf-8")
    assert re.search(r"[\u3040-\u30ff]", text), "README_ja.md has no Japanese text"
    for needle in ("VM_HANDS_TRANSPORT", "操作を奪う", "返す", "MIT"):
        assert needle in text, needle
