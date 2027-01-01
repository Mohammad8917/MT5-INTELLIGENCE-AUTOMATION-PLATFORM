"""Typed, read-only contracts for MT5 terminal lifecycle and connection state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path


class WindowState(StrEnum):
    VISIBLE = "visible"
    MINIMIZED = "minimized"
    HIDDEN = "hidden"
    NOT_RESPONDING = "not_responding"
    PROCESS_EXITED = "process_exited"
    UNKNOWN = "unknown"


class ConnectionState(StrEnum):
    DISCONNECTED = "disconnected"
    TERMINAL_READY = "terminal_ready"
    BROKER_CONNECTED = "broker_connected"
    ACCOUNT_VERIFIED = "account_verified"
    DEGRADED = "degraded"
    RECOVERING = "recovering"
    FAILED = "failed"


class DataFreshness(StrEnum):
    FRESH = "fresh"
    STALE = "stale"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class TerminalVersion:
    major: int
    minor: int
    build: int
    release_date: str | None = None

    def __post_init__(self) -> None:
        if min(self.major, self.minor, self.build) < 0:
            raise ValueError("terminal version components cannot be negative")


@dataclass(frozen=True, slots=True)
class AccountIdentity:
    login: int
    server: str
    company: str | None = None
    name: str | None = None
    currency: str | None = None
    trade_mode: int | None = None
    leverage: int | None = None
    balance: float | None = None
    credit: float | None = None
    profit: float | None = None
    equity: float | None = None
    margin: float | None = None
    margin_free: float | None = None
    margin_level: float | None = None
    trade_allowed: bool | None = None
    trade_expert: bool | None = None


@dataclass(frozen=True, slots=True)
class ConnectionSnapshot:
    observed_at: datetime
    terminal_path: Path
    terminal_version: TerminalVersion | None
    terminal_connected: bool
    account: AccountIdentity | None
    expected_login: int | None
    expected_server: str | None
    account_matches: bool
    data_freshness: DataFreshness
    tick_time_utc: datetime | None
    last_error: tuple[int, str] | None

    @property
    def broker_connected(self) -> bool:
        return self.terminal_connected and self.account is not None

    @property
    def account_verified(self) -> bool:
        return self.broker_connected and self.account_matches
