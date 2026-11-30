from __future__ import annotations

import errno
import os
import stat
import struct
import sys
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from git_worktree_add.git import list_tracked_files

# Linux _IOWR(0x94, 54, struct file_dedupe_range) with 24-byte header + 32-byte info entry.
FIDEDUPERANGE = 0xC0189436
FILE_DEDUPE_RANGE_SAME = 0
FILE_DEDUPE_RANGE_DIFFERS = 1
_DEDUPE_STRUCT = struct.Struct("=QQHHIqQQiI")
_CHUNK_BYTES = 16 * 1024 * 1024
_UNSUPPORTED_ERRNOS = frozenset(
    code
    for name in ("EOPNOTSUPP", "ENOTSUP", "ENOTTY", "ENOSYS")
    if (code := getattr(errno, name, None)) is not None
)
_EXDEV = getattr(errno, "EXDEV", None)
_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)


@dataclass(frozen=True, slots=True)
class FileDedupeResult:
    status: str
    bytes_deduped: int = 0


@dataclass(frozen=True, slots=True)
class DedupeStats:
    files_checked: int
    files_deduped: int
    bytes_deduped: int
    supported: bool = True


def _ioctl_dedupe(
    src_fd: int, dst_fd: int, offset: int, length: int
) -> tuple[int, int]:
    import fcntl

    buf = bytearray(
        _DEDUPE_STRUCT.pack(offset, length, 1, 0, 0, dst_fd, offset, 0, 0, 0)
    )
    fcntl.ioctl(src_fd, FIDEDUPERANGE, buf, True)
    _, _, _, _, _, _, _, bytes_deduped, status, _ = _DEDUPE_STRUCT.unpack(buf)
    return bytes_deduped, status


def dedupe_file(src_path: Path, dst_path: Path) -> FileDedupeResult:
    if sys.platform != "linux":
        return FileDedupeResult(status="unsupported")
    try:
        src_st = os.lstat(src_path)
        dst_st = os.lstat(dst_path)
    except OSError:
        return FileDedupeResult(status="skipped")

    if not (stat.S_ISREG(src_st.st_mode) and stat.S_ISREG(dst_st.st_mode)):
        return FileDedupeResult(status="skipped")
    if src_st.st_size == 0 or src_st.st_size != dst_st.st_size:
        return FileDedupeResult(status="skipped")
    if src_st.st_dev == dst_st.st_dev and src_st.st_ino == dst_st.st_ino:
        return FileDedupeResult(status="skipped")

    try:
        src_fd = os.open(src_path, _OPEN_FLAGS)
    except OSError:
        return FileDedupeResult(status="skipped")
    try:
        try:
            dst_fd = os.open(dst_path, _OPEN_FLAGS)
        except OSError:
            return FileDedupeResult(status="skipped")
        try:
            total_deduped = 0
            offset = 0
            size = src_st.st_size
            while offset < size:
                chunk = min(_CHUNK_BYTES, size - offset)
                try:
                    deduped, status = _ioctl_dedupe(src_fd, dst_fd, offset, chunk)
                except OSError as exc:
                    if exc.errno == _EXDEV:
                        return FileDedupeResult(status="cross_device")
                    if exc.errno in _UNSUPPORTED_ERRNOS:
                        return FileDedupeResult(status="unsupported")
                    return FileDedupeResult(status="skipped")
                if status == FILE_DEDUPE_RANGE_DIFFERS:
                    return FileDedupeResult(
                        status="differs", bytes_deduped=total_deduped
                    )
                if status < 0:
                    if -status == _EXDEV:
                        return FileDedupeResult(status="cross_device")
                    if -status in _UNSUPPORTED_ERRNOS:
                        return FileDedupeResult(status="unsupported")
                    return FileDedupeResult(
                        status="skipped", bytes_deduped=total_deduped
                    )
                if deduped <= 0:
                    break
                total_deduped += deduped
                offset += deduped
            if total_deduped > 0:
                return FileDedupeResult(status="deduped", bytes_deduped=total_deduped)
            return FileDedupeResult(status="skipped")
        finally:
            os.close(dst_fd)
    finally:
        os.close(src_fd)


def _candidate_sources(target: Path, sources: Sequence[Path]) -> list[Path]:
    target_real = Path(os.path.realpath(target))
    result: list[Path] = []
    seen: set[Path] = {target_real}
    for source in sources:
        source_real = Path(os.path.realpath(source))
        if source_real in seen:
            continue
        seen.add(source_real)
        if source_real.is_dir():
            result.append(source_real)
    return result


def dedupe_worktree(
    target: Path,
    sources: Sequence[Path],
    *,
    workers: int | None = None,
) -> DedupeStats:
    if sys.platform != "linux":
        return DedupeStats(
            files_checked=0, files_deduped=0, bytes_deduped=0, supported=False
        )

    candidate_sources = _candidate_sources(target, sources)
    if not candidate_sources:
        return DedupeStats(
            files_checked=0, files_deduped=0, bytes_deduped=0, supported=True
        )

    rel_paths = list_tracked_files(target)
    if not rel_paths:
        return DedupeStats(
            files_checked=0, files_deduped=0, bytes_deduped=0, supported=True
        )

    stop_all = threading.Event()
    source_failures: dict[Path, str] = {}
    failures_lock = threading.Lock()
    target_root = Path(os.path.realpath(target))

    def process(rel_path: str) -> tuple[int, int, int]:
        if stop_all.is_set():
            return (0, 0, 0)
        dst_path = target_root / rel_path
        for source_root in candidate_sources:
            if stop_all.is_set():
                return (0, 0, 0)
            with failures_lock:
                if source_root in source_failures:
                    continue
            outcome = dedupe_file(source_root / rel_path, dst_path)
            if outcome.status in ("unsupported", "cross_device"):
                with failures_lock:
                    source_failures[source_root] = outcome.status
                    if len(source_failures) == len(candidate_sources):
                        stop_all.set()
                continue
            if outcome.status == "deduped":
                return (1, 1, outcome.bytes_deduped)
        return (1, 0, 0)

    max_workers = workers if workers is not None else min(8, os.cpu_count() or 4)
    checked = 0
    deduped_files = 0
    deduped_bytes = 0
    if max_workers <= 1 or len(rel_paths) < 32:
        for rel_path in rel_paths:
            c, f, b = process(rel_path)
            checked += c
            deduped_files += f
            deduped_bytes += b
            if stop_all.is_set():
                break
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            for c, f, b in pool.map(process, rel_paths):
                checked += c
                deduped_files += f
                deduped_bytes += b

    all_unsupported = len(source_failures) == len(candidate_sources) and all(
        reason == "unsupported" for reason in source_failures.values()
    )
    return DedupeStats(
        files_checked=checked,
        files_deduped=deduped_files,
        bytes_deduped=deduped_bytes,
        supported=not all_unsupported,
    )
