"""Server config block required by POST /alpha/generate."""

from __future__ import annotations

import asyncio
import os
import subprocess
from datetime import date
from pathlib import Path

EXCLUDED = {
    "node_modules",
    "dist",
    "build",
    ".git",
    ".svn",
    ".hg",
    "coverage",
    ".nyc_output",
    ".cache",
    "tmp",
    "temp",
    ".next",
    ".nuxt",
    "out",
}

GIT_TIMEOUT_S = 2.0


async def _git(args: list[str], cwd: str) -> str:
    def _run() -> str:
        try:
            result = subprocess.run(
                ["git", *args],
                cwd=cwd,
                timeout=GIT_TIMEOUT_S,
                capture_output=True,
                text=True,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        return result.stdout.strip() if result.returncode == 0 else ""

    return await asyncio.to_thread(_run)


def _read_structure(cwd: str) -> list[str]:
    try:
        entries = os.listdir(cwd)
    except OSError:
        return []
    return sorted(
        name for name in entries if not name.startswith(".") and name not in EXCLUDED
    )


async def _resolve_main_branch(cwd: str) -> str:
    symbolic = await _git(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd)
    if symbolic:
        return symbolic.replace("origin/", "", 1)
    branches = await _git(["branch", "-r"], cwd)
    if "origin/main" in branches:
        return "main"
    if "origin/master" in branches:
        return "master"
    return "main"


async def build_server_config(cwd: str | None = None) -> dict:
    cwd = cwd or os.getcwd()
    structure = await asyncio.to_thread(_read_structure, cwd)
    today = date.today().isoformat()
    environment = "win32" if os.name == "nt" else "darwin" if os.uname().sysname == "Darwin" else "linux"

    git_dir = await _git(["rev-parse", "--git-dir"], cwd)
    if not git_dir:
        return {
            "workingDir": cwd,
            "date": today,
            "environment": environment,
            "structure": structure,
            "isGitRepo": False,
            "currentBranch": "",
            "mainBranch": "",
            "gitStatus": "",
            "recentCommits": [],
        }

    current_branch, main_branch, git_status, log = await asyncio.gather(
        _git(["branch", "--show-current"], cwd),
        _resolve_main_branch(cwd),
        _git(["status", "--porcelain"], cwd),
        _git(["log", "--oneline", "-3"], cwd),
    )

    return {
        "workingDir": cwd,
        "date": today,
        "environment": environment,
        "structure": structure,
        "isGitRepo": True,
        "currentBranch": current_branch,
        "mainBranch": main_branch,
        "gitStatus": git_status or "Working tree clean",
        "recentCommits": log.splitlines() if log else [],
    }


class ServerConfigCache:
    """The upstream validates this on every request; rebuilding costs git calls."""

    def __init__(self, cwd: str, ttl_s: float = 30.0):
        self._cwd = cwd
        self._ttl = ttl_s
        self._value: dict | None = None
        self._built_at = 0.0
        self._lock = asyncio.Lock()

    async def get(self) -> dict:
        import time

        async with self._lock:
            now = time.monotonic()
            if self._value is not None and (now - self._built_at) < self._ttl:
                return self._value
            self._value = await build_server_config(self._cwd)
            self._built_at = now
            return self._value
