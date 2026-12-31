"""Host-local file lock and private-file helpers that work on Linux, macOS and Windows.

``operations.py`` and ``resolve_answered.py`` imported ``fcntl`` at the top, so every MAROON command
failed with ModuleNotFoundError on Windows. This module is the one place that knows the platform.
The lock is advisory and covers this host only: it is not a federation lease.
"""
from __future__ import annotations

from contextlib import contextmanager
import errno
import os
import time

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

RETRY_SECONDS = 0.05


def _acquire_windows(fd):
    """Wait like flock(LOCK_EX). LK_LOCK gives up after ten tries, so poll the non-blocking call."""
    while True:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EDEADLK):
                raise
        time.sleep(RETRY_SECONDS)


@contextmanager
def exclusive(fd):
    """Hold the exclusive lock on an open descriptor for the length of the block."""
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX)
    else:
        _acquire_windows(fd)
    try:
        yield
    finally:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
        else:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


def open_nofollow(path, flags, mode=0o600):
    """os.open that refuses a symlink. Windows has no O_NOFOLLOW, so check the name around the open."""
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is not None:
        return os.open(path, flags | nofollow, mode)
    if os.path.islink(path):
        raise OSError(errno.ELOOP, "refusing a symlink", str(path))
    fd = os.open(path, flags | getattr(os, "O_BINARY", 0), mode)
    try:
        if os.path.islink(path) or not os.path.samestat(os.fstat(fd), os.lstat(path)):
            raise OSError(errno.ELOOP, "file was replaced while opening", str(path))
    except BaseException:
        os.close(fd)
        raise
    return fd


def sync_directory(path):
    """Make a rename durable. Windows cannot open a directory for fsync; os.replace is atomic there."""
    directory_flag = getattr(os, "O_DIRECTORY", None)
    if directory_flag is None:
        return
    fd = os.open(path, os.O_RDONLY | directory_flag)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
