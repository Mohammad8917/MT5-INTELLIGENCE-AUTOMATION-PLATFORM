"""Periodic MT5 account/environment monitor with bounded recovery."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from .contracts import ConnectionSnapshot, ConnectionState
from .recovery import RecoveryFailed
from .supervisor import ConnectionSupervisor

logger = logging.getLogger("mt5_platform.terminal.monitor")


class ConnectionMonitor:
    def __init__(
        self,
        supervisor: ConnectionSupervisor,
        *,
        interval_seconds: float = 2.0,
        auto_recover: bool = True,
        on_snapshot: Callable[[ConnectionSnapshot], None] | None = None,
        on_state_change: Callable[[ConnectionState], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        recovery_callback: Callable[[], ConnectionSnapshot] | None = None,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        self.supervisor = supervisor
        self.interval_seconds = interval_seconds
        self.auto_recover = auto_recover
        self.on_snapshot = on_snapshot
        self.on_state_change = on_state_change
        self.on_error = on_error
        self.recovery_callback = recovery_callback or supervisor.recover
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_state = supervisor.state_machine.state

    def poll_once(self) -> ConnectionSnapshot:
        snapshot = self.supervisor.refresh()
        if self.on_snapshot is not None:
            self.on_snapshot(snapshot)
        self._notify_state_change()
        if (
            self.auto_recover
            and self.supervisor.state_machine.state == ConnectionState.DISCONNECTED
        ):
            snapshot = self.recovery_callback()
            if self.on_snapshot is not None:
                self.on_snapshot(snapshot)
            self._notify_state_change()
        return snapshot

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
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self._stop_event.set()
        thread = self._thread
        if thread is None:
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
            self.on_state_change(state)

    def _report_error(self, error: Exception) -> None:
        logger.error("mt5.connection.monitor_error: %s", error)
        if self.on_error is not None:
            try:
                self.on_error(error)
            except Exception:
                logger.exception("mt5.connection.monitor_error_callback_failed")
