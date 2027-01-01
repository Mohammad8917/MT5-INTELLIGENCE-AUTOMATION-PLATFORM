"""Orchestrate read-only MT5 connection, identity verification and recovery."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from .connection import MT5ConnectionError, OfficialMetaTrader5Adapter
from .contracts import ConnectionSnapshot, ConnectionState
from .recovery import ConnectionRecovery, RecoveryFailed
from .state_machine import ConnectionStateMachine


class TransientConnectionError(RuntimeError):
    """A connection failure that policy explicitly permits retrying."""


class AccountIdentityMismatch(RuntimeError):
    """The connected account/server does not match the configured target."""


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
        retryable_error: Callable[[Exception], bool] | None = None,
        freshness_symbol: str | None = None,
        portable: bool = False,
    ) -> None:
        if expected_login <= 0 or not expected_server.strip():
            raise ValueError("expected login and server are required")
        self.adapter = adapter
        self.state_machine = state_machine
        self.recovery = recovery
        self.terminal_path = Path(terminal_path)
        self.expected_login = expected_login
        self.expected_server = expected_server.strip()
        self.retryable_error = retryable_error or (
            lambda error: isinstance(error, TransientConnectionError)
        )
        self.freshness_symbol = freshness_symbol
        self.portable = portable

    def connect(self) -> ConnectionSnapshot:
        self.state_machine.begin_recovery()
        return self._run_recovery()

    def refresh(self) -> ConnectionSnapshot:
        """Observe the active session and detect account/server changes."""
        try:
            snapshot = self.adapter.observe(
                self.terminal_path,
                expected_login=self.expected_login,
                expected_server=self.expected_server,
                freshness_symbol=self.freshness_symbol,
            )
        except MT5ConnectionError as error:
            self.state_machine.fail(error.key)
            raise
        self.state_machine.observe(snapshot)
        return snapshot

    def recover(self) -> ConnectionSnapshot:
        self.state_machine.begin_recovery()
        return self._run_recovery()

    def _run_recovery(self) -> ConnectionSnapshot:
        def attempt() -> ConnectionSnapshot:
            self.adapter.shutdown()
            snapshot = self.adapter.connect(
                self.terminal_path,
                expected_login=self.expected_login,
                expected_server=self.expected_server,
                freshness_symbol=self.freshness_symbol,
                portable=self.portable,
            )
            if not snapshot.terminal_connected:
                self.adapter.shutdown()
                raise TransientConnectionError("mt5.connection.broker_disconnected")
            if snapshot.account is None:
                self.adapter.shutdown()
                raise AccountIdentityMismatch("mt5.connection.account_unavailable")
            if not snapshot.account_matches:
                self.adapter.shutdown()
                raise AccountIdentityMismatch(
                    "mt5.connection.account_identity_mismatch"
                )
            return snapshot

        try:
            snapshot = self.recovery.run(
                attempt,
                is_retryable=lambda error: (
                    not isinstance(error, AccountIdentityMismatch)
                    and self.retryable_error(error)
                ),
            )
        except RecoveryFailed as error:
            self.adapter.shutdown()
            self.state_machine.fail(str(error.__cause__ or error))
            raise
        self.state_machine.observe(snapshot)
        if self.state_machine.state != ConnectionState.ACCOUNT_VERIFIED:
            self.adapter.shutdown()
            self.state_machine.fail("mt5.connection.acceptance_invariant_failed")
            raise MT5ConnectionError("mt5.connection.acceptance_invariant_failed")
        return snapshot

    def close(self) -> None:
        self.adapter.shutdown()
