"""Typed, read-only contracts for MT5 terminal lifecycle and connection state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from math import isfinite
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
    CONNECTED = "connected"
    DEGRADED = "degraded"
    RECOVERING = "recovering"
    FAILED = "failed"
    STOPPED = "stopped"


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

    def __post_init__(self) -> None:
        if self.login <= 0 or not self.server.strip():
            raise ValueError("account login and server are required")
        for value in (
            self.balance,
            self.credit,
            self.profit,
            self.equity,
            self.margin,
            self.margin_free,
            self.margin_level,
        ):
            if value is not None and not isfinite(value):
                raise ValueError("account monetary values must be finite")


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
    expected_broker: str | None = None
    observed_terminal_path: Path | None = None
    terminal_path_matches: bool = False
    terminal_build_matches: bool = False
    terminal_broker_matches: bool = False
    terminal_responsive: bool = False

    def __post_init__(self) -> None:
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware")
        if self.tick_time_utc is not None and (
            self.tick_time_utc.tzinfo is None or self.tick_time_utc.utcoffset() is None
        ):
            raise ValueError("tick_time_utc must be timezone-aware")
        if self.expected_login is not None and self.expected_login <= 0:
            raise ValueError("expected login must be positive")
        if self.expected_server is not None and not self.expected_server.strip():
            raise ValueError("expected server cannot be empty")
        if self.expected_broker is not None and not self.expected_broker.strip():
            raise ValueError("expected broker cannot be empty")

    @property
    def broker_connected(self) -> bool:
        return self.terminal_responsive and self.terminal_connected

    @property
    def account_verified(self) -> bool:
        return (
            self.broker_connected
            and self.account is not None
            and self.account_matches
            and self.terminal_path_matches
            and self.terminal_build_matches
            and self.terminal_broker_matches
        )

    @property
    def connection_ready(self) -> bool:
        return self.account_verified and self.data_freshness is DataFreshness.FRESH
