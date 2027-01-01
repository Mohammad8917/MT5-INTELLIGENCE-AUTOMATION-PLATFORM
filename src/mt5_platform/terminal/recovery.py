"""Bounded connection recovery; never retries authentication or trading actions."""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


class RecoveryFailed(RuntimeError):
    pass


class ConnectionRecovery:
    def __init__(
        self,
        *,
        max_attempts: int = 3,
        base_delay_seconds: float = 0.5,
        max_delay_seconds: float = 5.0,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        if (
            max_attempts < 1
            or base_delay_seconds < 0
            or max_delay_seconds < base_delay_seconds
        ):
            raise ValueError("invalid recovery limits")
        self.max_attempts = max_attempts
        self.base_delay_seconds = base_delay_seconds
        self.max_delay_seconds = max_delay_seconds
        self.sleep = sleep
        self.jitter = jitter

    def run(
        self,
        reconnect: Callable[[], T],
        *,
        is_retryable: Callable[[Exception], bool],
    ) -> T:
        last_error: Exception | None = None
        for attempt in range(self.max_attempts):
            try:
                return reconnect()
            except Exception as error:
                last_error = error
                if attempt + 1 >= self.max_attempts or not is_retryable(error):
                    break
                ceiling = min(
                    self.max_delay_seconds,
                    self.base_delay_seconds * (2**attempt),
                )
                self.sleep(ceiling * (0.5 + 0.5 * min(1.0, max(0.0, self.jitter()))))
        raise RecoveryFailed("mt5.connection.recovery_failed") from last_error
