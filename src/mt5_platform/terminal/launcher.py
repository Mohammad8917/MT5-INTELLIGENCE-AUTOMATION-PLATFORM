"""Explicit, guarded MT5 terminal process launch; never submits trade commands."""

from __future__ import annotations

import hashlib
import math
import os

# SEC-EXC-001: argv-only Popen with shell=False; see docs/SECURITY-EXCEPTIONS.md.
import subprocess  # nosec B404
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import processes, window_identity
from .single_instance import LaunchLock, LaunchLockError


class TerminalLaunchError(RuntimeError):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


@dataclass(frozen=True, slots=True)
class LaunchResult:
    executable: Path
    pid: int
    started_at_monotonic: float
    reused_existing: bool
    process_stamp: int | None = None


ProcessLister = Callable[[], dict[int, str]]
ProcessStarter = Callable[..., subprocess.Popen[bytes]]


class TerminalLauncher:
    def __init__(
        self,
        lock_dir: Path,
        process_lister: ProcessLister | None = None,
        process_starter: ProcessStarter = subprocess.Popen,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        process_stamper: Callable[[int], int | None] = processes.process_stamp,
    ) -> None:
        self.lock_dir = Path(lock_dir)
        self.process_lister = process_lister or processes.running_executables
        self.process_starter = process_starter
        self.monotonic = monotonic
        self.sleep = sleep
        self.process_stamper = process_stamper

    @staticmethod
    def _matching_pids(executable: Path, processes_by_pid: dict[int, str]) -> list[int]:
        target = processes.normalize(Path(executable).resolve())
        return sorted(
            pid
            for pid, path in processes_by_pid.items()
            if processes.normalize(Path(path).resolve()) == target
        )

    def launch(
        self,
        executable: Path,
        *,
        portable: bool = False,
        startup_timeout: float = 10.0,
    ) -> LaunchResult:
        target = Path(executable).expanduser().resolve()
        if not target.is_file() or target.name.lower() != "terminal64.exe":
            raise TerminalLaunchError("mt5.launch.invalid_executable")
        if not isinstance(portable, bool):
            raise ValueError("portable must be a boolean")
        if (
            isinstance(startup_timeout, bool)
            or not isinstance(startup_timeout, (int, float))
            or not math.isfinite(startup_timeout)
            or startup_timeout <= 0
        ):
            raise ValueError("startup_timeout must be finite and positive")

        lock_digest = hashlib.sha256(processes.normalize(target).encode("utf-8"))
        lock_name = f"{lock_digest.hexdigest()}.lock"
        lock = LaunchLock(self.lock_dir / lock_name)
        try:
            with lock:
                existing = self._matching_pids(target, self.process_lister())
                if existing:
                    if len(existing) != 1:
                        raise TerminalLaunchError("mt5.launch.ambiguous_instances")
                    return LaunchResult(
                        target,
                        existing[0],
                        self.monotonic(),
                        True,
                        self.process_stamper(existing[0]),
                    )

                command = [str(target)]
                if portable:
                    command.append("/portable")
                flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
                try:
                    process = self.process_starter(
                        command,
                        cwd=str(target.parent),
                        close_fds=True,
                        creationflags=flags,
                        shell=False,
                    )
                except OSError as error:
                    raise TerminalLaunchError("mt5.launch.process_start_failed") from error

                deadline = self.monotonic() + startup_timeout
                while self.monotonic() < deadline:
                    if process.poll() is not None:
                        raise TerminalLaunchError("mt5.launch.process_exited_early")
                    pids = self._matching_pids(target, self.process_lister())
                    if len(pids) > 1:
                        raise TerminalLaunchError("mt5.launch.ambiguous_instances")
                    if process.pid in pids:
                        window_identity.remember_launch(target, process)
                        return LaunchResult(
                            target,
                            process.pid,
                            self.monotonic(),
                            False,
                            self.process_stamper(process.pid),
                        )
                    self.sleep(0.05)
                raise TerminalLaunchError("mt5.launch.startup_timeout")
        except LaunchLockError as error:
            raise TerminalLaunchError(error.args[0]) from error
