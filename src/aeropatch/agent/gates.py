"""Deterministic safety gates, run before the sandbox (doc 08 part 2, §2)."""

from __future__ import annotations

import ast
import fnmatch
import re
from pathlib import PurePosixPath

from aeropatch.config import DEFAULTS
from aeropatch.contracts import GateResult

SUPPRESS_RE = re.compile(r"#\s*(nosec|noqa|nosemgrep)|pytest\.skip|pytest\.mark\.skip|xfail")


def _forbidden(path: str, globs: list[str]) -> bool:
    p = PurePosixPath(path)
    for g in globs:
        if g.endswith("/**"):
            if g[:-3] in p.parts[:-1]:
                return True
        elif fnmatch.fnmatch(p.name, g) or fnmatch.fnmatch(str(p), g):
            return True
    return False


def _symbols(tree: ast.AST) -> set[str]:
    out = set()
    for node in getattr(tree, "body", []):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(node.name)
            if isinstance(node, ast.ClassDef):
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        out.add(f"{node.name}.{sub.name}")
    return out


_DYNAMIC_ATTR = {"getattr", "setattr", "delattr"}
_EXTERNAL_RE = re.compile(r"(?i)\bhttps?://[^\s/]+\.[a-z]{2,}|\bftp://|\b\d{1,3}(?:\.\d{1,3}){3}\b|\\\\[\w.-]+\\")
_BLOB_RE = re.compile(r"^[A-Za-z0-9+/=_-]{40,}$")


def _aliases(tree: ast.AST) -> dict[str, str]:
    """local name -> what it stands for: `import os as o` makes o = os, `from os import system as s`
    makes s = os.system."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                out[a.asname or a.name] = f"{node.module}.{a.name}"
    return out


def _dotted(node: ast.AST, alias: dict[str, str]) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(alias.get(node.id, node.id))
        return ".".join(reversed(parts))
    return None


def _imports_and_calls(tree: ast.AST) -> tuple[set[str], set[str]]:
    """Every module imported and every name reached: called, or only taken (`s = os.system; s()`).
    Names come out after import aliases are resolved."""
    mods, calls = set(), set()
    alias = _aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module)
            mods.update(f"{node.module}.{a.name}" for a in node.names)
            if any(a.name == "*" for a in node.names):  # every name of the module, unnamed
                calls.add(f"from {node.module} import *(dynamic name)")
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            name = _dotted(node, alias)
            if name:
                calls.add(name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            calls.add(alias.get(node.id, node.id))
        if isinstance(node, ast.Call):
            name = _dotted(node.func, alias)
            if name and name in _DYNAMIC_ATTR | {f"builtins.{n}" for n in _DYNAMIC_ATTR}:
                arg = node.args[1] if len(node.args) > 1 else None
                if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                    calls.add(f"{name}(dynamic name)")  # getattr(x, 'ex' + 'ec') and getattr(x, name)
    return mods, calls


def _risky_name_uses(tree: ast.AST, names: set[str]) -> set[str]:
    return {n.id if isinstance(n, ast.Name) else n.attr for n in ast.walk(tree)
            if (isinstance(n, ast.Name) and n.id in names) or (isinstance(n, ast.Attribute) and n.attr in names)}


def _call_is_risky(call: str, risky: set[str]) -> bool:
    if call.endswith("(dynamic name)"):
        return True
    return any(call == r or (r.endswith("*") and call.startswith(r[:-1])) for r in risky)


def _strings(tree: ast.AST) -> set[str]:
    return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


# The names of dangerous functions, when they appear only as text (operator.attrgetter("_exit")(os)).
_RISKY_STRINGS = {"system", "popen", "_exit", "exec", "eval", "compile", "__import__", "execv", "execve", "execl",
                  "spawnl", "startfile", "kill", "abort", "fork", "subprocess", "importlib", "builtins", "modules",
                  "os.system", "os.popen", "os._exit", "sys.modules"}


def _external_refs(new: set[str], old: set[str]) -> list[str]:
    return sorted(s[:60] for s in new - old
                  if _EXTERNAL_RE.search(s) or _BLOB_RE.match(s) or s in _RISKY_STRINGS)


def _changed_lines(before: str, after: str) -> int:
    import difflib

    return sum(1 for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
               if line[:1] in "+-" and not line.startswith(("+++", "---")))


def check(originals: dict[str, str], changed: dict[str, str], allowed_paths: list[str],
          cfg: dict | None = None, allow_imports: list[str] | None = None) -> GateResult:
    """originals: path -> original content; changed: path -> patched content."""
    cfg = {**DEFAULTS, **(cfg or {})}
    violations: list[str] = []
    details: list[str] = []

    def flag(code: str, detail: str) -> None:
        if code not in violations:
            violations.append(code)
        details.append(f"{code}: {detail}")

    real = {p: c for p, c in changed.items() if c != originals.get(p)}
    if not real:
        flag("NO_CHANGE", "the edits produce an empty diff")
    if len(real) > cfg["max_files"]:
        flag("TOO_LARGE", f"{len(real)} files changed (max {cfg['max_files']})")
    total = 0
    risky_mods = set(cfg["risky_modules"]) - set(allow_imports or [])
    risky_calls = set(cfg["risky_calls"]) - set(allow_imports or [])
    risky_names = set(cfg["risky_names"]) - set(allow_imports or [])
    for path, after in real.items():
        before = originals.get(path, "")
        if _forbidden(path, cfg["forbidden_globs"]):
            flag("FORBIDDEN_PATH", f"{path} may not be edited")
        if path not in allowed_paths:
            flag("OUT_OF_SCOPE", f"{path} is not in the allowed files {allowed_paths}")
        total += _changed_lines(before, after)
        old_lines = set(before.splitlines())  # built once: per line it took seconds on a file of 5,000 lines
        added = [line for line in after.splitlines() if line not in old_lines]
        if any(SUPPRESS_RE.search(line) for line in added):
            flag("SUPPRESSES_CHECKS", f"{path} adds a check-suppression marker")
        if not path.endswith(".py"):
            continue
        # A UTF-8 BOM reaches here as U+FEFF, which ast.parse rejects on a str; Python itself accepts
        # the file. No benchmark file has one; Windows editors still write them (doc 17 part 4 §4).
        try:
            new_tree = ast.parse(after.removeprefix("﻿"))
        except SyntaxError as e:
            flag("SYNTAX_ERROR", f"{path}:{e.lineno}: {e.msg}")
            continue
        try:
            old_tree = ast.parse(before.removeprefix("﻿"))
        except SyntaxError:
            continue
        gone = _symbols(old_tree) - _symbols(new_tree)
        if gone:
            flag("DELETES_SYMBOL", f"{path} removes {sorted(gone)}")
        old_mods, old_calls = _imports_and_calls(old_tree)
        new_mods, new_calls = _imports_and_calls(new_tree)
        added_mods = {m for m in new_mods - old_mods
                      if any(m == r or m.startswith(r + ".") for r in risky_mods)}
        added_calls = {c for c in new_calls - old_calls if _call_is_risky(c, risky_calls)}
        added_names = _risky_name_uses(new_tree, risky_names) - _risky_name_uses(old_tree, risky_names)
        bad = sorted(added_mods | added_calls | added_names)
        if bad:
            flag("RISKY_IMPORT", f"{path} adds {bad}")
        refs = _external_refs(_strings(new_tree), _strings(old_tree))
        if refs:  # a fix has no business adding an address, an IP or an encoded blob
            flag("EXTERNAL_REFERENCE", f"{path} adds {refs}")
    if total > cfg["max_changed_lines"]:
        flag("TOO_LARGE", f"{total} changed lines (max {cfg['max_changed_lines']})")
    return GateResult(ok=not violations, violations=violations, details=details)
