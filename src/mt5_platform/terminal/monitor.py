"""Periodic MT5 identity and connection monitor with bounded recovery."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from math import isfinite

from .contracts import ConnectionSnapshot, ConnectionState, WindowState
from .recovery import RecoveryFailed
from .supervisor import ConnectionSupervisor, TransientConnectionError
from .window_state import TerminalObservation


class TerminalProcessExitedError(RuntimeError):
    """The selected MT5 process is no longer the process that was launched."""


class TerminalWindowUnresponsiveError(RuntimeError):
    """The selected MT5 window stopped responding to bounded Win32 probes."""


class TerminalProcessIdentityUnverifiedError(RuntimeError):
    """The monitored process cannot be tied to its verified launch identity."""


class TerminalWindowMissingError(RuntimeError):
    """The selected terminal process has no main window."""


class TerminalWindowStateUnknownError(RuntimeError):
    """The selected terminal window state cannot be verified."""


logger = logging.getLogger("mt5_platform.terminal.monitor")


@dataclass(frozen=True, slots=True)
class AccountIdentityChange:
    previous_login: int
    previous_server: str
    previous_broker: str | None
    current_login: int
    current_server: str
    current_broker: str | None
    observed_at: datetime


class ConnectionMonitor:
    def __init__(
        self,
        supervisor: ConnectionSupervisor,
        *,
        interval_seconds: float = 2.0,
        auto_recover: bool = True,
        on_snapshot: Callable[[ConnectionSnapshot], None] | None = None,
        on_state_change: Callable[[ConnectionState], None] | None = None,
        on_identity_change: Callable[[AccountIdentityChange], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        recovery_callback: Callable[[], ConnectionSnapshot] | None = None,
        preflight: Callable[[], TerminalObservation] | None = None,
    ) -> None:
        if (
            isinstance(interval_seconds, bool)
            or not isinstance(interval_seconds, (int, float))
            or not isfinite(interval_seconds)
            or interval_seconds <= 0
        ):
            raise ValueError("interval_seconds must be finite and positive")
        self.supervisor = supervisor
        self.interval_seconds = interval_seconds
        self.auto_recover = auto_recover
        self.on_snapshot = on_snapshot
        self.on_state_change = on_state_change
        self.on_identity_change = on_identity_change
        self.on_error = on_error
        self.recovery_callback = recovery_callback or supervisor.recover
        self.preflight = preflight
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_state = supervisor.state_machine.state
        initial = supervisor.last_snapshot
        self._last_identity = self._identity_key(initial) if initial else None

    @staticmethod
    def _identity_key(
        snapshot: ConnectionSnapshot,
    ) -> tuple[int, str, str | None] | None:
        account = snapshot.account
        if account is None:
            return None
        return account.login, account.server, account.company

    def _observe_identity(self, snapshot: ConnectionSnapshot) -> None:
        current = self._identity_key(snapshot)
        previous = self._last_identity
        self._last_identity = current
        if previous is None or current is None or previous == current:
            return
        if self.on_identity_change is None:
            logger.warning("mt5.account.identity_changed")
            return
        event = AccountIdentityChange(
            previous_login=previous[0],
            previous_server=previous[1],
            previous_broker=previous[2],
            current_login=current[0],
            current_server=current[1],
            current_broker=current[2],
            observed_at=snapshot.observed_at,
        )
        try:
            self.on_identity_change(event)
        except Exception as error:
            self._report_error(error)

    def poll_once(self) -> ConnectionSnapshot:
        if self.preflight is not None:
            status = self.preflight()
            if status.process_running is False:
                self.supervisor.state_machine.mark_disconnected("terminal_process_identity_lost")
                self._notify_state_change()
                if not self.auto_recover:
                    raise TerminalProcessExitedError("mt5.monitor.process_exited")
                snapshot = self.recovery_callback()
                self._emit_snapshot(snapshot)
                return snapshot
            if status.process_running is not True or status.process_identity_verified is not True:
                error = TerminalProcessIdentityUnverifiedError(
                    "mt5.monitor.process_identity_unverified"
                )
                self.supervisor.state_machine.mark_degraded(
                    "terminal_process_identity_unverified"
                )
                self._notify_state_change()
                self._report_error(error)
                raise error
            if not status.windows:
                error = TerminalWindowMissingError("mt5.monitor.main_window_missing")
                self.supervisor.state_machine.mark_degraded("terminal_main_window_missing")
                self._notify_state_change()
                self._report_error(error)
                raise error
            if any(window.state is WindowState.NOT_RESPONDING for window in status.windows):
                error = TerminalWindowUnresponsiveError("mt5.monitor.window_not_responding")
                self.supervisor.state_machine.mark_degraded("terminal_window_not_responding")
                self._notify_state_change()
                self._report_error(error)
                raise error
            if any(
                window.state not in {
                    WindowState.VISIBLE,
                    WindowState.MINIMIZED,
                    WindowState.HIDDEN,
                }
                for window in status.windows
            ):
                error = TerminalWindowStateUnknownError("mt5.monitor.window_state_unknown")
                self.supervisor.state_machine.mark_degraded("terminal_window_state_unknown")
                self._notify_state_change()
                self._report_error(error)
                raise error
        try:
            snapshot = self.supervisor.refresh()
        except TransientConnectionError as error:
            self._report_error(error)
            self._notify_state_change()
            if not self.auto_recover:
                raise
            snapshot = self.recovery_callback()
            self._emit_snapshot(snapshot)
            return snapshot

        self._emit_snapshot(snapshot)
        if self.auto_recover and self.supervisor.state_machine.state in {
            ConnectionState.DISCONNECTED,
            ConnectionState.TERMINAL_READY,
        }:
            snapshot = self.recovery_callback()
            self._emit_snapshot(snapshot)
        return snapshot

    def _emit_snapshot(self, snapshot: ConnectionSnapshot) -> None:
        self._observe_identity(snapshot)
        if self.on_snapshot is not None:
            self.on_snapshot(snapshot)
        self._notify_state_change()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError("mt5.monitor.already_running")
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="mt5-connection-monitor",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout_seconds: float = 5.0) -> None:
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be finite and positive")
        self._stop_event.set()
        thread = self._thread
        if thread is None:
            return
        if thread is threading.current_thread():
            return
        thread.join(timeout_seconds)
        if thread.is_alive():
            raise TimeoutError("mt5.monitor.stop_timeout")
        self._thread = None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except RecoveryFailed as error:
                self._report_error(error)
                self._notify_state_change()
            except Exception as error:
                self._report_error(error)
                self._notify_state_change()
            self._stop_event.wait(self.interval_seconds)

    def _notify_state_change(self) -> None:
        state = self.supervisor.state_machine.state
        if state == self._last_state:
            return
        self._last_state = state
        if self.on_state_change is not None:
            try:
                self.on_state_change(state)
            except Exception as error:
                self._report_error(error)

    def _report_error(self, error: Exception) -> None:
        logger.error("mt5.connection.monitor_error error_type=%s", type(error).__name__)
        if self.on_error is not None:
            try:
                self.on_error(error)
            except Exception as callback_error:
                logger.error(
                    "mt5.connection.monitor_error_callback_failed error_type=%s",
                    type(callback_error).__name__,
                )
