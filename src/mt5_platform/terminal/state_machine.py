"""Validated, thread-safe connection state machine with an auditable transition history."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar

from .contracts import ConnectionSnapshot, ConnectionState


class InvalidStateTransition(RuntimeError):
    """Raised when a connection state transition violates the lifecycle graph."""


@dataclass(frozen=True, slots=True)
class StateTransition:
    previous: ConnectionState
    current: ConnectionState
    observed_at: datetime
    reason: str


class ConnectionStateMachine:
    _ALLOWED: ClassVar[dict[ConnectionState, frozenset[ConnectionState]]] = {
        ConnectionState.DISCONNECTED: frozenset(
            {
                ConnectionState.RECOVERING,
                ConnectionState.TERMINAL_READY,
                ConnectionState.BROKER_CONNECTED,
                ConnectionState.DEGRADED,
                ConnectionState.FAILED,
                ConnectionState.STOPPED,
            }
        ),
        ConnectionState.TERMINAL_READY: frozenset(
            {
                ConnectionState.BROKER_CONNECTED,
                ConnectionState.DEGRADED,
                ConnectionState.DISCONNECTED,
                ConnectionState.RECOVERING,
                ConnectionState.FAILED,
                ConnectionState.STOPPED,
            }
        ),
        ConnectionState.BROKER_CONNECTED: frozenset(
            {
                ConnectionState.ACCOUNT_VERIFIED,
                ConnectionState.DEGRADED,
                ConnectionState.TERMINAL_READY,
                ConnectionState.DISCONNECTED,
                ConnectionState.RECOVERING,
                ConnectionState.FAILED,
                ConnectionState.STOPPED,
            }
        ),
        ConnectionState.ACCOUNT_VERIFIED: frozenset(
            {
                ConnectionState.CONNECTED,
                ConnectionState.DEGRADED,
                ConnectionState.DISCONNECTED,
                ConnectionState.RECOVERING,
                ConnectionState.FAILED,
                ConnectionState.STOPPED,
            }
        ),
        ConnectionState.CONNECTED: frozenset(
            {
                ConnectionState.DEGRADED,
                ConnectionState.DISCONNECTED,
                ConnectionState.TERMINAL_READY,
                ConnectionState.RECOVERING,
                ConnectionState.FAILED,
                ConnectionState.STOPPED,
            }
        ),
        ConnectionState.DEGRADED: frozenset(
            {
                ConnectionState.BROKER_CONNECTED,
                ConnectionState.ACCOUNT_VERIFIED,
                ConnectionState.CONNECTED,
                ConnectionState.DISCONNECTED,
                ConnectionState.TERMINAL_READY,
                ConnectionState.RECOVERING,
                ConnectionState.FAILED,
                ConnectionState.STOPPED,
            }
        ),
        ConnectionState.RECOVERING: frozenset(
            {
                ConnectionState.BROKER_CONNECTED,
                ConnectionState.ACCOUNT_VERIFIED,
                ConnectionState.CONNECTED,
                ConnectionState.DEGRADED,
                ConnectionState.DISCONNECTED,
                ConnectionState.TERMINAL_READY,
                ConnectionState.FAILED,
                ConnectionState.STOPPED,
            }
        ),
        ConnectionState.FAILED: frozenset({ConnectionState.RECOVERING, ConnectionState.STOPPED}),
        ConnectionState.STOPPED: frozenset(),
    }

    def __init__(self) -> None:
        self._state = ConnectionState.DISCONNECTED
        self._history: list[StateTransition] = []
        self._lock = threading.RLock()

    @property
    def state(self) -> ConnectionState:
        with self._lock:
            return self._state

    @property
    def history(self) -> tuple[StateTransition, ...]:
        with self._lock:
            return tuple(self._history)

    def observe(self, snapshot: ConnectionSnapshot) -> ConnectionState:
        with self._lock:
            if self._state is ConnectionState.STOPPED:
                raise InvalidStateTransition("mt5.state_machine.stopped")
            if not snapshot.terminal_responsive:
                return self._transition(ConnectionState.DISCONNECTED, "terminal_unresponsive")
            if not snapshot.terminal_connected:
                return self._transition(ConnectionState.TERMINAL_READY, "broker_disconnected")

            if self._state not in {
                ConnectionState.BROKER_CONNECTED,
                ConnectionState.ACCOUNT_VERIFIED,
                ConnectionState.CONNECTED,
            }:
                self._transition(ConnectionState.BROKER_CONNECTED, "broker_connected")

            if not snapshot.account_verified:
                return self._transition(ConnectionState.DEGRADED, "identity_not_verified")

            if self._state not in {
                ConnectionState.ACCOUNT_VERIFIED,
                ConnectionState.CONNECTED,
            }:
                self._transition(ConnectionState.ACCOUNT_VERIFIED, "account_identity_verified")

            if not snapshot.connection_ready:
                return self._transition(ConnectionState.DEGRADED, "market_data_not_fresh")

            return self._transition(ConnectionState.CONNECTED, "connection_acceptance_met")

    def begin_recovery(self) -> None:
        with self._lock:
            self._transition(ConnectionState.RECOVERING, "recovery_started")

    def mark_disconnected(self, reason: str) -> None:
        with self._lock:
            self._transition(ConnectionState.DISCONNECTED, reason)

    def mark_degraded(self, reason: str) -> None:
        with self._lock:
            self._transition(ConnectionState.DEGRADED, reason)

    def fail(self, reason: str) -> None:
        with self._lock:
            if self._state is not ConnectionState.STOPPED:
                self._transition(ConnectionState.FAILED, reason)

    def stop(self) -> None:
        with self._lock:
            if self._state is not ConnectionState.STOPPED:
                self._transition(ConnectionState.STOPPED, "supervisor_stopped")

    def _transition(self, target: ConnectionState, reason: str) -> ConnectionState:
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("transition reason is required")
        if target is self._state:
            return self._state
        allowed = self._ALLOWED[self._state]
        if target not in allowed:
            raise InvalidStateTransition(
                f"mt5.state_machine.invalid_transition:{self._state.value}->{target.value}"
            )
        transition = StateTransition(
            previous=self._state,
            current=target,
            observed_at=datetime.now(UTC),
            reason=reason,
        )
        self._state = target
        self._history.append(transition)
        if len(self._history) > 256:
            del self._history[:-256]
        return self._state
