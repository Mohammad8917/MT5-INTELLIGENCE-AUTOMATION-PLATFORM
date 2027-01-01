"""Read-only adapter over MetaQuotes' official MetaTrader5 Python package.

No order, position-modification, account-switch or credential-login function is
exposed here. The adapter attaches to the requested local terminal executable
and inspects its current authenticated session.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Protocol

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


class MT5API(Protocol):
    def initialize(self, *args: object, **kwargs: object) -> bool: ...
    def shutdown(self) -> None: ...
    def terminal_info(self) -> object | None: ...
    def account_info(self) -> object | None: ...
    def version(self) -> tuple[object, ...] | None: ...
    def last_error(self) -> tuple[int, str]: ...
    def symbol_info_tick(self, symbol: str) -> object | None: ...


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
            self._api = module  # type: ignore[assignment]
        return self._api

    @staticmethod
    def _error(api: MT5API) -> tuple[int, str] | None:
        try:
            value = api.last_error()
            if isinstance(value, tuple) and len(value) >= 2:
                return int(value[0]), str(value[1])
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return None
        return None

    def connect(
        self,
        terminal_path: Path,
        *,
        expected_login: int | None = None,
        expected_server: str | None = None,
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
        if timeout_ms <= 0 or max_tick_age_seconds < 0:
            raise ValueError("timeout and freshness limits must be valid")

        api = self._module()
        try:
            initialized = api.initialize(
                path=str(path),
                timeout=timeout_ms,
                portable=portable,
            )
        except (OSError, RuntimeError, TypeError) as error:
            raise MT5ConnectionError(
                "mt5.api.initialize_failed", self._error(api)
            ) from error
        if not initialized:
            raise MT5ConnectionError("mt5.api.initialize_failed", self._error(api))
        self._initialized = True

        try:
            terminal = api.terminal_info()
            if terminal is None:
                raise MT5ConnectionError(
                    "mt5.api.terminal_info_unavailable", self._error(api)
                )
            connected = bool(getattr(terminal, "connected", False))
            raw_account = api.account_info()
            account = self._account(raw_account)
            raw_version = api.version()
            version = self._version(raw_version)
            # A current account is not "verified" unless the caller supplied
            # both expected identity dimensions. Missing expectations fail closed.
            matches = bool(
                account is not None
                and expected_login is not None
                and expected_server is not None
                and account.login == expected_login
                and account.server.casefold() == expected_server.casefold()
            )
            freshness, tick_time = self._freshness(
                api, freshness_symbol, max_tick_age_seconds
            )
            return ConnectionSnapshot(
                observed_at=datetime.now(timezone.utc),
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
            )
        except MT5ConnectionError:
            self.shutdown()
            raise
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as error:
            self.shutdown()
            raise MT5ConnectionError(
                "mt5.api.snapshot_failed", self._error(api)
            ) from error

    def observe(
        self,
        terminal_path: Path,
        *,
        expected_login: int,
        expected_server: str,
        freshness_symbol: str | None = None,
        max_tick_age_seconds: float = 120.0,
    ) -> ConnectionSnapshot:
        """Read a fresh snapshot without reinitializing the active terminal."""
        if not self._initialized:
            raise MT5ConnectionError("mt5.api.not_initialized")
        path = Path(terminal_path).expanduser().resolve()
        if not path.is_file() or path.name.lower() != "terminal64.exe":
            raise MT5ConnectionError("mt5.terminal.invalid_path")
        if expected_login <= 0 or not expected_server.strip():
            raise ValueError("expected login and server are required")
        if max_tick_age_seconds < 0:
            raise ValueError("max_tick_age_seconds must be non-negative")

        api = self._module()
        try:
            terminal = api.terminal_info()
            if terminal is None:
                raise MT5ConnectionError(
                    "mt5.api.terminal_info_unavailable", self._error(api)
                )
            connected = bool(getattr(terminal, "connected", False))
            account = self._account(api.account_info())
            version = self._version(api.version())
            matches = bool(
                account is not None
                and account.login == expected_login
                and account.server.casefold() == expected_server.casefold()
            )
            freshness, tick_time = self._freshness(
                api, freshness_symbol, max_tick_age_seconds
            )
            return ConnectionSnapshot(
                observed_at=datetime.now(timezone.utc),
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
            )
        except MT5ConnectionError:
            raise
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as error:
            raise MT5ConnectionError(
                "mt5.api.snapshot_failed", self._error(api)
            ) from error

    @staticmethod
    def _account(raw: object | None) -> AccountIdentity | None:
        if raw is None:
            return None
        try:
            login = int(getattr(raw, "login"))
            server = str(getattr(raw, "server")).strip()
        except (AttributeError, TypeError, ValueError):
            return None
        if login <= 0 or not server:
            return None
        return AccountIdentity(
            login=login,
            server=server,
            company=_optional_text(getattr(raw, "company", None)),
            name=_optional_text(getattr(raw, "name", None)),
            currency=_optional_text(getattr(raw, "currency", None)),
            trade_mode=_optional_int(getattr(raw, "trade_mode", None)),
            leverage=_optional_int(getattr(raw, "leverage", None)),
            balance=_optional_float(getattr(raw, "balance", None)),
            credit=_optional_float(getattr(raw, "credit", None)),
            profit=_optional_float(getattr(raw, "profit", None)),
            equity=_optional_float(getattr(raw, "equity", None)),
            margin=_optional_float(getattr(raw, "margin", None)),
            margin_free=_optional_float(getattr(raw, "margin_free", None)),
            margin_level=_optional_float(getattr(raw, "margin_level", None)),
            trade_allowed=_optional_bool(getattr(raw, "trade_allowed", None)),
            trade_expert=_optional_bool(getattr(raw, "trade_expert", None)),
        )

    @staticmethod
    def _version(raw: tuple[object, ...] | None) -> TerminalVersion | None:
        # MetaQuotes documents version() as (terminal version, build, release date).
        if not isinstance(raw, tuple) or len(raw) < 2:
            return None
        try:
            return TerminalVersion(
                major=int(raw[0]),
                minor=0,
                build=int(raw[1]),
                release_date=str(raw[2]) if len(raw) > 2 else None,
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
        raw_time = getattr(tick, "time", None) if tick is not None else None
        if not isinstance(raw_time, (int, float)) or raw_time <= 0:
            return DataFreshness.UNKNOWN, None
        tick_time = datetime.fromtimestamp(float(raw_time), timezone.utc)
        age = (datetime.now(timezone.utc) - tick_time).total_seconds()
        if age < -5:
            return DataFreshness.UNKNOWN, tick_time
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

    def __enter__(self) -> "OfficialMetaTrader5Adapter":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.shutdown()


def _optional_text(value: object) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _optional_int(value: object) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _optional_float(value: object) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _optional_bool(value: object) -> bool | None:
    return bool(value) if value is not None else None
