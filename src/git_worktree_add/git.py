from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_LOCAL_GIT_ENV_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)


@dataclass(frozen=True, slots=True)
class WorktreeInfo:
    path: Path
    is_bare: bool = False


def _clean_git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _LOCAL_GIT_ENV_VARS}


def parse_worktree_list(raw: str) -> list[WorktreeInfo]:
    worktrees: list[WorktreeInfo] = []
    current_path: Path | None = None
    is_bare = False
    for line in raw.splitlines():
        if not line:
            if current_path is not None:
                worktrees.append(WorktreeInfo(path=current_path, is_bare=is_bare))
                current_path = None
                is_bare = False
            continue
        if line.startswith("worktree "):
            current_path = Path(os.path.realpath(line[len("worktree ") :]))
        elif line == "bare":
            is_bare = True
    if current_path is not None:
        worktrees.append(WorktreeInfo(path=current_path, is_bare=is_bare))
    return worktrees


def list_worktrees(
    cwd: Path | None = None, *, clean_env: bool = False
) -> list[WorktreeInfo]:
    result = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        cwd=cwd,
        env=_clean_git_env() if clean_env else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return []
    return parse_worktree_list(result.stdout)


def resolve_worktree_root(path: Path) -> Path | None:
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=path,
        env=_clean_git_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    output = result.stdout.strip()
    return Path(os.path.realpath(output)) if output else None


def list_tracked_files(worktree: Path) -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=worktree,
        env=_clean_git_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode != 0:
        return []
    return [os.fsdecode(item) for item in result.stdout.split(b"\x00") if item]


def run_worktree_add(args: Sequence[str], cwd: Path | None = None) -> int:
    completed = subprocess.run(["git", "worktree", "add", *args], cwd=cwd, check=False)
    return completed.returncode
