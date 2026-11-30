from __future__ import annotations

import errno
import os
import subprocess
from pathlib import Path

import pytest

from git_worktree_add import dedupe
from git_worktree_add.git import WorktreeInfo, list_tracked_files, parse_worktree_list


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def test_parse_worktree_list() -> None:
    raw = (
        "worktree /tmp/repo\nbare\n\n"
        "worktree /tmp/wt with spaces\nHEAD abc\nbranch refs/heads/main\n\n"
    )
    parsed = parse_worktree_list(raw)
    assert parsed == [
        WorktreeInfo(path=Path(os.path.realpath("/tmp/repo")), is_bare=True),
        WorktreeInfo(path=Path(os.path.realpath("/tmp/wt with spaces")), is_bare=False),
    ]


def test_list_tracked_files_ignores_inherited_git_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare = tmp_path / "bare.git"
    wt = tmp_path / "wt"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init", "-b", "main")
    _git(seed, "config", "user.name", "Test")
    _git(seed, "config", "user.email", "test@example.com")
    (seed / "hello.txt").write_text("hello\n")
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "initial")
    _git(seed, "push", str(bare), "main")
    _git(bare, "worktree", "add", str(wt), "main")

    monkeypatch.setenv("GIT_DIR", str(bare))
    assert list_tracked_files(wt) == ["hello.txt"]


def test_dedupe_file_skips_empty_mismatch_symlink_and_hardlink(tmp_path: Path) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.write_bytes(b"")
    b.write_bytes(b"")
    assert dedupe.dedupe_file(a, b).status == "skipped"

    a.write_bytes(b"short")
    b.write_bytes(b"longer-content")
    assert dedupe.dedupe_file(a, b).status == "skipped"

    link = tmp_path / "link"
    link.symlink_to(a)
    assert dedupe.dedupe_file(a, link).status == "skipped"

    hard = tmp_path / "hard"
    os.link(a, hard)
    assert dedupe.dedupe_file(a, hard).status == "skipped"


def test_dedupe_file_reports_unsupported_and_cross_device_errnos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.write_bytes(b"payload")
    b.write_bytes(b"payload")

    def raise_eopnotsupp(
        src_fd: int, dst_fd: int, offset: int, length: int
    ) -> tuple[int, int]:
        raise OSError(errno.EOPNOTSUPP, "not supported")

    monkeypatch.setattr(dedupe, "_ioctl_dedupe", raise_eopnotsupp)
    assert dedupe.dedupe_file(a, b).status == "unsupported"

    def raise_exdev(
        src_fd: int, dst_fd: int, offset: int, length: int
    ) -> tuple[int, int]:
        raise OSError(errno.EXDEV, "cross-device")

    monkeypatch.setattr(dedupe, "_ioctl_dedupe", raise_exdev)
    assert dedupe.dedupe_file(a, b).status == "cross_device"


def test_dedupe_file_loops_across_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.write_bytes(b"x" * 25)
    b.write_bytes(b"x" * 25)

    calls: list[tuple[int, int]] = []

    def fake_ioctl(
        src_fd: int, dst_fd: int, offset: int, length: int
    ) -> tuple[int, int]:
        calls.append((offset, length))
        return (length, dedupe.FILE_DEDUPE_RANGE_SAME)

    monkeypatch.setattr(dedupe, "_CHUNK_BYTES", 10)
    monkeypatch.setattr(dedupe, "_ioctl_dedupe", fake_ioctl)
    result = dedupe.dedupe_file(a, b)
    assert result.status == "deduped"
    assert result.bytes_deduped == 25
    assert calls == [(0, 10), (10, 10), (20, 5)]


def test_dedupe_file_reports_differs_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.write_bytes(b"aaaa")
    b.write_bytes(b"bbbb")

    def fake_ioctl(
        src_fd: int, dst_fd: int, offset: int, length: int
    ) -> tuple[int, int]:
        return (0, dedupe.FILE_DEDUPE_RANGE_DIFFERS)

    monkeypatch.setattr(dedupe, "_ioctl_dedupe", fake_ioctl)
    result = dedupe.dedupe_file(a, b)
    assert result.status == "differs"
    assert result.bytes_deduped == 0


def test_dedupe_worktree_falls_through_cross_device_and_third_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    wt = tmp_path / "wt"
    src1 = tmp_path / "src1"
    src2 = tmp_path / "src2"
    src3 = tmp_path / "src3"
    for folder in (repo, src1, src2, src3):
        folder.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    for idx in range(3):
        (repo / f"f{idx}.txt").write_text(f"content-{idx}\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    _git(repo, "worktree", "add", str(wt), "-b", "feat")

    src1_calls = 0

    def fake_dedupe_file(src: Path, dst: Path) -> dedupe.FileDedupeResult:
        nonlocal src1_calls
        if src.parent == src1.resolve():
            src1_calls += 1
            return dedupe.FileDedupeResult(status="unsupported")
        if src.parent == src2.resolve():
            return dedupe.FileDedupeResult(status="cross_device")
        return dedupe.FileDedupeResult(status="deduped", bytes_deduped=10)

    monkeypatch.setattr(dedupe, "dedupe_file", fake_dedupe_file)
    stats = dedupe.dedupe_worktree(wt, [src1, src2, src3], workers=1)
    assert stats.supported
    assert stats.files_deduped == 3
    assert stats.bytes_deduped == 30
    assert src1_calls == 1


def test_dedupe_worktree_stops_early_when_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    wt = tmp_path / "wt"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    for idx in range(5):
        (repo / f"f{idx}.txt").write_text(f"content-{idx}\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    _git(repo, "worktree", "add", str(wt), "-b", "feat")

    calls = 0

    def fake_dedupe_file(src: Path, dst: Path) -> dedupe.FileDedupeResult:
        nonlocal calls
        calls += 1
        return dedupe.FileDedupeResult(status="unsupported")

    monkeypatch.setattr(dedupe, "dedupe_file", fake_dedupe_file)
    stats = dedupe.dedupe_worktree(wt, [repo], workers=1)
    assert not stats.supported
    assert calls == 1
