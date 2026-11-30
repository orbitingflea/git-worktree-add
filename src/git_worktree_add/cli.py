from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from pathlib import Path

from git_worktree_add import __version__
from git_worktree_add.dedupe import DedupeStats, dedupe_worktree
from git_worktree_add.git import list_worktrees, resolve_worktree_root, run_worktree_add


def _format_bytes(num_bytes: int) -> str:
    units = ("B", "KiB", "MiB", "GiB")
    value = float(num_bytes)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{num_bytes} B"


def _log_stats(target: Path, stats: DedupeStats) -> None:
    if not stats.supported:
        sys.stderr.write(
            f"git-worktree-add: reflink deduplication unsupported on {target}\n"
        )
        return
    sys.stderr.write(
        f"git-worktree-add: deduplicated {stats.files_deduped}/{stats.files_checked} files "
        f"({_format_bytes(stats.bytes_deduped)}) in {target}\n"
    )


def _run_dedupe_only(args: Sequence[str]) -> int:
    target: Path | None = None
    explicit_sources: list[Path] = []
    verbose = os.environ.get("GIT_WORKTREE_ADD_VERBOSE") == "1"
    idx = 0
    while idx < len(args):
        arg = args[idx]
        if arg == "--verbose":
            verbose = True
            idx += 1
        elif arg == "--source":
            if idx + 1 >= len(args):
                sys.stderr.write("git-worktree-add: --source requires a path\n")
                return 2
            explicit_sources.append(Path(args[idx + 1]))
            idx += 2
        elif arg.startswith("-"):
            sys.stderr.write(f"git-worktree-add: unknown option {arg}\n")
            return 2
        elif target is None:
            target = Path(arg)
            idx += 1
        else:
            sys.stderr.write(f"git-worktree-add: unexpected argument {arg}\n")
            return 2

    if target is None:
        sys.stderr.write(
            "usage: git-worktree-add --dedupe-only <worktree> [--source <path>] [--verbose]\n"
        )
        return 2
    if not target.is_dir():
        sys.stderr.write(f"git-worktree-add: directory not found: {target}\n")
        return 2

    worktree_root = resolve_worktree_root(target)
    if worktree_root is None:
        sys.stderr.write(f"git-worktree-add: not a git worktree: {target}\n")
        return 2

    sources = (
        explicit_sources
        if explicit_sources
        else [
            wt.path
            for wt in list_worktrees(cwd=worktree_root, clean_env=True)
            if not wt.is_bare
        ]
    )
    stats = dedupe_worktree(worktree_root, sources)
    if verbose:
        _log_stats(worktree_root, stats)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--version"]:
        sys.stdout.write(f"git-worktree-add {__version__}\n")
        return 0
    if args and args[0] == "--dedupe-only":
        return _run_dedupe_only(args[1:])

    before = list_worktrees()
    returncode = run_worktree_add(args)
    if returncode != 0:
        return returncode

    verbose = os.environ.get("GIT_WORKTREE_ADD_VERBOSE") == "1"
    try:
        after = list_worktrees()
        before_paths = {wt.path for wt in before}
        sources = [wt.path for wt in before if not wt.is_bare]
        added = [
            wt.path for wt in after if wt.path not in before_paths and not wt.is_bare
        ]
        for new_worktree in added:
            stats = dedupe_worktree(new_worktree, sources)
            if verbose:
                _log_stats(new_worktree, stats)
    except OSError as exc:
        if verbose:
            sys.stderr.write(f"git-worktree-add: deduplication skipped: {exc}\n")
    return 0


def entrypoint() -> None:
    raise SystemExit(main())
