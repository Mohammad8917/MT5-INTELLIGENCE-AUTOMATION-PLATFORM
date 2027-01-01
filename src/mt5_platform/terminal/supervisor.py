"""Connection supervisor with fail-closed identity and freshness acceptance."""

from __future__ import annotations

from pathlib import Path

from .connection import MT5ConnectionError, OfficialMetaTrader5Adapter
from .contracts import ConnectionSnapshot, ConnectionState, DataFreshness
from .recovery import ConnectionRecovery, RecoveryFailed
from .state_machine import ConnectionStateMachine


class TransientConnectionError(RuntimeError):
    """A bounded-retry connection or data-availability failure."""


class AccountIdentityMismatch(RuntimeError):
    """The connected terminal does not match the configured identity."""


class ConnectionSupervisor:
    def __init__(
        self,
        adapter: OfficialMetaTrader5Adapter,
        state_machine: ConnectionStateMachine,
        recovery: ConnectionRecovery,
        terminal_path: Path,
        *,
        expected_login: int,
        expected_server: str,
        expected_broker: str,
        freshness_symbol: str,
        max_tick_age_seconds: float = 120.0,
    ) -> None:
        if expected_login <= 0:
            raise ValueError("expected_login must be positive")
        if not expected_server.strip() or not expected_broker.strip():
            raise ValueError("expected server and broker are required")
        if not freshness_symbol.strip():
            raise ValueError("freshness_symbol is required")
        if max_tick_age_seconds < 0:
            raise ValueError("max_tick_age_seconds must be non-negative")
        self.adapter = adapter
        self.state_machine = state_machine
        self.recovery = recovery
        self.terminal_path = Path(terminal_path).expanduser().resolve()
        self.expected_login = expected_login
        self.expected_server = expected_server.strip()
        self.expected_broker = expected_broker.strip()
        self.freshness_symbol = freshness_symbol.strip()
        self.max_tick_age_seconds = max_tick_age_seconds
        self._last_snapshot: ConnectionSnapshot | None = None

    @property
    def last_snapshot(self) -> ConnectionSnapshot | None:
        return self._last_snapshot

    def connect(self) -> ConnectionSnapshot:
        self.state_machine.begin_recovery()
        return self._run_recovery()

    def recover(self) -> ConnectionSnapshot:
        self.state_machine.begin_recovery()
        return self._run_recovery()

    def refresh(self) -> ConnectionSnapshot:
        try:
            snapshot = self.adapter.observe(
                self.terminal_path,
                expected_login=self.expected_login,
                expected_server=self.expected_server,
                expected_broker=self.expected_broker,
                freshness_symbol=self.freshness_symbol,
                max_tick_age_seconds=self.max_tick_age_seconds,
            )
        except MT5ConnectionError as error:
            self.adapter.shutdown()
            if error.key == "mt5.api.terminal_info_unavailable":
                self.state_machine.mark_disconnected(error.key)
                raise TransientConnectionError(error.key) from error
            self.state_machine.fail(error.key)
            raise
        self.state_machine.observe(snapshot)
        self._last_snapshot = snapshot
        return snapshot

    def close(self) -> None:
        try:
            self.adapter.shutdown()
        finally:
            self.state_machine.stop()

    def _run_recovery(self) -> ConnectionSnapshot:
        def attempt() -> ConnectionSnapshot:
            self.adapter.shutdown()
            snapshot = self.adapter.connect(
                self.terminal_path,
                expected_login=self.expected_login,
                expected_server=self.expected_server,
                expected_broker=self.expected_broker,
                freshness_symbol=self.freshness_symbol,
                max_tick_age_seconds=self.max_tick_age_seconds,
            )
            if not snapshot.terminal_responsive or not snapshot.terminal_connected:
                raise TransientConnectionError("mt5.connection.broker_unavailable")
            if not snapshot.account_verified:
                raise AccountIdentityMismatch("mt5.connection.identity_mismatch")
            if snapshot.data_freshness is not DataFreshness.FRESH:
                raise TransientConnectionError("mt5.connection.data_not_fresh")
            return snapshot

        try:
            snapshot = self.recovery.run(
                attempt,
                is_retryable=lambda error: isinstance(error, TransientConnectionError),
            )
            self.state_machine.observe(snapshot)
            if self.state_machine.state is not ConnectionState.CONNECTED:
                raise AccountIdentityMismatch("mt5.connection.acceptance_failed")
            self._last_snapshot = snapshot
            return snapshot
        except RecoveryFailed:
            self.adapter.shutdown()
            self.state_machine.fail("mt5.connection.recovery_failed")
            raise
        except Exception:
            self.adapter.shutdown()
            self.state_machine.fail("mt5.connection.recovery_failed")
            raise
