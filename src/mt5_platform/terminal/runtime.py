"""End-to-end orchestration of local MT5 launch, verification and window control."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from .connection import OfficialMetaTrader5Adapter
from .contracts import ConnectionSnapshot
from .launcher import LaunchResult, TerminalLauncher
from .supervisor import ConnectionSupervisor
from .window_state import WindowObservation
from .windows import TerminalWindows


class WindowController(Protocol):
    def identify(self, login: int, server: str = "") -> None: ...
    def attach(self, terminal_path: str | Path | None = None) -> None: ...
    def activate_and_maximize(self, timeout_seconds: float = 3.0) -> WindowObservation: ...
    def stop(self) -> None: ...


@dataclass(frozen=True, slots=True)
class TerminalRuntimeResult:
    launch: LaunchResult
    connection: ConnectionSnapshot
    window: WindowObservation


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
    ) -> None:
        self.executable = Path(executable).expanduser().resolve()
        self.launcher = launcher
        self.supervisor = supervisor
        self.portable = portable
        self.window_factory = window_factory
        self._window_controller: WindowController | None = None

    def start(self) -> TerminalRuntimeResult:
        launch = self.launcher.launch(self.executable, portable=self.portable)
        try:
            connection = self.supervisor.connect()
            if connection.account is None or not connection.account_verified:
                raise RuntimeError("mt5.runtime.account_not_verified")
            controller = self.window_factory(str(self.executable))
            self._window_controller = controller
            controller.identify(connection.account.login, connection.account.server)
            controller.attach()
            window = controller.activate_and_maximize()
            return TerminalRuntimeResult(launch, connection, window)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        controller, self._window_controller = self._window_controller, None
        if controller is not None:
            controller.stop()
        self.supervisor.close()
