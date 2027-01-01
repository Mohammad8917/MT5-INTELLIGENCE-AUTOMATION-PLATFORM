"""End-to-end orchestration of local MT5 discovery, lifecycle and read-only verification."""

from __future__ import annotations

import logging
import math
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from . import processes
from .config import TerminalConfig
from .connection import OfficialMetaTrader5Adapter
from .contracts import (
    ConnectionSnapshot,
    ConnectionState,
    WindowState,
)
from .discovery import (
    InstallationSelectionError,
    discover,
    select_installation,
)
from .launcher import LaunchResult, TerminalLauncher
from .lifecycle import TerminalLifecycleState, TerminalLifecycleStateMachine
from .models import TerminalInstance
from .monitor import AccountIdentityChange, ConnectionMonitor
from .recovery import ConnectionRecovery
from .state_machine import ConnectionStateMachine
from .supervisor import ConnectionSupervisor
from .window_state import (
    TerminalObservation,
    WindowObservation,
    inspect_terminal_status,
)
from .windows import TerminalWindows

logger = logging.getLogger("mt5_platform.terminal.runtime")


class WindowController(Protocol):
    def identify(self, login: int, server: str = "") -> None: ...
    def attach(self, terminal_path: str | Path | None = None) -> None: ...
    def activate_and_maximize(self, timeout_seconds: float = 3.0) -> WindowObservation: ...
    def stop(self) -> None: ...


class RuntimeErrorState(RuntimeError):
    """A runtime operation failed its lifecycle acceptance contract."""


@dataclass(frozen=True, slots=True)
class TerminalRuntimeResult:
    launch: LaunchResult
    connection: ConnectionSnapshot
    window: WindowObservation
    expected_build: int | None = None

    @property
    def connected(self) -> bool:
        return (
            self.connection.connection_ready
            and self.launch.process_stamp is not None
            and processes.normalize(self.connection.terminal_path)
            == processes.normalize(self.launch.executable)
            and (
                self.expected_build is None
                or (
                    self.connection.terminal_version is not None
                    and self.connection.terminal_version.build == self.expected_build
                )
            )
            and self.window.pid == self.launch.pid
            and self.window.responsive
            and self.window.state is WindowState.VISIBLE
            and self.window.maximized
            and self.window.foreground
        )


class TerminalRuntime:
    """Own the selected terminal's launch, verification, monitor and shutdown."""

    def __init__(
        self,
        executable: Path,
        launcher: TerminalLauncher,
        supervisor: ConnectionSupervisor,
        *,
        portable: bool = False,
        expected_build: int | None = None,
        window_factory: Callable[[str], WindowController] = TerminalWindows,
        process_stamper: Callable[[int], int | None] = processes.process_stamp,
        monitor_enabled: bool = True,
        monitor_interval_seconds: float = 2.0,
        auto_recover: bool = True,
        on_snapshot: Callable[[ConnectionSnapshot], None] | None = None,
        on_state_change: Callable[[ConnectionState], None] | None = None,
        on_identity_change: Callable[[AccountIdentityChange], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        lifecycle: TerminalLifecycleStateMachine | None = None,
    ) -> None:
        if (
            isinstance(monitor_interval_seconds, bool)
            or not isinstance(monitor_interval_seconds, (int, float))
            or not math.isfinite(monitor_interval_seconds)
            or monitor_interval_seconds <= 0
        ):
            raise ValueError("monitor_interval_seconds must be finite and positive")
        if expected_build is not None and (
            isinstance(expected_build, bool)
            or not isinstance(expected_build, int)
            or expected_build <= 0
        ):
            raise ValueError("expected_build must be a positive integer")
        self.executable = Path(executable).expanduser().resolve()
        self.launcher = launcher
        self.supervisor = supervisor
        self.portable = portable
        self.expected_build = expected_build
        self.window_factory = window_factory
        self.process_stamper = process_stamper
        self.monitor_enabled = monitor_enabled
        self.monitor_interval_seconds = monitor_interval_seconds
        self.auto_recover = auto_recover
        self.on_snapshot = on_snapshot
        self.on_state_change = on_state_change
        self.on_identity_change = on_identity_change
        self.on_error = on_error
        self.lifecycle = lifecycle or TerminalLifecycleStateMachine(TerminalLifecycleState.SELECTED)
        self._window_controller: WindowController | None = None
        self._launch_result: LaunchResult | None = None
        self._monitor: ConnectionMonitor | None = None
        self._lock = threading.RLock()

    @classmethod
    def from_config(
        cls,
        config: TerminalConfig,
        lock_dir: Path,
        *,
        adapter: OfficialMetaTrader5Adapter | None = None,
        process_stamper: Callable[[int], int | None] = processes.process_stamp,
        window_factory: Callable[[str], WindowController] = TerminalWindows,
        monitor_enabled: bool = True,
        on_snapshot: Callable[[ConnectionSnapshot], None] | None = None,
        on_state_change: Callable[[ConnectionState], None] | None = None,
        on_identity_change: Callable[[AccountIdentityChange], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ) -> TerminalRuntime:
        launcher = TerminalLauncher(
            lock_dir,
            process_stamper=process_stamper,
        )
        supervisor = ConnectionSupervisor(
            adapter or OfficialMetaTrader5Adapter(),
            ConnectionStateMachine(),
            ConnectionRecovery(),
            config.executable,
            expected_login=config.expected_login,
            expected_server=config.expected_server,
            expected_broker=config.expected_broker,
            freshness_symbol=config.freshness_symbol,
            max_tick_age_seconds=config.max_tick_age_seconds,
        )
        return cls(
            config.executable,
            launcher,
            supervisor,
            portable=config.portable,
            window_factory=window_factory,
            process_stamper=process_stamper,
            monitor_enabled=monitor_enabled,
            monitor_interval_seconds=config.monitor_interval_seconds,
            auto_recover=config.auto_recover,
            on_snapshot=on_snapshot,
            on_state_change=on_state_change,
            on_identity_change=on_identity_change,
            on_error=on_error,
        )

    @classmethod
    def from_discovery(
        cls,
        instances: Sequence[TerminalInstance],
        app_data_dir: Path,
        launcher: TerminalLauncher,
        supervisor: ConnectionSupervisor,
        *,
        selected_path: Path | None = None,
        selected_id: str | None = None,
        search_roots: Sequence[Path] = (),
        environ: dict[str, str] | None = None,
        process_lister: Callable[[], dict[int, str]] | None = None,
        with_sizes: bool = False,
        portable: bool | None = None,
        window_factory: Callable[[str], WindowController] = TerminalWindows,
        process_stamper: Callable[[int], int | None] = processes.process_stamp,
        monitor_enabled: bool = True,
        monitor_interval_seconds: float = 2.0,
        auto_recover: bool = True,
        on_snapshot: Callable[[ConnectionSnapshot], None] | None = None,
        on_state_change: Callable[[ConnectionState], None] | None = None,
        on_identity_change: Callable[[AccountIdentityChange], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ) -> TerminalRuntime:
        installations = discover(
            list(instances),
            app_data_dir,
            environ=environ,
            process_lister=process_lister,
            with_sizes=with_sizes,
            search_roots=search_roots,
        )
        selected = select_installation(
            installations,
            selected_path=selected_path,
            selected_id=selected_id,
        )
        if selected.terminal_path is None:
            raise InstallationSelectionError("mt5.discovery.selected_path_missing")

        configured_instances = [
            instance
            for instance in instances
            if processes.normalize(Path(instance.terminal_path))
            == processes.normalize(selected.terminal_path)
        ]
        selected_instance: TerminalInstance | None = None
        if selected_id is not None:
            matches = [instance for instance in configured_instances if instance.id == selected_id]
            if len(matches) != 1:
                raise InstallationSelectionError("mt5.discovery.configured_instance_not_unique")
            selected_instance = matches[0]
        elif len(configured_instances) > 1:
            raise InstallationSelectionError("mt5.discovery.configured_instance_ambiguous")
        elif configured_instances:
            selected_instance = configured_instances[0]

        if processes.normalize(supervisor.terminal_path) != processes.normalize(
            selected.terminal_path
        ):
            raise InstallationSelectionError("mt5.discovery.supervisor_path_mismatch")
        if (
            selected_instance is not None
            and selected_instance.login is not None
            and (
                supervisor.expected_login != selected_instance.login
                or supervisor.expected_server.casefold() != selected_instance.server.casefold()
            )
        ):
            raise InstallationSelectionError("mt5.discovery.supervisor_account_mismatch")
        if portable is None:
            portable = selected_instance.portable if selected_instance is not None else False
        elif not isinstance(portable, bool):
            raise ValueError("portable override must be a boolean")

        lifecycle = TerminalLifecycleStateMachine(TerminalLifecycleState.DISCOVERED)
        lifecycle.transition(
            TerminalLifecycleState.SELECTED,
            f"installation_selected:{selected.key}",
        )
        return cls(
            selected.terminal_path,
            launcher,
            supervisor,
            portable=portable,
            expected_build=selected.build_number,
            window_factory=window_factory,
            process_stamper=process_stamper,
            monitor_enabled=monitor_enabled,
            monitor_interval_seconds=monitor_interval_seconds,
            auto_recover=auto_recover,
            on_snapshot=on_snapshot,
            on_state_change=on_state_change,
            on_identity_change=on_identity_change,
            on_error=on_error,
            lifecycle=lifecycle,
        )

    def start(self) -> TerminalRuntimeResult:
        with self._lock:
            if self._launch_result is not None:
                raise RuntimeErrorState("mt5.runtime.already_started")
            self.lifecycle.transition(TerminalLifecycleState.LAUNCHING, "terminal_launch_requested")
            try:
                launch = self.launcher.launch(self.executable, portable=self.portable)
                self._launch_result = launch
                self._verify_process_identity(launch)
                self.lifecycle.transition(
                    TerminalLifecycleState.PROCESS_STARTED,
                    f"terminal_process_verified:{launch.pid}",
                )
                self.lifecycle.transition(
                    TerminalLifecycleState.CONNECTING, "broker_connection_requested"
                )
                connection = self.supervisor.connect()
                self._verify_connection_target(connection)
                window = self._activate_connection(connection)
                self._verify_process_identity(launch)
                self.lifecycle.transition(
                    TerminalLifecycleState.WINDOW_READY,
                    f"terminal_window_verified:{window.hwnd}",
                )
                result = TerminalRuntimeResult(launch, connection, window, self.expected_build)
                if not result.connected:
                    raise RuntimeErrorState("mt5.runtime.connection_acceptance_failed")
                self.lifecycle.transition(
                    TerminalLifecycleState.CONNECTED,
                    "terminal_connection_acceptance_met",
                )
                self._start_monitor()
                return result
            except Exception:
                self.lifecycle.fail("terminal_start_failed")
                try:
                    self.close()
                except Exception:
                    logger.exception("mt5.runtime.start_cleanup_failed")
                raise

    def recover(self) -> TerminalRuntimeResult:
        with self._lock:
            if self._launch_result is None:
                raise RuntimeErrorState("mt5.runtime.not_started")
            self.lifecycle.transition(
                TerminalLifecycleState.RECOVERING, "terminal_recovery_requested"
            )
            try:
                launch = self.launcher.launch(self.executable, portable=self.portable)
                self._launch_result = launch
                self._verify_process_identity(launch)
                self.lifecycle.transition(
                    TerminalLifecycleState.PROCESS_STARTED,
                    f"recovery_process_verified:{launch.pid}",
                )
                self.lifecycle.transition(
                    TerminalLifecycleState.CONNECTING,
                    "recovery_connection_requested",
                )
                connection = self.supervisor.recover()
                self._verify_connection_target(connection)
                window = self._activate_connection(connection)
                self._verify_process_identity(launch)
                self.lifecycle.transition(
                    TerminalLifecycleState.WINDOW_READY,
                    f"recovery_window_verified:{window.hwnd}",
                )
                result = TerminalRuntimeResult(launch, connection, window, self.expected_build)
                if not result.connected:
                    raise RuntimeErrorState("mt5.runtime.recovery_acceptance_failed")
                self.lifecycle.transition(
                    TerminalLifecycleState.CONNECTED,
                    "terminal_recovery_acceptance_met",
                )
                return result
            except Exception:
                self.lifecycle.fail("terminal_recovery_failed")
                raise

    def recover_connection(self) -> ConnectionSnapshot:
        return self.recover().connection

    def inspect_status(self) -> TerminalObservation:
        launch = self._launch_result
        if launch is None:
            raise RuntimeErrorState("mt5.runtime.not_started")
        if launch.process_stamp is None:
            return inspect_terminal_status(self.executable, known_pids=(launch.pid,))
        return inspect_terminal_status(
            self.executable,
            known_pids=(launch.pid,),
            known_process_stamps=((launch.pid, launch.process_stamp),),
        )

    def _verify_connection_target(self, connection: ConnectionSnapshot) -> None:
        if processes.normalize(connection.terminal_path) != processes.normalize(self.executable):
            raise RuntimeErrorState("mt5.runtime.connection_terminal_mismatch")
        if self.expected_build is not None and (
            connection.terminal_version is None
            or connection.terminal_version.build != self.expected_build
        ):
            raise RuntimeErrorState("mt5.runtime.executable_build_mismatch")

    def _verify_process_identity(self, launch: LaunchResult) -> None:
        if launch.process_stamp is None or self.process_stamper(launch.pid) != launch.process_stamp:
            raise RuntimeErrorState("mt5.runtime.process_identity_unverified")

    def _activate_connection(self, connection: ConnectionSnapshot) -> WindowObservation:
        if connection.account is None or not connection.connection_ready:
            raise RuntimeErrorState("mt5.runtime.connection_not_verified")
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
                raise RuntimeErrorState("mt5.runtime.window_process_mismatch")
            if (
                not window.responsive
                or window.state is not WindowState.VISIBLE
                or not window.maximized
                or not window.foreground
            ):
                raise RuntimeErrorState("mt5.runtime.window_not_ready")
        except Exception:
            controller.stop()
            raise
        self._window_controller = controller
        return window

    def _start_monitor(self) -> None:
        if not self.monitor_enabled:
            return
        monitor = ConnectionMonitor(
            self.supervisor,
            interval_seconds=self.monitor_interval_seconds,
            auto_recover=self.auto_recover,
            on_snapshot=self.on_snapshot,
            on_state_change=self._handle_connection_state,
            on_identity_change=self.on_identity_change,
            on_error=self.on_error,
            recovery_callback=self.recover_connection,
            preflight=self.inspect_status,
        )
        monitor.start()
        self._monitor = monitor

    def _handle_connection_state(self, state: ConnectionState) -> None:
        mapping = {
            ConnectionState.BROKER_CONNECTED: TerminalLifecycleState.CONNECTING,
            ConnectionState.ACCOUNT_VERIFIED: TerminalLifecycleState.CONNECTING,
            ConnectionState.CONNECTED: TerminalLifecycleState.CONNECTED,
            ConnectionState.DEGRADED: TerminalLifecycleState.DEGRADED,
            ConnectionState.DISCONNECTED: TerminalLifecycleState.DISCONNECTED,
            ConnectionState.TERMINAL_READY: TerminalLifecycleState.DISCONNECTED,
            ConnectionState.RECOVERING: TerminalLifecycleState.RECOVERING,
            ConnectionState.FAILED: TerminalLifecycleState.FAILED,
            ConnectionState.STOPPED: TerminalLifecycleState.STOPPED,
        }
        target = mapping[state]
        if target is not self.lifecycle.state:
            self.lifecycle.transition(target, f"connection_state:{state.value}")
        if self.on_state_change is not None:
            self.on_state_change(state)

    def close(self) -> None:
        monitor = self._monitor
        monitor_error: Exception | None = None
        if monitor is not None:
            try:
                monitor.stop()
            except Exception as error:
                monitor_error = error
            finally:
                self._monitor = None
        with self._lock:
            controller, self._window_controller = self._window_controller, None
            self._launch_result = None
            try:
                if controller is not None:
                    controller.stop()
            finally:
                try:
                    self.supervisor.close()
                finally:
                    self.lifecycle.stop()
        if monitor_error is not None:
            raise monitor_error
