"""Read-only adapter over MetaQuotes' official MetaTrader5 Python package.

No order, position-modification, account-switch or credential-login function is
exposed here. The adapter attaches to the requested local terminal executable
and inspects its current authenticated session.
"""

from __future__ import annotations

import math
import os
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

from .contracts import (
    AccountIdentity,
    ConnectionSnapshot,
    DataFreshness,
    TerminalVersion,
)


class MT5ConnectionError(RuntimeError):
    def __init__(self, key: str, last_error: tuple[int, str] | None = None) -> None:
        super().__init__(key)
        self.key = key
        self.last_error = last_error


class _TerminalInfo(Protocol):
    connected: bool
    path: str
    build: int
    company: str


class _AccountInfo(Protocol):
    login: int
    server: str
    company: str
    name: str
    currency: str
    trade_mode: int
    leverage: int
    balance: float
    credit: float
    profit: float
    equity: float
    margin: float
    margin_free: float
    margin_level: float
    trade_allowed: bool
    trade_expert: bool


class _TickInfo(Protocol):
    time: float


class MT5API(Protocol):
    def initialize(self, *args: object, **kwargs: object) -> bool: ...
    def shutdown(self) -> None: ...
    def terminal_info(self) -> _TerminalInfo | None: ...
    def account_info(self) -> _AccountInfo | None: ...
    def version(self) -> tuple[int, int, str] | None: ...
    def last_error(self) -> object: ...
    def symbol_info_tick(self, symbol: str) -> _TickInfo | None: ...


def _validate_identity_inputs(
    expected_login: int | None,
    expected_server: str | None,
    expected_broker: str | None,
    freshness_symbol: str | None,
    max_tick_age_seconds: float,
) -> None:
    if expected_login is not None and (
        isinstance(expected_login, bool)
        or not isinstance(expected_login, int)
        or expected_login <= 0
    ):
        raise ValueError("expected_login must be a positive integer")
    for field_name, value in (
        ("expected_server", expected_server),
        ("expected_broker", expected_broker),
        ("freshness_symbol", freshness_symbol),
    ):
        if value is not None and (
            not isinstance(value, str) or not value.strip()
        ):
            raise ValueError("{} must be a non-empty string".format(field_name))
    try:
        age_is_finite = math.isfinite(max_tick_age_seconds)
    except (OverflowError, TypeError, ValueError):
        age_is_finite = False
    if (
        isinstance(max_tick_age_seconds, bool)
        or not isinstance(max_tick_age_seconds, (int, float))
        or not age_is_finite
        or max_tick_age_seconds < 0
    ):
        raise ValueError("max_tick_age_seconds must be finite and non-negative")


class OfficialMetaTrader5Adapter:
    def __init__(self, api: MT5API | None = None) -> None:
        self._api = api
        self._initialized = False

    def _module(self) -> MT5API:
        if self._api is None:
            try:
                module: ModuleType = import_module("MetaTrader5")
            except ImportError as error:
                raise MT5ConnectionError("mt5.api.unavailable") from error
            self._api = cast(MT5API, module)
        return self._api

    @staticmethod
    def _error(api: MT5API) -> tuple[int, str] | None:
        try:
            value = api.last_error()
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return None
        if not isinstance(value, tuple) or len(value) != 2:
            return None
        code, message = value
        if isinstance(code, bool) or not isinstance(code, int) or not isinstance(message, str):
            return None
        return code, message

    def connect(
        self,
        terminal_path: Path,
        *,
        expected_login: int | None = None,
        expected_server: str | None = None,
        expected_broker: str | None = None,
        freshness_symbol: str | None = None,
        max_tick_age_seconds: float = 120.0,
        timeout_ms: int = 10_000,
        portable: bool = False,
    ) -> ConnectionSnapshot:
        if self._initialized:
            raise MT5ConnectionError("mt5.api.already_initialized")
        path = Path(terminal_path).expanduser().resolve()
        if not path.is_file() or path.name.lower() != "terminal64.exe":
            raise MT5ConnectionError("mt5.terminal.invalid_path")
        _validate_identity_inputs(
            expected_login,
            expected_server,
            expected_broker,
            freshness_symbol,
            max_tick_age_seconds,
        )
        if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or timeout_ms <= 0:
            raise ValueError("timeout_ms must be a positive integer")
        if not isinstance(portable, bool):
            raise ValueError("portable must be a boolean")

        api = self._module()
        try:
            initialized = api.initialize(
                path=str(path),
                timeout=timeout_ms,
                portable=portable,
            )
        except (OSError, RuntimeError, TypeError) as error:
            raise MT5ConnectionError("mt5.api.initialize_failed", self._error(api)) from error
        if not initialized:
            raise MT5ConnectionError("mt5.api.initialize_failed", self._error(api))
        self._initialized = True

        try:
            terminal = api.terminal_info()
            if terminal is None:
                raise MT5ConnectionError("mt5.api.terminal_info_unavailable", self._error(api))
            connected = bool(terminal.connected)
            raw_account = api.account_info()
            account = self._account(raw_account)
            version = self._version(api.version())
            observed_path, path_matches, build_matches = self._terminal_identity(
                terminal, path, version
            )
            terminal_broker_matches = bool(
                expected_broker
                and terminal.company.strip().casefold() == expected_broker.strip().casefold()
            )
            # Missing broker, server, or login expectations fail closed.
            matches = bool(
                account is not None
                and expected_login is not None
                and expected_server is not None
                and expected_broker is not None
                and account.login == expected_login
                and account.server.casefold() == expected_server.casefold()
                and account.company is not None
                and account.company.casefold() == expected_broker.casefold()
            )
            freshness, tick_time = self._freshness(api, freshness_symbol, max_tick_age_seconds)
            return ConnectionSnapshot(
                observed_at=datetime.now(UTC),
                terminal_path=path,
                terminal_version=version,
                terminal_connected=connected,
                account=account,
                expected_login=expected_login,
                expected_server=expected_server,
                account_matches=matches,
                data_freshness=freshness,
                tick_time_utc=tick_time,
                last_error=self._error(api),
                expected_broker=expected_broker,
                observed_terminal_path=observed_path,
                terminal_path_matches=path_matches,
                terminal_build_matches=build_matches,
                terminal_broker_matches=terminal_broker_matches,
                terminal_responsive=True,
            )
        except MT5ConnectionError:
            self.shutdown()
            raise
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as error:
            self.shutdown()
            raise MT5ConnectionError("mt5.api.snapshot_failed", self._error(api)) from error

    def observe(
        self,
        terminal_path: Path,
        *,
        expected_login: int,
        expected_server: str,
        expected_broker: str,
        freshness_symbol: str | None = None,
        max_tick_age_seconds: float = 120.0,
    ) -> ConnectionSnapshot:
        """Read a fresh snapshot without reinitializing the active terminal."""
        if not self._initialized:
            raise MT5ConnectionError("mt5.api.not_initialized")
        path = Path(terminal_path).expanduser().resolve()
        if not path.is_file() or path.name.lower() != "terminal64.exe":
            raise MT5ConnectionError("mt5.terminal.invalid_path")
        _validate_identity_inputs(
            expected_login,
            expected_server,
            expected_broker,
            freshness_symbol,
            max_tick_age_seconds,
        )

        api = self._module()
        try:
            terminal = api.terminal_info()
            if terminal is None:
                raise MT5ConnectionError("mt5.api.terminal_info_unavailable", self._error(api))
            connected = bool(terminal.connected)
            account = self._account(api.account_info())
            version = self._version(api.version())
            observed_path, path_matches, build_matches = self._terminal_identity(
                terminal, path, version
            )
            terminal_broker_matches = (
                terminal.company.strip().casefold() == expected_broker.strip().casefold()
            )
            matches = bool(
                account is not None
                and account.login == expected_login
                and account.server.casefold() == expected_server.casefold()
                and account.company is not None
                and account.company.casefold() == expected_broker.casefold()
            )
            freshness, tick_time = self._freshness(api, freshness_symbol, max_tick_age_seconds)
            return ConnectionSnapshot(
                observed_at=datetime.now(UTC),
                terminal_path=path,
                terminal_version=version,
                terminal_connected=connected,
                account=account,
                expected_login=expected_login,
                expected_server=expected_server,
                account_matches=matches,
                data_freshness=freshness,
                tick_time_utc=tick_time,
                last_error=self._error(api),
                expected_broker=expected_broker,
                observed_terminal_path=observed_path,
                terminal_path_matches=path_matches,
                terminal_build_matches=build_matches,
                terminal_broker_matches=terminal_broker_matches,
                terminal_responsive=True,
            )
        except MT5ConnectionError:
            raise
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as error:
            raise MT5ConnectionError("mt5.api.snapshot_failed", self._error(api)) from error

    @staticmethod
    def _terminal_identity(
        terminal: _TerminalInfo,
        requested_path: Path,
        version: TerminalVersion | None,
    ) -> tuple[Path | None, bool, bool]:
        raw_path = _optional_text(terminal.path)
        observed_path = Path(raw_path).expanduser().resolve() if raw_path else None
        if observed_path is None:
            path_matches = False
        else:
            observed_directory = (
                observed_path.parent
                if observed_path.name.casefold() == "terminal64.exe"
                else observed_path
            )
            path_matches = os.path.normcase(str(observed_directory)) == os.path.normcase(
                str(requested_path.parent)
            )
        observed_build = _optional_int(terminal.build)
        build_matches = (
            version is not None and observed_build is not None and observed_build == version.build
        )
        return observed_path, path_matches, build_matches

    @staticmethod
    def _account(raw: _AccountInfo | None) -> AccountIdentity | None:
        if raw is None:
            return None
        login = _optional_int(raw.login)
        server = _optional_text(raw.server)
        if login is None or login <= 0 or server is None:
            return None
        return AccountIdentity(
            login=login,
            server=server,
            company=_optional_text(raw.company),
            name=_optional_text(raw.name),
            currency=_optional_text(raw.currency),
            trade_mode=_optional_int(raw.trade_mode),
            leverage=_optional_int(raw.leverage),
            balance=_optional_float(raw.balance),
            credit=_optional_float(raw.credit),
            profit=_optional_float(raw.profit),
            equity=_optional_float(raw.equity),
            margin=_optional_float(raw.margin),
            margin_free=_optional_float(raw.margin_free),
            margin_level=_optional_float(raw.margin_level),
            trade_allowed=_optional_bool(raw.trade_allowed),
            trade_expert=_optional_bool(raw.trade_expert),
        )

    @staticmethod
    def _version(raw: tuple[int, int, str] | None) -> TerminalVersion | None:
        # MetaQuotes documents version() as (terminal version, build, release date).
        if raw is None or len(raw) < 2:
            return None
        try:
            return TerminalVersion(
                major=raw[0],
                minor=0,
                build=raw[1],
                release_date=raw[2] if len(raw) > 2 else None,
            )
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _freshness(
        api: MT5API, symbol: str | None, max_age_seconds: float
    ) -> tuple[DataFreshness, datetime | None]:
        if not symbol:
            return DataFreshness.UNKNOWN, None
        tick = api.symbol_info_tick(symbol)
        raw_time = tick.time if tick is not None else None
        if not isinstance(raw_time, (int, float)) or raw_time <= 0:
            return DataFreshness.UNKNOWN, None
        tick_time = datetime.fromtimestamp(float(raw_time), UTC)
        age = (datetime.now(UTC) - tick_time).total_seconds()
        if age < -5:
            return DataFreshness.INVALID, tick_time
        return (
            DataFreshness.FRESH if age <= max_age_seconds else DataFreshness.STALE,
            tick_time,
        )

    def shutdown(self) -> None:
        if self._api is not None and self._initialized:
            try:
                self._api.shutdown()
            finally:
                self._initialized = False

    def __enter__(self) -> OfficialMetaTrader5Adapter:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.shutdown()


def _optional_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _optional_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _optional_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None
