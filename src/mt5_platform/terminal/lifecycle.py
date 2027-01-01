"""Explicit terminal process, window and connection lifecycle state machine."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import ClassVar


class TerminalLifecycleState(StrEnum):
    DISCOVERED = "discovered"
    SELECTED = "selected"
    LAUNCHING = "launching"
    PROCESS_STARTED = "process_started"
    WINDOW_READY = "window_ready"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DEGRADED = "degraded"
    DISCONNECTED = "disconnected"
    RECOVERING = "recovering"
    FAILED = "failed"
    STOPPED = "stopped"


class InvalidLifecycleTransition(RuntimeError):
    """Raised when a terminal lifecycle transition is not permitted."""


@dataclass(frozen=True, slots=True)
class LifecycleTransition:
    previous: TerminalLifecycleState
    current: TerminalLifecycleState
    observed_at: datetime
    reason: str


class TerminalLifecycleStateMachine:
    _ALLOWED: ClassVar[dict[TerminalLifecycleState, frozenset[TerminalLifecycleState]]] = {
        TerminalLifecycleState.DISCOVERED: frozenset(
            {
                TerminalLifecycleState.SELECTED,
                TerminalLifecycleState.FAILED,
                TerminalLifecycleState.STOPPED,
            }
        ),
        TerminalLifecycleState.SELECTED: frozenset(
            {
                TerminalLifecycleState.LAUNCHING,
                TerminalLifecycleState.FAILED,
                TerminalLifecycleState.STOPPED,
            }
        ),
        TerminalLifecycleState.LAUNCHING: frozenset(
            {
                TerminalLifecycleState.PROCESS_STARTED,
                TerminalLifecycleState.FAILED,
                TerminalLifecycleState.STOPPED,
            }
        ),
        TerminalLifecycleState.PROCESS_STARTED: frozenset(
            {
                TerminalLifecycleState.WINDOW_READY,
                TerminalLifecycleState.CONNECTING,
                TerminalLifecycleState.FAILED,
                TerminalLifecycleState.STOPPED,
            }
        ),
        TerminalLifecycleState.WINDOW_READY: frozenset(
            {
                TerminalLifecycleState.CONNECTING,
                TerminalLifecycleState.CONNECTED,
                TerminalLifecycleState.FAILED,
                TerminalLifecycleState.STOPPED,
            }
        ),
        TerminalLifecycleState.CONNECTING: frozenset(
            {
                TerminalLifecycleState.WINDOW_READY,
                TerminalLifecycleState.CONNECTED,
                TerminalLifecycleState.DEGRADED,
                TerminalLifecycleState.DISCONNECTED,
                TerminalLifecycleState.FAILED,
                TerminalLifecycleState.STOPPED,
            }
        ),
        TerminalLifecycleState.CONNECTED: frozenset(
            {
                TerminalLifecycleState.DEGRADED,
                TerminalLifecycleState.DISCONNECTED,
                TerminalLifecycleState.RECOVERING,
                TerminalLifecycleState.FAILED,
                TerminalLifecycleState.STOPPED,
            }
        ),
        TerminalLifecycleState.DEGRADED: frozenset(
            {
                TerminalLifecycleState.CONNECTED,
                TerminalLifecycleState.DISCONNECTED,
                TerminalLifecycleState.RECOVERING,
                TerminalLifecycleState.FAILED,
                TerminalLifecycleState.STOPPED,
            }
        ),
        TerminalLifecycleState.DISCONNECTED: frozenset(
            {
                TerminalLifecycleState.RECOVERING,
                TerminalLifecycleState.FAILED,
                TerminalLifecycleState.STOPPED,
            }
        ),
        TerminalLifecycleState.RECOVERING: frozenset(
            {
                TerminalLifecycleState.PROCESS_STARTED,
                TerminalLifecycleState.CONNECTING,
                TerminalLifecycleState.WINDOW_READY,
                TerminalLifecycleState.CONNECTED,
                TerminalLifecycleState.DEGRADED,
                TerminalLifecycleState.DISCONNECTED,
                TerminalLifecycleState.FAILED,
                TerminalLifecycleState.STOPPED,
            }
        ),
        TerminalLifecycleState.FAILED: frozenset(
            {TerminalLifecycleState.RECOVERING, TerminalLifecycleState.STOPPED}
        ),
        TerminalLifecycleState.STOPPED: frozenset(),
    }

    def __init__(
        self,
        initial_state: TerminalLifecycleState = TerminalLifecycleState.SELECTED,
    ) -> None:
        self._state = initial_state
        self._history: list[LifecycleTransition] = []
        self._lock = threading.RLock()

    @property
    def state(self) -> TerminalLifecycleState:
        with self._lock:
            return self._state

    @property
    def history(self) -> tuple[LifecycleTransition, ...]:
        with self._lock:
            return tuple(self._history)

    def transition(self, target: TerminalLifecycleState, reason: str) -> TerminalLifecycleState:
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("transition reason is required")
        with self._lock:
            if target is self._state:
                return self._state
            if target not in self._ALLOWED[self._state]:
                raise InvalidLifecycleTransition(
                    f"mt5.lifecycle.invalid_transition:{self._state.value}->{target.value}"
                )
            self._history.append(
                LifecycleTransition(
                    previous=self._state,
                    current=target,
                    observed_at=datetime.now(UTC),
                    reason=reason,
                )
            )
            self._state = target
            if len(self._history) > 256:
                del self._history[:-256]
            return self._state

    def fail(self, reason: str) -> None:
        if self.state is not TerminalLifecycleState.STOPPED:
            self.transition(TerminalLifecycleState.FAILED, reason)

    def stop(self) -> None:
        if self.state is not TerminalLifecycleState.STOPPED:
            self.transition(TerminalLifecycleState.STOPPED, "runtime_stopped")
