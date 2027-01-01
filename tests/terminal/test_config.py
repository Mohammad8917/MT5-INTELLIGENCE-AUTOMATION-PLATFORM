"""Tests for validated terminal configuration and runtime composition."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from mt5_platform.terminal.config import TerminalConfig
from mt5_platform.terminal.runtime import TerminalRuntime


class TerminalConfigTests(unittest.TestCase):
    @staticmethod
    def _write_config(root: Path, text: str) -> Path:
        path = root / "terminal.toml"
        path.write_text(text, encoding="utf-8")
        return path

    @staticmethod
    def _valid_toml(executable: Path) -> str:
        return f"""
[terminal]
path = "{executable.as_posix()}"
portable = false

[connection]
expected_login = 123456
expected_server = "Broker-Demo"
expected_broker = "Broker Ltd"
freshness_symbol = "EURUSD"
max_tick_age_seconds = 90

[monitor]
interval_seconds = 3
auto_recover = true
"""

    def test_loads_complete_toml_and_resolves_executable_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "terminal64.exe"
            executable.write_bytes(b"terminal")
            config_path = self._write_config(root, self._valid_toml(executable))
            config = TerminalConfig.from_toml(config_path, environ={})
        self.assertEqual(config.executable, executable.resolve())
        self.assertEqual(config.expected_login, 123456)
        self.assertEqual(config.expected_server, "Broker-Demo")
        self.assertEqual(config.expected_broker, "Broker Ltd")
        self.assertEqual(config.freshness_symbol, "EURUSD")
        self.assertEqual(config.max_tick_age_seconds, 90.0)
        self.assertEqual(config.monitor_interval_seconds, 3.0)
        self.assertTrue(config.auto_recover)
        self.assertFalse(config.portable)

    def test_relative_executable_path_is_resolved_from_config_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "terminal64.exe"
            executable.write_bytes(b"terminal")
            text = self._valid_toml(executable).replace(
                executable.as_posix(), "./terminal64.exe"
            )
            config = TerminalConfig.from_toml(
                self._write_config(root, text), environ={}
            )
        self.assertEqual(config.executable, executable.resolve())

    def test_environment_overrides_support_string_booleans_and_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "terminal64.exe"
            executable.write_bytes(b"terminal")
            config = TerminalConfig.from_toml(
                self._write_config(root, self._valid_toml(executable)),
                environ={
                    "MT5_EXPECTED_LOGIN": "654321",
                    "MT5_EXPECTED_SERVER": "Broker-Live",
                    "MT5_EXPECTED_BROKER": "Broker PLC",
                    "MT5_FRESHNESS_SYMBOL": "XAUUSD",
                    "MT5_MAX_TICK_AGE_SECONDS": "45.5",
                    "MT5_MONITOR_INTERVAL_SECONDS": "1.5",
                    "MT5_PORTABLE": "true",
                    "MT5_AUTO_RECOVER": "false",
                },
            )
        self.assertEqual(config.expected_login, 654321)
        self.assertEqual(config.expected_server, "Broker-Live")
        self.assertEqual(config.expected_broker, "Broker PLC")
        self.assertEqual(config.freshness_symbol, "XAUUSD")
        self.assertEqual(config.max_tick_age_seconds, 45.5)
        self.assertEqual(config.monitor_interval_seconds, 1.5)
        self.assertTrue(config.portable)
        self.assertFalse(config.auto_recover)

    def test_rejects_unknown_sections_and_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "terminal64.exe"
            executable.write_bytes(b"terminal")
            text = self._valid_toml(executable) + "\n[unexpected]\nvalue = 1\n"
            with self.assertRaises(ValueError):
                TerminalConfig.from_toml(
                    self._write_config(root, text), environ={}
                )
            text = self._valid_toml(executable).replace(
                "portable = false", "portable = false\nunsafe = true"
            )
            with self.assertRaises(ValueError):
                TerminalConfig.from_toml(
                    self._write_config(root, text), environ={}
                )

    def test_rejects_missing_required_values_and_invalid_types(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "terminal64.exe"
            executable.write_bytes(b"terminal")
            text = self._valid_toml(executable).replace(
                'expected_broker = "Broker Ltd"\n', ""
            )
            with self.assertRaises(ValueError):
                TerminalConfig.from_toml(
                    self._write_config(root, text), environ={}
                )
            with self.assertRaises(ValueError):
                TerminalConfig.from_toml(
                    self._write_config(
                        root, self._valid_toml(executable)
                    ),
                    environ={"MT5_EXPECTED_LOGIN": "not-a-number"},
                )
            with self.assertRaises(ValueError):
                TerminalConfig.from_toml(
                    self._write_config(
                        root, self._valid_toml(executable)
                    ),
                    environ={"MT5_PORTABLE": "yes"},
                )
            with self.assertRaises(ValueError):
                TerminalConfig.from_toml(
                    self._write_config(
                        root, self._valid_toml(executable)
                    ),
                    environ={"MT5_MAX_TICK_AGE_SECONDS": "NaN"},
                )

    def test_rejects_non_table_sections_and_unknown_top_level_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self._write_config(root, 'terminal = "not-a-table"')
            with self.assertRaises(ValueError):
                TerminalConfig.from_toml(path, environ={})
            path = self._write_config(
                root,
                self._valid_toml(root / "terminal64.exe") + "\nextra = true\n",
            )
            with self.assertRaises(ValueError):
                TerminalConfig.from_toml(path, environ={})

    def test_direct_configuration_validation_rejects_invalid_values(self) -> None:
        valid = {
            "executable": Path("C:/MT5/terminal64.exe"),
            "expected_login": 123,
            "expected_server": "Demo",
            "expected_broker": "Broker",
            "freshness_symbol": "EURUSD",
        }
        TerminalConfig(**valid)
        for changes in (
            {"executable": Path("C:/MT5/terminal.exe")},
            {"expected_login": 0},
            {"expected_login": True},
            {"expected_server": " "},
            {"expected_broker": ""},
            {"freshness_symbol": ""},
            {"max_tick_age_seconds": math.nan},
            {"max_tick_age_seconds": 0},
            {"monitor_interval_seconds": math.inf},
            {"monitor_interval_seconds": 0},
            {"portable": "true"},
            {"auto_recover": 1},
        ):
            with self.subTest(changes=changes), self.assertRaises(
                (TypeError, ValueError)
            ):
                TerminalConfig(**(valid | changes))

    def test_runtime_factory_wires_config_to_launcher_and_supervisor(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "terminal64.exe"
            executable.write_bytes(b"terminal")
            config = TerminalConfig(
                executable,
                123456,
                "Broker-Demo",
                "Broker Ltd",
                "EURUSD",
                max_tick_age_seconds=75,
                portable=True,
                monitor_interval_seconds=4,
                auto_recover=False,
            )
            adapter = Mock()
            def stamper(_pid: int) -> int:
                return 123
            runtime = TerminalRuntime.from_config(
                config,
                root / "locks",
                adapter=adapter,
                process_stamper=stamper,
                monitor_enabled=False,
            )
            self.assertEqual(runtime.executable, executable.resolve())
            self.assertIs(runtime.launcher.process_stamper, stamper)
            self.assertIs(runtime.supervisor.adapter, adapter)
            self.assertEqual(runtime.supervisor.expected_login, 123456)
            self.assertEqual(runtime.supervisor.expected_server, "Broker-Demo")
            self.assertEqual(runtime.supervisor.expected_broker, "Broker Ltd")
            self.assertEqual(runtime.supervisor.freshness_symbol, "EURUSD")
            self.assertEqual(runtime.supervisor.max_tick_age_seconds, 75)
            self.assertTrue(runtime.portable)
            self.assertFalse(runtime.auto_recover)
            self.assertEqual(runtime.monitor_interval_seconds, 4)
            runtime.close()
            adapter.shutdown.assert_called_once()


if __name__ == "__main__":
    unittest.main()
