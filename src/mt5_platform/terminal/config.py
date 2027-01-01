"""Validated TOML and environment configuration for the MT5 terminal runtime."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from pathlib import Path


@dataclass(frozen=True, slots=True)
class TerminalConfig:
    executable: Path
    expected_login: int
    expected_server: str
    expected_broker: str
    freshness_symbol: str
    max_tick_age_seconds: float = 120.0
    portable: bool = False
    monitor_interval_seconds: float = 2.0
    auto_recover: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.executable, Path):
            raise TypeError("executable must be a pathlib.Path")
        if self.executable.name.casefold() != "terminal64.exe":
            raise ValueError("executable must point to terminal64.exe")
        if (
            isinstance(self.expected_login, bool)
            or not isinstance(self.expected_login, int)
            or self.expected_login <= 0
        ):
            raise ValueError("expected_login must be a positive integer")
        if not isinstance(self.expected_server, str) or not self.expected_server.strip():
            raise ValueError("expected_server is required")
        if not isinstance(self.expected_broker, str) or not self.expected_broker.strip():
            raise ValueError("expected_broker is required")
        if not isinstance(self.freshness_symbol, str) or not self.freshness_symbol.strip():
            raise ValueError("freshness_symbol is required")
        if (
            isinstance(self.max_tick_age_seconds, bool)
            or not isinstance(self.max_tick_age_seconds, (int, float))
            or not isfinite(self.max_tick_age_seconds)
            or self.max_tick_age_seconds <= 0
        ):
            raise ValueError("max_tick_age_seconds must be finite and positive")
        if (
            isinstance(self.monitor_interval_seconds, bool)
            or not isinstance(self.monitor_interval_seconds, (int, float))
            or not isfinite(self.monitor_interval_seconds)
            or self.monitor_interval_seconds <= 0
        ):
            raise ValueError("monitor_interval_seconds must be finite and positive")
        if not isinstance(self.portable, bool) or not isinstance(self.auto_recover, bool):
            raise ValueError("portable and auto_recover must be booleans")

    @classmethod
    def from_toml(
        cls,
        path: Path,
        *,
        environ: Mapping[str, str] | None = None,
    ) -> TerminalConfig:
        config_path = Path(path).expanduser().resolve()
        with config_path.open("rb") as stream:
            raw = tomllib.load(stream)
        if not isinstance(raw, dict):
            raise ValueError("configuration root must be a TOML table")
        unknown_sections = set(raw) - {"terminal", "connection", "monitor"}
        if unknown_sections:
            raise ValueError(f"unknown configuration sections: {sorted(unknown_sections)}")

        terminal = _section(raw, "terminal", {"path", "portable"})
        connection = _section(
            raw,
            "connection",
            {
                "expected_login",
                "expected_server",
                "expected_broker",
                "freshness_symbol",
                "max_tick_age_seconds",
            },
        )
        monitor = _section(raw, "monitor", {"interval_seconds", "auto_recover"})
        environment = os.environ if environ is None else environ

        raw_path = _override(environment, "MT5_TERMINAL_PATH", terminal.get("path"))
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("terminal.path or MT5_TERMINAL_PATH is required")
        executable = Path(raw_path).expanduser()
        if not executable.is_absolute():
            executable = config_path.parent / executable
        executable = executable.resolve()

        login = _override(
            environment, "MT5_EXPECTED_LOGIN", connection.get("expected_login")
        )
        if isinstance(login, str):
            try:
                login = int(login)
            except ValueError as error:
                raise ValueError("MT5_EXPECTED_LOGIN must be an integer") from error
        if isinstance(login, bool) or not isinstance(login, int):
            raise ValueError("connection.expected_login is required and must be an integer")

        server = _required_string(
            _override(environment, "MT5_EXPECTED_SERVER", connection.get("expected_server")),
            "expected_server",
        )
        broker = _required_string(
            _override(environment, "MT5_EXPECTED_BROKER", connection.get("expected_broker")),
            "expected_broker",
        )
        symbol = _required_string(
            _override(environment, "MT5_FRESHNESS_SYMBOL", connection.get("freshness_symbol")),
            "freshness_symbol",
        )
        max_age = _float_value(
            _override(
                environment,
                "MT5_MAX_TICK_AGE_SECONDS",
                connection.get("max_tick_age_seconds", 120.0),
            ),
            "max_tick_age_seconds",
        )
        interval = _float_value(
            _override(
                environment,
                "MT5_MONITOR_INTERVAL_SECONDS",
                monitor.get("interval_seconds", 2.0),
            ),
            "monitor.interval_seconds",
        )
        portable = _bool_value(
            _override(environment, "MT5_PORTABLE", terminal.get("portable", False)),
            "terminal.portable",
        )
        auto_recover = _bool_value(
            _override(
                environment, "MT5_AUTO_RECOVER", monitor.get("auto_recover", True)
            ),
            "monitor.auto_recover",
        )
        return cls(
            executable=executable,
            expected_login=login,
            expected_server=server,
            expected_broker=broker,
            freshness_symbol=symbol,
            max_tick_age_seconds=max_age,
            portable=portable,
            monitor_interval_seconds=interval,
            auto_recover=auto_recover,
        )


def _section(
    raw: dict[str, object], name: str, allowed: set[str]
) -> dict[str, object]:
    value = raw.get(name, {})
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a TOML table")
    unknown = set(value) - allowed
    if unknown:
        raise ValueError(f"unknown keys in {name}: {sorted(unknown)}")
    return value


def _override(
    environment: Mapping[str, str], key: str, value: object
) -> object:
    return environment[key] if key in environment else value


def _required_string(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")
    return value.strip()


def _float_value(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{name} must be numeric")
    try:
        result = float(value)
    except ValueError as error:
        raise ValueError(f"{name} must be numeric") from error
    if not isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _bool_value(value: object, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized == "true":
            return True
        if normalized == "false":
            return False
    raise ValueError(f"{name} must be a boolean")
