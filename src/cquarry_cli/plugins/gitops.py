"""The git seam: every registry git operation is a ``git`` binary spawn.

The closed dependency set holds (no git library); the standard subprocess
seam applies (text mode decodes with errors="replace"; the AST tripwire in
tests/test_scripts.py enforces the blanket). Commands run with a hard
timeout so a wedged remote can never hang the verb.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

GIT_TIMEOUT = 120


class GitError(RuntimeError):
    """A git operation failed; the message carries the command and stderr."""


def _run(args: list[str], cwd: Path | None = None) -> str:
    cmd = ["git", *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=GIT_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GitError(f"{' '.join(cmd)} failed: {e}") from e
    if proc.returncode != 0:
        raise GitError(
            f"{' '.join(cmd)} exited {proc.returncode}: "
            f"{(proc.stderr or proc.stdout).strip()}"
        )
    return proc.stdout.strip()


def clone(url: str, dest: Path) -> str:
    """Clone ``url`` into ``dest`` (must not exist); returns the HEAD sha."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    # The `--` keeps a URL that begins with `-` (an option-like path) from
    # parsing as a git option.
    _run(["clone", "--quiet", "--", url, str(dest)])
    return _run(["rev-parse", "HEAD"], cwd=dest)


def origin_url(path: Path) -> str:
    root = _run(["rev-parse", "--show-toplevel"], cwd=path)
    if Path(root).resolve() != path.resolve():
        raise GitError(f"{path} is not a repository root")
    return _run(["config", "--local", "--get", "remote.origin.url"], cwd=path)


def fetch(path: Path) -> None:
    _run(["fetch", "--quiet", "origin"], cwd=path)


def sync(path: Path) -> str:
    """Fetch and move the clone's working tree to the fetched state.

    A registry-managed clone has no local work of its own, and a bare
    ``fetch`` never touches the checked-out files -- the tree would stay
    stale while HEAD reported progress. The sync is fetch plus a hard
    reset to FETCH_HEAD, then the new HEAD sha.
    """
    fetch(path)
    _run(["reset", "--hard", "--quiet", "FETCH_HEAD"], cwd=path)
    return head_commit(path)


def head_commit(path: Path) -> str:
    return _run(["rev-parse", "HEAD"], cwd=path)


def reset_to(path: Path, commit: str) -> None:
    """Move the clone's working tree back to ``commit`` (the update flow's
    rollback: a declined or failed re-gate puts the OLD payload back on
    disk, so 'the old payload stays installed' stays true). Registry
    clones hold no local work of their own, same contract as sync."""
    _run(["reset", "--hard", "--quiet", commit], cwd=path)


def is_repo(path: Path) -> bool:
    try:
        _run(["rev-parse", "--is-inside-work-tree"], cwd=path)
        return True
    except GitError:
        return False


def slug_for(url: str) -> str:
    """A cache-directory slug from a git URL or local path's basename."""
    if "://" in url:
        url = urlsplit(url).path
    tail = url.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    slug = re.sub(r"[^A-Za-z0-9_.-]", "-", tail.removesuffix(".git"))
    return slug if slug and slug not in (".", "..") else "source"
