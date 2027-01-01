"""Cross-process lock for coordinating MT5 launch attempts.

The lock file is deliberately persistent: the OS releases the byte-range lock
when a process exits, so a crash cannot leave a permanently-held stale lock.
"""

from __future__ import annotations

import math
import os
import sys
import time
from pathlib import Path
from typing import IO


class LaunchLockError(RuntimeError):
    """Raised when another process currently owns the launch lock."""


class LaunchLock:
    def __init__(self, lock_path: Path, timeout: float = 0.0) -> None:
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout < 0
        ):
            raise ValueError("timeout must be a finite non-negative number")
        self.path = Path(lock_path)
        self.timeout = timeout
        self._file: IO[bytes] | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = self.path.open("a+b")
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"0")
            stream.flush()
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                stream.seek(0)
                if sys.platform == "win32":
                    import msvcrt

                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._file = stream
                return
            except (OSError, BlockingIOError) as error:
                if time.monotonic() >= deadline:
                    stream.close()
                    raise LaunchLockError("mt5.launch.already_in_progress") from error
                time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))

    def release(self) -> None:
        stream, self._file = self._file, None
        if stream is None:
            return
        try:
            stream.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        finally:
            stream.close()

    def __enter__(self) -> LaunchLock:
        self.acquire()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.release()
