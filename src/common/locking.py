# -*- coding: utf-8 -*-
"""跨平台文件锁：Windows 用 msvcrt，POSIX 用 fcntl；进程内防重入。"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from pathlib import Path

_HELD: set[str] = set()
_HELD_LOCK = threading.RLock()


def _key(path: Path) -> str:
    return os.path.normcase(str(path.resolve()))


class LockTimeout(TimeoutError):
    pass


class FileLock:
    """独占文件锁。锁文件保留在磁盘上，内容为持有者信息，便于排障。"""

    def __init__(self, path: str | Path, tag: str = "", timeout: float = 0.0,
                 poll: float = 0.05) -> None:
        self.path = Path(path)
        self.tag = tag
        self.timeout = max(0.0, float(timeout))
        self.poll = max(0.01, float(poll))
        self._fd: int | None = None

    @property
    def acquired(self) -> bool:
        return self._fd is not None

    def acquire(self) -> bool:
        key = _key(self.path)
        deadline = time.monotonic() + self.timeout
        while True:
            with _HELD_LOCK:
                if key not in _HELD:
                    if self._try_acquire(key):
                        return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(self.poll)

    def _try_acquire(self, key: str) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        try:
            fd = os.open(self.path, flags, 0o666)
        except OSError:
            return False
        try:
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\n")
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        try:
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            stamp = datetime.now().isoformat(timespec="seconds")
            os.write(fd, f"pid={os.getpid()} tag={self.tag} at={stamp}\n".encode("utf-8"))
        except OSError:
            pass
        self._fd = fd
        with _HELD_LOCK:
            _HELD.add(key)
        return True

    def release(self) -> None:
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        key = _key(self.path)
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            os.close(fd)
            with _HELD_LOCK:
                _HELD.discard(key)

    def __enter__(self) -> "FileLock":
        if not self.acquire():
            raise LockTimeout(f"无法获取文件锁：{self.path}（tag={self.tag}）")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()
