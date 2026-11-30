from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class WorktreeInfo:
    path: Path
    is_bare: bool = False


def parse_worktree_list_z(raw: bytes) -> list[WorktreeInfo]:
    worktrees: list[WorktreeInfo] = []
    current_path: Path | None = None
    is_bare = False
    for token in raw.split(b"\x00"):
        if not token:
            if current_path is not None:
                worktrees.append(WorktreeInfo(path=current_path, is_bare=is_bare))
                current_path = None
                is_bare = False
            continue
        if token.startswith(b"worktree "):
            raw_path = os.fsdecode(token[len(b"worktree ") :])
            current_path = Path(os.path.realpath(raw_path))
        elif token == b"bare":
            is_bare = True
    if current_path is not None:
        worktrees.append(WorktreeInfo(path=current_path, is_bare=is_bare))
    return worktrees


def list_worktrees(cwd: Path | None = None) -> list[WorktreeInfo]:
    result = subprocess.run(
        ["git", "worktree", "list", "--porcelain", "-z"],
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode != 0:
        return []
    return parse_worktree_list_z(result.stdout)


def list_tracked_files(worktree: Path) -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=worktree,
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
