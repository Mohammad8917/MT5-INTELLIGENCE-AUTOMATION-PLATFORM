"""End-to-end orchestration of local MT5 launch, verification and window control."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from . import processes
from .contracts import ConnectionSnapshot, DataFreshness, WindowState
from .launcher import LaunchResult, TerminalLauncher
from .supervisor import ConnectionSupervisor
from .window_state import (
    TerminalObservation,
    WindowObservation,
    inspect_terminal_status,
)
from .windows import TerminalWindows


class WindowController(Protocol):
    def identify(self, login: int, server: str = "") -> None: ...
    def attach(self, terminal_path: str | Path | None = None) -> None: ...
    def activate_and_maximize(
        self, timeout_seconds: float = 3.0
    ) -> WindowObservation: ...
    def stop(self) -> None: ...


@dataclass(frozen=True, slots=True)
class TerminalRuntimeResult:
    launch: LaunchResult
    connection: ConnectionSnapshot
    window: WindowObservation

    @property
    def connected(self) -> bool:
        return (
            self.connection.account_verified
            and self.connection.data_freshness is DataFreshness.FRESH
            and self.launch.process_stamp is not None
            and self.window.pid == self.launch.pid
            and self.window.state is WindowState.VISIBLE
            and self.window.maximized
            and self.window.foreground
        )


class TerminalRuntime:
    """Run the safe sequence: ensure process, verify account, activate exact window."""

    def __init__(
        self,
        executable: Path,
        launcher: TerminalLauncher,
        supervisor: ConnectionSupervisor,
        *,
        portable: bool = False,
        window_factory: Callable[[str], WindowController] = TerminalWindows,
        process_stamper: Callable[[int], int | None] = processes.process_stamp,
    ) -> None:
        self.executable = Path(executable).expanduser().resolve()
        self.launcher = launcher
        self.supervisor = supervisor
        self.portable = portable
        self.window_factory = window_factory
        self.process_stamper = process_stamper
        self._window_controller: WindowController | None = None
        self._launch_result: LaunchResult | None = None

    def start(self) -> TerminalRuntimeResult:
        if self._launch_result is not None:
            raise RuntimeError("mt5.runtime.already_started")
        launch = self.launcher.launch(self.executable, portable=self.portable)
        self._launch_result = launch
        try:
            self._verify_process_identity(launch)
            connection = self.supervisor.connect()
            window = self._activate_connection(connection)
            return TerminalRuntimeResult(launch, connection, window)
        except Exception:
            self.close()
            raise

    def recover(self) -> TerminalRuntimeResult:
        """Restart a crashed terminal if needed, then reverify and reactivate it."""
        if self._launch_result is None:
            raise RuntimeError("mt5.runtime.not_started")
        launch = self.launcher.launch(self.executable, portable=self.portable)
        self._launch_result = launch
        try:
            self._verify_process_identity(launch)
            connection = self.supervisor.recover()
            window = self._activate_connection(connection)
            return TerminalRuntimeResult(launch, connection, window)
        except Exception:
            self.close()
            raise

    def recover_connection(self) -> ConnectionSnapshot:
        return self.recover().connection

    def inspect_status(self) -> TerminalObservation:
        if self._launch_result is None:
            raise RuntimeError("mt5.runtime.not_started")
        launch = self._launch_result
        if launch.process_stamp is None:
            return inspect_terminal_status(
                self.executable, known_pids=(launch.pid,)
            )
        return inspect_terminal_status(
            self.executable,
            known_pids=(launch.pid,),
            known_process_stamps=((launch.pid, launch.process_stamp),),
        )

    def _verify_process_identity(self, launch: LaunchResult) -> None:
        if (
            launch.process_stamp is None
            or self.process_stamper(launch.pid) != launch.process_stamp
        ):
            raise RuntimeError("mt5.runtime.process_identity_unverified")

    def _activate_connection(self, connection: ConnectionSnapshot) -> WindowObservation:
        if (
            connection.account is None
            or not connection.account_verified
            or connection.data_freshness is not DataFreshness.FRESH
        ):
            raise RuntimeError("mt5.runtime.connection_not_verified")
        previous, self._window_controller = self._window_controller, None
        if previous is not None:
            previous.stop()
        controller = self.window_factory(str(self.executable))
        try:
            controller.identify(connection.account.login, connection.account.server)
            controller.attach()
            window = controller.activate_and_maximize()
            launch = self._launch_result
            if launch is None or window.pid != launch.pid:
                raise RuntimeError("mt5.runtime.window_process_mismatch")
            if (
                window.state is not WindowState.VISIBLE
                or not window.maximized
                or not window.foreground
            ):
                raise RuntimeError("mt5.runtime.window_not_ready")
        except Exception:
            controller.stop()
            raise
        self._window_controller = controller
        return window

    def close(self) -> None:
        controller, self._window_controller = self._window_controller, None
        if controller is not None:
            controller.stop()
        self._launch_result = None
        self.supervisor.close()
