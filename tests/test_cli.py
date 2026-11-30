from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from git_worktree_add import cli, dedupe


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _init_repo(repo: Path) -> None:
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "keep.txt").write_bytes(b"k" * 8192)
    (repo / "dirty.txt").write_bytes(b"original-content\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--version"]) == 0
    assert capsys.readouterr().out.startswith("git-worktree-add ")


def test_cli_creates_worktree_and_keeps_dirty_files_isolated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    wt = tmp_path / "wt-feat"
    _init_repo(repo)
    (repo / "dirty.txt").write_bytes(b"uncommitted-edit\n")
    (repo / "untracked.txt").write_bytes(b"secret\n")

    seen_targets: list[tuple[Path, list[Path]]] = []
    real_dedupe = dedupe.dedupe_worktree

    def spy_dedupe(target: Path, sources: list[Path]) -> dedupe.DedupeStats:
        seen_targets.append((target, list(sources)))
        return real_dedupe(target, sources)

    monkeypatch.chdir(repo)
    monkeypatch.setattr(cli, "dedupe_worktree", spy_dedupe)
    monkeypatch.setenv("GIT_WORKTREE_ADD_VERBOSE", "1")

    rc = cli.main([str(wt), "-b", "feat/demo"])
    assert rc == 0
    assert wt.is_dir()
    assert (wt / "dirty.txt").read_bytes() == b"original-content\n"
    assert not (wt / "untracked.txt").exists()
    assert len(seen_targets) == 1
    assert seen_targets[0][0] == wt.resolve()
    assert repo.resolve() in seen_targets[0][1]


def test_cli_propagates_git_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    monkeypatch.chdir(repo)
    rc = cli.main([str(tmp_path / "wt-bad"), "nonexistent-ref-xyz"])
    assert rc != 0


def test_dedupe_only_mode(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = tmp_path / "repo"
    wt = tmp_path / "wt-existing"
    _init_repo(repo)
    _git(repo, "worktree", "add", str(wt), "-b", "existing")

    rc = cli.main(["--dedupe-only", str(wt), "--verbose"])
    assert rc == 0
    assert "git-worktree-add:" in capsys.readouterr().err


def test_dedupe_only_mode_resolves_subdirectory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    wt = tmp_path / "wt-existing"
    _init_repo(repo)
    sub = repo / "sub"
    sub.mkdir()
    (sub / "nested.txt").write_bytes(b"n" * 4096)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add subdir")
    _git(repo, "worktree", "add", str(wt), "-b", "existing")

    seen: list[tuple[Path, list[Path]]] = []
    real_dedupe = dedupe.dedupe_worktree

    def spy_dedupe(target: Path, sources: list[Path]) -> dedupe.DedupeStats:
        seen.append((target, list(sources)))
        return real_dedupe(target, sources)

    monkeypatch.setattr(cli, "dedupe_worktree", spy_dedupe)
    rc = cli.main(["--dedupe-only", str(wt / "sub")])
    assert rc == 0
    assert len(seen) == 1
    assert seen[0][0] == wt.resolve()


def test_dedupe_only_usage_errors(tmp_path: Path) -> None:
    assert cli.main(["--dedupe-only"]) == 2
    assert cli.main(["--dedupe-only", str(tmp_path / "missing")]) == 2
    assert cli.main(["--dedupe-only", str(tmp_path)]) == 2
    assert cli.main(["--dedupe-only", str(tmp_path), "--source"]) == 2
    assert cli.main(["--dedupe-only", str(tmp_path), "--unknown"]) == 2
