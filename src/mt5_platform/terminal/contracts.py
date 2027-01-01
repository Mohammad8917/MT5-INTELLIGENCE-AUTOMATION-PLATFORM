"""Typed, read-only contracts for MT5 terminal lifecycle and connection state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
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
    INVALID = "invalid"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class TerminalVersion:
    major: int
    minor: int
    build: int
    release_date: str | None = None

    def __post_init__(self) -> None:
        if any(
            isinstance(value, bool) or not isinstance(value, int) or value < 0
            for value in (self.major, self.minor, self.build)
        ):
            raise ValueError("terminal version components must be non-negative integers")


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
        if (
            isinstance(self.login, bool)
            or not isinstance(self.login, int)
            or self.login <= 0
            or not isinstance(self.server, str)
            or not self.server.strip()
        ):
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
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(value)
            ):
                raise ValueError("account monetary values must be finite numbers")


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
        if not isinstance(self.terminal_path, Path) or not self.terminal_path.is_absolute():
            raise ValueError("terminal_path must be an absolute Path")
        if not isinstance(self.data_freshness, DataFreshness):
            raise ValueError("data_freshness must be a DataFreshness value")
        if (
            self.observed_at.tzinfo is None
            or self.observed_at.utcoffset() != timedelta(0)
        ):
            raise ValueError("observed_at must be UTC")
        if self.tick_time_utc is not None and (
            self.tick_time_utc.tzinfo is None
            or self.tick_time_utc.utcoffset() != timedelta(0)
        ):
            raise ValueError("tick_time_utc must be UTC")
        if self.expected_login is not None and (
            isinstance(self.expected_login, bool)
            or not isinstance(self.expected_login, int)
            or self.expected_login <= 0
        ):
            raise ValueError("expected login must be positive")
        if self.expected_server is not None and (
            not isinstance(self.expected_server, str) or not self.expected_server.strip()
        ):
            raise ValueError("expected server cannot be empty")
        if self.expected_broker is not None and (
            not isinstance(self.expected_broker, str) or not self.expected_broker.strip()
        ):
            raise ValueError("expected broker cannot be empty")
        if self.account_matches:
            if (
                self.account is None
                or self.expected_login is None
                or self.expected_server is None
                or self.expected_broker is None
                or self.account.login != self.expected_login
                or self.account.server.casefold() != self.expected_server.casefold()
                or self.account.company is None
                or self.account.company.casefold() != self.expected_broker.casefold()
            ):
                raise ValueError("account_matches contradicts expected account identity")
        if self.terminal_path_matches and (
            self.observed_terminal_path is None
            or not self.observed_terminal_path.is_absolute()
        ):
            raise ValueError("terminal_path_matches requires an absolute observed path")
        if self.terminal_build_matches and self.terminal_version is None:
            raise ValueError("terminal_build_matches requires a terminal version")
        if self.terminal_broker_matches and self.expected_broker is None:
            raise ValueError("terminal_broker_matches requires an expected broker")
        if (
            self.data_freshness in {DataFreshness.FRESH, DataFreshness.STALE, DataFreshness.INVALID}
            and self.tick_time_utc is None
        ):
            raise ValueError("fresh or stale data requires an observed tick time")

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
