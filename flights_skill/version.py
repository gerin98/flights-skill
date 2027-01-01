"""Identify the code loaded by a long-running Flights process."""

from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess

from . import __version__


NAME = "flights-skill"
_ROOT = Path(__file__).resolve().parent.parent
_RUNTIME_FILES = ("pyproject.toml", "uv.lock", ".python-version", "launch-mcp.sh")


def _source_id(root):
    """Distinguish edits between commits, including in copies without Git."""
    try:
        sources = sorted((root / "flights_skill").rglob("*.py"))
        if not sources:
            return None
        sources.extend(sorted(path for path in (root / "flights_skill/ui").glob("*")
                              if path.suffix in {".html", ".js", ".css"}))
        sources.extend(root / name for name in _RUNTIME_FILES if (root / name).is_file())
        digest = sha256()
        for path in sources:
            digest.update(path.relative_to(root).as_posix().encode() + b"\0")
            digest.update(sha256(path.read_bytes()).digest())
        return digest.hexdigest()[:12]
    except OSError:
        return None


def _revision(root):
    """Read the local checkout only, without depending on Git being installed."""
    if not (root / ".git").exists():
        return None, None
    try:
        status = subprocess.run(
            ["git", "--no-optional-locks", "status", "--porcelain=v2", "--branch",
             "--no-ahead-behind", "--untracked-files=normal", "--", "flights_skill",
             *_RUNTIME_FILES],
            cwd=root, env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            check=True, timeout=2, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None, None
    match = re.search(rb"^# branch\.oid ([0-9a-f]{40}|[0-9a-f]{64})$", status, re.MULTILINE)
    if not match:
        return None, None
    dirty = any(not line.startswith(b"# ") for line in status.splitlines())
    return match[1][:12].decode("ascii"), dirty


def _build_version(revision, dirty, source_id):
    parts = [f"g{revision}"] if revision else []
    if dirty:
        parts.append("dirty")
    if source_id:
        parts.append(f"s{source_id}")
    return __version__ + ("+" + ".".join(parts) if parts else "")


# Snapshot files before Git or the search imports can delay startup. An edit
# during either step should make get_version recommend a restart.
_SOURCE_ID = _source_id(_ROOT)
_REVISION, _DIRTY = _revision(_ROOT)
VERSION = _build_version(_REVISION, _DIRTY, _SOURCE_ID)


def get_version():
    """Report the startup build and whether the files on disk have since changed."""
    current = _source_id(_ROOT)
    changed = current != _SOURCE_ID if current and _SOURCE_ID else None
    return {
        "name": NAME, "version": VERSION, "release": __version__,
        "git_revision": _REVISION, "dirty": _DIRTY, "source_id": _SOURCE_ID,
        "restart_required": changed,
    }
