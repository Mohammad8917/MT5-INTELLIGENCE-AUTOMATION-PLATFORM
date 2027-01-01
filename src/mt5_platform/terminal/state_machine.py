"""Deterministic state machine for terminal, broker and account observations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from .contracts import ConnectionSnapshot, ConnectionState


@dataclass(frozen=True, slots=True)
class StateTransition:
    previous: ConnectionState
    current: ConnectionState
    observed_at: datetime
    reason: str


class ConnectionStateMachine:
    def __init__(self) -> None:
        self._state = ConnectionState.DISCONNECTED
        self._history: list[StateTransition] = []

    @property
    def state(self) -> ConnectionState:
        return self._state

    @property
    def history(self) -> tuple[StateTransition, ...]:
        return tuple(self._history)

    def observe(self, snapshot: ConnectionSnapshot) -> ConnectionState:
        if not snapshot.terminal_connected:
            target = ConnectionState.DISCONNECTED
            reason = "terminal_or_broker_disconnected"
        elif snapshot.account is None:
            target, reason = ConnectionState.TERMINAL_READY, "account_unavailable"
        elif not snapshot.account_matches:
            target, reason = ConnectionState.DEGRADED, "account_identity_mismatch"
        else:
            target = ConnectionState.ACCOUNT_VERIFIED
            reason = "account_identity_verified"
        self._transition(target, reason, snapshot.observed_at)
        return self._state

    def begin_recovery(self) -> None:
        self._transition(
            ConnectionState.RECOVERING,
            "recovery_started",
            datetime.now(timezone.utc),
        )

    def fail(self, reason: str) -> None:
        if not reason.strip():
            raise ValueError("failure reason is required")
        self._transition(ConnectionState.FAILED, reason, datetime.now(timezone.utc))

    def _transition(
        self, target: ConnectionState, reason: str, observed_at: datetime
    ) -> None:
        if target == self._state:
            return
        previous = self._state
        self._state = target
        self._history.append(StateTransition(previous, target, observed_at, reason))
        if len(self._history) > 256:
            del self._history[:-256]
