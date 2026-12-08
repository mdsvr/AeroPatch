"""Path validation shared by the edit engine and (later) the MCP boundary (doc 06 §4)."""

from __future__ import annotations

import re
from pathlib import Path


class PathError(ValueError):
    pass


# Windows device names are reserved with or without an extension (CON, nul.py, COM1.txt).
_RESERVED = re.compile(r"^(?:con|prn|aux|nul|conin\$|conout\$|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])$",
                       re.IGNORECASE)
_SHORT_NAME = re.compile(r"^[^~.]{1,8}~\d+(?:\..*)?$")  # 8.3 aliases such as PROGRA~1


def _bad_part(part: str) -> str | None:
    if part in ("", ".", ".."):
        return "empty, '.' and '..' parts are not allowed"
    if any(c in part for c in '<>:"|?*\\') or any(ord(c) < 32 for c in part):
        return "a stream (':'), a backslash, a wildcard or a control character"
    if part.endswith((".", " ")):
        return "Windows drops a trailing dot or space, so it names another file"
    if _RESERVED.match(part.split(".", 1)[0]):
        return "a reserved device name"
    if _SHORT_NAME.match(part):
        return "an 8.3 short name"
    return None


def safe_join(root: Path, rel: str) -> Path:
    """Resolve `rel` inside `root`; reject absolute paths, traversal and symlink escapes, and the
    Windows spellings that name something else (alternate data streams, device names, 8.3 aliases,
    trailing dots and spaces)."""
    if not rel or rel.startswith(("/", "\\")) or (len(rel) > 1 and rel[1] == ":"):
        raise PathError(f"path must be repo-relative: {rel!r}")
    for part in rel.split("/"):
        why = _bad_part(part)
        if why:
            raise PathError(f"unsafe path {rel!r}: {why}")
    root = root.resolve()
    candidate = (root / rel).resolve()
    if candidate != root and root not in candidate.parents:
        raise PathError(f"path escapes the repository: {rel!r}")
    # Reject symlinks anywhere along the way, even ones that point back inside.
    probe = root
    for part in Path(rel).parts:
        probe = probe / part
        if probe.is_symlink():
            raise PathError(f"symlinks are not allowed: {rel!r}")
    return candidate


def check_under_roots(path: Path, roots: list[Path]) -> Path:
    resolved = path.resolve()
    for root in roots:
        root = root.resolve()
        if resolved == root or root in resolved.parents:
            return resolved
    raise PathError(f"{path} is not under an allowlisted root")
