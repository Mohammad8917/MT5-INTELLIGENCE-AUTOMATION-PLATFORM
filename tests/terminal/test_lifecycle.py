"""Regression tests for MT5 lifecycle and read-only connection contracts."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import NoReturn
from unittest.mock import Mock, patch

from mt5_platform.terminal.connection import (
    MT5ConnectionError,
    OfficialMetaTrader5Adapter,
)
from mt5_platform.terminal.contracts import (
    AccountIdentity,
    ConnectionSnapshot,
    ConnectionState,
    DataFreshness,
    TerminalVersion,
    WindowState,
)
from mt5_platform.terminal.launcher import TerminalLauncher, TerminalLaunchError
from mt5_platform.terminal.monitor import (
    ConnectionMonitor,
    TerminalProcessIdentityUnverifiedError,
    TerminalWindowMissingError,
    TerminalWindowStateUnknownError,
    TerminalWindowUnresponsiveError,
)
from mt5_platform.terminal.recovery import ConnectionRecovery, RecoveryFailed
from mt5_platform.terminal.runtime import TerminalRuntime
from mt5_platform.terminal.single_instance import LaunchLock, LaunchLockError
from mt5_platform.terminal.state_machine import ConnectionStateMachine
from mt5_platform.terminal.supervisor import ConnectionSupervisor
from mt5_platform.terminal.window_state import (
    TerminalObservation,
    WindowControlError,
    WindowObservation,
    activate_and_maximize,
)


class _FakeProcess:
    pid = 456

    def poll(self) -> int | None:
        return None


class _FakeMT5:
    def __init__(
        self,
        *,
        connected: bool = True,
        account: bool = True,
        initialize: bool = True,
        tick_age: int | float = 0,
    ) -> None:
        self.initialize_result = initialize
        self.connected = connected
        self.account_present = account
        self.tick_age = tick_age
        self.shutdown_calls = 0
        self.initialize_calls = []
        self.terminal_path = None
        self.login = 123456
        self.server = "Broker-Demo"

    def initialize(self, *args: object, **kwargs: object) -> bool:
        self.initialize_calls.append((args, kwargs))
        self.terminal_path = kwargs.get("path")
        return self.initialize_result

    def shutdown(self) -> None:
        self.shutdown_calls += 1

    def terminal_info(self) -> SimpleNamespace:
        return SimpleNamespace(
            connected=self.connected,
            path=str(Path(self.terminal_path).parent),
            build=4600,
            company="Broker Ltd",
        )

    def account_info(self) -> SimpleNamespace | None:
        if not self.account_present:
            return None
        return SimpleNamespace(
            login=self.login,
            server=self.server,
            company="Broker Ltd",
            name="Demo Account",
            currency="USD",
            trade_mode=0,
            leverage=100,
            balance=10000.0,
            credit=0.0,
            profit=12.5,
            equity=10012.5,
            margin=100.0,
            margin_free=9912.5,
            margin_level=10012.5,
            trade_allowed=True,
            trade_expert=False,
        )

    def version(self) -> tuple[int, int, str]:
        return (500, 4600, "01 Jan 2027")

    def last_error(self) -> tuple[int, str]:
        return (1, "success")

    def symbol_info_tick(self, symbol: str) -> SimpleNamespace:
        return SimpleNamespace(time=datetime.now(UTC).timestamp() - self.tick_age)


class LifecycleTests(unittest.TestCase):
    def _executable(self, directory: str) -> Path:
        path = Path(directory) / "terminal64.exe"
        path.write_bytes(b"test executable")
        return path

    def test_launch_starts_closed_terminal_and_returns_pid(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            observations = iter(({}, {456: str(executable)}))
            starter = Mock(return_value=_FakeProcess())
            launcher = TerminalLauncher(
                Path(directory) / "locks",
                process_lister=lambda: next(observations),
                process_starter=starter,
                monotonic=lambda: 1.0,
                process_stamper=lambda _pid: 987,
            )
            result = launcher.launch(executable, portable=True)
            self.assertEqual(result.pid, 456)
            self.assertEqual(result.process_stamp, 987)
            self.assertFalse(result.reused_existing)
            command = starter.call_args.args[0]
            self.assertEqual(Path(command[0]).resolve(), executable.resolve())
            self.assertEqual(command[1:], ["/portable"])

    def test_launch_reuses_one_existing_instance_without_starting_another(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            starter = Mock()
            launcher = TerminalLauncher(
                Path(directory) / "locks",
                process_lister=lambda: {456: str(executable)},
                process_starter=starter,
                process_stamper=lambda _pid: 654,
            )
            result = launcher.launch(executable)
            self.assertTrue(result.reused_existing)
            self.assertEqual(result.pid, 456)
            self.assertEqual(result.process_stamp, 654)
            starter.assert_not_called()

    def test_launch_rejects_duplicate_processes_appearing_during_startup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            observations = iter(
                (
                    {},
                    {456: str(executable), 789: str(executable)},
                )
            )
            launcher = TerminalLauncher(
                Path(directory) / "locks",
                process_lister=lambda: next(observations),
                process_starter=Mock(return_value=_FakeProcess()),
                monotonic=lambda: 1.0,
            )
            with self.assertRaises(TerminalLaunchError) as caught:
                launcher.launch(executable)
            self.assertEqual(caught.exception.key, "mt5.launch.ambiguous_instances")

    def test_launch_rejects_ambiguous_existing_instances(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            launcher = TerminalLauncher(
                Path(directory) / "locks",
                process_lister=lambda: {
                    1: str(executable),
                    2: str(executable),
                },
            )
            with self.assertRaises(TerminalLaunchError) as caught:
                launcher.launch(executable)
            self.assertEqual(caught.exception.key, "mt5.launch.ambiguous_instances")

    def test_launch_rejects_missing_or_wrong_executable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            launcher = TerminalLauncher(Path(directory) / "locks")
            with self.assertRaises(TerminalLaunchError):
                launcher.launch(Path(directory) / "not-mt5.exe")

    def test_launch_rejects_process_that_exits_before_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            process = _FakeProcess()
            process.poll = lambda: 1
            launcher = TerminalLauncher(
                Path(directory) / "locks",
                process_lister=lambda: {},
                process_starter=lambda *args, **kwargs: process,
                monotonic=lambda: 1.0,
            )
            with self.assertRaises(TerminalLaunchError) as caught:
                launcher.launch(executable)
            self.assertEqual(caught.exception.key, "mt5.launch.process_exited_early")

    def test_launch_does_not_expose_caller_supplied_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            launcher = TerminalLauncher(Path(directory) / "locks")
            with self.assertRaises(TypeError):
                launcher.launch(executable, arguments=("/login:123456",))

    def test_launch_lock_releases_and_can_be_reacquired(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock = LaunchLock(Path(directory) / "mt5.lock")
            lock.acquire()
            lock.release()
            lock.release()
            with LaunchLock(Path(directory) / "mt5.lock"):
                pass

    def test_launch_lock_serializes_processes_and_releases_after_owner_termination(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mt5.lock"
            ready = Path(directory) / "ready"
            release = Path(directory) / "release"
            code = """
import sys
import time
from pathlib import Path
from mt5_platform.terminal.single_instance import LaunchLock

with LaunchLock(Path(sys.argv[1])):
    Path(sys.argv[2]).write_text("ready", encoding="utf-8")
    while not Path(sys.argv[3]).exists():
        time.sleep(0.01)
"""
            worker = subprocess.Popen(
                [sys.executable, "-c", code, str(path), str(ready), str(release)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                deadline = time.monotonic() + 10
                while not ready.exists() and worker.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(ready.exists(), "lock owner subprocess did not acquire the lock")
                with self.assertRaises(LaunchLockError):
                    with LaunchLock(path, timeout=0.1):
                        self.fail("a second process acquired an owned launch lock")
                worker.terminate()
                worker.wait(timeout=5)
                with LaunchLock(path):
                    pass
            finally:
                release.touch()
                if worker.poll() is None:
                    worker.terminate()
                    worker.wait(timeout=5)

    def test_recovery_rejects_invalid_numeric_limits(self) -> None:
        invalid = (
            {"max_attempts": True},
            {"max_attempts": 1.5},
            {"max_attempts": 0},
            {"base_delay_seconds": True},
            {"base_delay_seconds": float("nan")},
            {"base_delay_seconds": float("inf")},
            {"base_delay_seconds": -0.1},
            {"max_delay_seconds": float("inf")},
            {"base_delay_seconds": 2.0, "max_delay_seconds": 1.0},
        )
        for options in invalid:
            with self.subTest(options=options), self.assertRaises(ValueError):
                ConnectionRecovery(**options)

    def test_monitor_rejects_invalid_interval_and_stop_timeout(self) -> None:
        for value in (True, 0, -1, float("nan"), float("inf"), "2"):
            with self.subTest(interval=value), self.assertRaises(ValueError):
                ConnectionMonitor(Mock(), interval_seconds=value)
        monitor = ConnectionMonitor(Mock())
        for value in (True, 0, -1, float("nan"), float("inf"), "2"):
            with self.subTest(timeout=value), self.assertRaises(ValueError):
                monitor.stop(timeout_seconds=value)

    def test_connection_state_machine_rejects_blank_transition_reasons(self) -> None:
        machine = ConnectionStateMachine()
        with self.assertRaises(ValueError):
            machine.mark_disconnected(" ")

    def test_connection_snapshot_contains_authoritative_account_and_version(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = _FakeMT5()
            adapter = OfficialMetaTrader5Adapter(api)
            snapshot = adapter.connect(
                executable,
                expected_login=123456,
                expected_server="broker-demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            self.assertTrue(snapshot.broker_connected)
            self.assertTrue(snapshot.account_verified)
            self.assertEqual(snapshot.account.login, 123456)
            self.assertEqual(snapshot.account.server, "Broker-Demo")
            self.assertEqual(snapshot.account.balance, 10000.0)
            self.assertEqual(snapshot.account.equity, 10012.5)
            self.assertEqual(snapshot.account.leverage, 100)
            self.assertTrue(snapshot.account.trade_allowed)
            self.assertFalse(snapshot.account.trade_expert)
            self.assertEqual(snapshot.terminal_version.build, 4600)
            self.assertEqual(snapshot.data_freshness, DataFreshness.FRESH)
            self.assertEqual(
                Path(api.initialize_calls[0][1]["path"]).resolve(),
                executable.resolve(),
            )
            adapter.shutdown()
            self.assertEqual(api.shutdown_calls, 1)

    def test_account_identity_rejects_invalid_login_server_and_non_finite_amounts(self) -> None:
        with self.assertRaises(ValueError):
            AccountIdentity(0, "Broker-Demo")
        with self.assertRaises(ValueError):
            AccountIdentity(123, " ")
        with self.assertRaises(ValueError):
            AccountIdentity(123, "Broker-Demo", balance=float("inf"))

    def test_connection_snapshot_enforces_utc_and_identity_invariants(self) -> None:
        valid = dict(
            observed_at=datetime.now(UTC),
            terminal_path=Path.cwd() / "MT5" / "terminal64.exe",
            terminal_version=TerminalVersion(500, 0, 4600),
            terminal_connected=True,
            account=AccountIdentity(123, "Broker-Demo", company="Broker Ltd"),
            expected_login=123,
            expected_server="Broker-Demo",
            expected_broker="Broker Ltd",
            account_matches=True,
            data_freshness=DataFreshness.FRESH,
            tick_time_utc=datetime.now(UTC),
            last_error=None,
            observed_terminal_path=Path.cwd() / "MT5",
            terminal_path_matches=True,
            terminal_build_matches=True,
            terminal_broker_matches=True,
            terminal_responsive=True,
        )
        ConnectionSnapshot(**valid)
        invalid_cases = (
            {"observed_at": datetime.now()},
            {"tick_time_utc": datetime.now()},
            {"expected_broker": None},
            {"observed_terminal_path": None},
            {"terminal_version": None},
            {"tick_time_utc": None},
        )
        for changes in invalid_cases:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                ConnectionSnapshot(**(valid | changes))

    def test_connection_marks_account_mismatch_without_claiming_verification(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            adapter = OfficialMetaTrader5Adapter(_FakeMT5())
            snapshot = adapter.connect(
                executable,
                expected_login=999,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
            )
            self.assertTrue(snapshot.broker_connected)
            self.assertFalse(snapshot.account_verified)
            adapter.shutdown()

    def test_connection_keeps_data_freshness_separate_from_broker_connection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            adapter = OfficialMetaTrader5Adapter(_FakeMT5(tick_age=900))
            snapshot = adapter.connect(
                executable, freshness_symbol="EURUSD", max_tick_age_seconds=60
            )
            self.assertTrue(snapshot.broker_connected)
            self.assertEqual(snapshot.data_freshness, DataFreshness.STALE)
            adapter.shutdown()

    def test_connection_rejects_market_tick_far_in_the_future(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            adapter = OfficialMetaTrader5Adapter(_FakeMT5(tick_age=-30))
            snapshot = adapter.connect(
                executable,
                freshness_symbol="EURUSD",
                max_tick_age_seconds=60,
            )
            self.assertEqual(snapshot.data_freshness, DataFreshness.INVALID)
            self.assertIsNotNone(snapshot.tick_time_utc)
            self.assertFalse(snapshot.connection_ready)
            adapter.shutdown()

    def test_connection_does_not_claim_connected_when_terminal_is_disconnected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            adapter = OfficialMetaTrader5Adapter(_FakeMT5(connected=False))
            snapshot = adapter.connect(executable)
            self.assertFalse(snapshot.broker_connected)
            self.assertFalse(snapshot.account_verified)
            adapter.shutdown()

    def test_connection_failure_reports_official_api_error(self) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            self.assertRaises(MT5ConnectionError) as caught,
        ):
            executable = self._executable(directory)
            api = _FakeMT5(initialize=False)
            OfficialMetaTrader5Adapter(api).connect(executable)
        self.assertEqual(caught.exception.key, "mt5.api.initialize_failed")

    def test_connection_rejects_invalid_executable_path(self) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            self.assertRaises(MT5ConnectionError),
        ):
            OfficialMetaTrader5Adapter(_FakeMT5()).connect(Path(directory) / "wrong.exe")

    def test_connection_rejects_invalid_adapter_parameters_before_initializing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            invalid = (
                {"timeout_ms": True},
                {"timeout_ms": 0},
                {"timeout_ms": 1.5},
                {"portable": 1},
                {"expected_login": True},
                {"expected_login": 0},
                {"expected_server": ""},
                {"expected_broker": 1},
                {"freshness_symbol": ""},
                {"max_tick_age_seconds": True},
                {"max_tick_age_seconds": float("nan")},
                {"max_tick_age_seconds": float("inf")},
                {"max_tick_age_seconds": -1},
            )
            for options in invalid:
                api = _FakeMT5()
                with self.subTest(options=options), self.assertRaises(ValueError):
                    OfficialMetaTrader5Adapter(api).connect(executable, **options)
                self.assertEqual(api.initialize_calls, [])

    def test_connection_observe_rejects_invalid_identity_and_freshness_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = _FakeMT5()
            adapter = OfficialMetaTrader5Adapter(api)
            adapter.connect(
                executable,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            base = {
                "expected_login": 123456,
                "expected_server": "Broker-Demo",
                "expected_broker": "Broker Ltd",
                "freshness_symbol": "EURUSD",
            }
            invalid = (
                {"expected_login": True},
                {"expected_server": ""},
                {"expected_broker": ""},
                {"freshness_symbol": ""},
                {"max_tick_age_seconds": float("nan")},
                {"max_tick_age_seconds": float("inf")},
            )
            for options in invalid:
                with self.subTest(options=options), self.assertRaises(ValueError):
                    adapter.observe(executable, **(base | options))
            adapter.shutdown()

    def test_connection_rejects_second_initialize_until_shutdown(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            adapter = OfficialMetaTrader5Adapter(_FakeMT5())
            adapter.connect(executable)
            with self.assertRaises(MT5ConnectionError) as caught:
                adapter.connect(executable)
            self.assertEqual(caught.exception.key, "mt5.api.already_initialized")
            adapter.shutdown()

    def test_connection_handles_missing_account_as_terminal_ready(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            adapter = OfficialMetaTrader5Adapter(_FakeMT5(account=False))
            snapshot = adapter.connect(executable)
            self.assertIsNone(snapshot.account)
            self.assertTrue(snapshot.broker_connected)
            self.assertFalse(snapshot.account_verified)
            adapter.shutdown()

    def test_state_machine_tracks_disconnected_terminal_and_verified_account(self) -> None:
        machine = ConnectionStateMachine()
        now = datetime.now(UTC)
        base = dict(
            observed_at=now,
            terminal_path=Path.cwd() / "MT5" / "terminal64.exe",
            terminal_version=TerminalVersion(500, 0, 4600),
            observed_terminal_path=Path.cwd() / "MT5",
            expected_login=123,
            expected_server="Demo",
            expected_broker="Broker Ltd",
            tick_time_utc=datetime.now(UTC),
            last_error=None,
            data_freshness=DataFreshness.FRESH,
            terminal_path_matches=True,
            terminal_build_matches=True,
            terminal_broker_matches=True,
            terminal_responsive=True,
        )
        disconnected = ConnectionSnapshot(
            **(base | {"terminal_responsive": False}),
            terminal_connected=False,
            account=None,
            account_matches=False,
        )
        self.assertEqual(machine.observe(disconnected), ConnectionState.DISCONNECTED)
        verified = ConnectionSnapshot(
            **base,
            terminal_connected=True,
            account=AccountIdentity(123, "Demo", company="Broker Ltd"),
            account_matches=True,
        )
        self.assertEqual(machine.observe(verified), ConnectionState.CONNECTED)
        self.assertEqual(len(machine.history), 3)

    def test_state_machine_distinguishes_ready_and_identity_mismatch(self) -> None:
        machine = ConnectionStateMachine()
        now = datetime.now(UTC)
        common = dict(
            observed_at=now,
            terminal_path=Path.cwd() / "MT5" / "terminal64.exe",
            terminal_version=TerminalVersion(500, 0, 4600),
            observed_terminal_path=Path.cwd() / "MT5",
            expected_login=123,
            expected_server="Demo",
            expected_broker="Broker Ltd",
            data_freshness=DataFreshness.FRESH,
            tick_time_utc=datetime.now(UTC),
            last_error=None,
            terminal_connected=True,
            terminal_path_matches=True,
            terminal_build_matches=True,
            terminal_broker_matches=True,
            terminal_responsive=True,
        )
        no_account = ConnectionSnapshot(**common, account=None, account_matches=False)
        self.assertEqual(machine.observe(no_account), ConnectionState.DEGRADED)
        mismatch = ConnectionSnapshot(
            **common, account=AccountIdentity(456, "Other"), account_matches=False
        )
        self.assertEqual(machine.observe(mismatch), ConnectionState.DEGRADED)

    def test_recovery_retries_only_when_policy_marks_error_retryable(self) -> None:
        calls = []
        delays = []
        recovery = ConnectionRecovery(
            max_attempts=3,
            base_delay_seconds=1,
            max_delay_seconds=2,
            sleep=delays.append,
            jitter=lambda: 1.0,
        )

        def reconnect() -> str:
            calls.append(len(calls))
            if len(calls) < 3:
                raise OSError("temporary")
            return "connected"

        result = recovery.run(
            reconnect,
            is_retryable=lambda error: isinstance(error, OSError),
        )
        self.assertEqual(result, "connected")
        self.assertEqual(len(calls), 3)
        self.assertEqual(delays, [1.0, 2.0])

    def test_recovery_stops_immediately_for_non_retryable_error(self) -> None:
        calls = []
        recovery = ConnectionRecovery(sleep=lambda _delay: self.fail("must not sleep"))

        def reconnect() -> NoReturn:
            calls.append(1)
            raise ValueError("permanent")

        with self.assertRaises(RecoveryFailed):
            recovery.run(reconnect, is_retryable=lambda _error: False)
        self.assertEqual(len(calls), 1)

    def test_activation_maximizes_and_verifies_the_main_window(self) -> None:
        api = Mock()
        # ShowWindowAsync returns prior visibility, not operation success.
        api.ShowWindowAsync.return_value = False
        api.SetForegroundWindow.return_value = True
        before = WindowObservation(10, 20, WindowState.MINIMIZED, False)
        after = WindowObservation(10, 20, WindowState.VISIBLE, True, True)
        with (
            patch("mt5_platform.terminal.window_state._user32", return_value=api),
            patch(
                "mt5_platform.terminal.window_state._main_windows",
                return_value=[(10, 20)],
            ),
            patch(
                "mt5_platform.terminal.window_state.inspect_window",
                side_effect=[before, after],
            ),
        ):
            observed = activate_and_maximize(
                Path.cwd() / "MT5" / "terminal64.exe",
                monotonic=iter((0.0, 0.1)).__next__,
                sleep=lambda _delay: None,
            )
        self.assertTrue(observed.maximized)
        self.assertEqual(api.ShowWindowAsync.call_args_list[0].args, (10, 9))
        self.assertEqual(api.ShowWindowAsync.call_args_list[1].args, (10, 3))

    def test_activation_refuses_not_responding_window(self) -> None:
        with (
            patch("mt5_platform.terminal.window_state._user32", return_value=Mock()),
            patch(
                "mt5_platform.terminal.window_state._main_windows",
                return_value=[(10, 20)],
            ),
            patch(
                "mt5_platform.terminal.window_state.inspect_window",
                return_value=WindowObservation(10, 20, WindowState.NOT_RESPONDING, False),
            ),
            self.assertRaises(WindowControlError) as caught,
        ):
            activate_and_maximize(Path.cwd() / "MT5" / "terminal64.exe")
        self.assertEqual(caught.exception.key, "mt5.window.not_responding")

    def test_connection_supervisor_requires_exact_expected_account_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = _FakeMT5()
            adapter = OfficialMetaTrader5Adapter(api)
            machine = ConnectionStateMachine()
            supervisor = ConnectionSupervisor(
                adapter,
                machine,
                ConnectionRecovery(sleep=lambda _delay: None),
                executable,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            snapshot = supervisor.connect()
            self.assertTrue(snapshot.account_verified)
            self.assertEqual(machine.state, ConnectionState.CONNECTED)
            supervisor.close()

    def test_connection_supervisor_fails_closed_on_account_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            adapter = OfficialMetaTrader5Adapter(_FakeMT5())
            machine = ConnectionStateMachine()
            supervisor = ConnectionSupervisor(
                adapter,
                machine,
                ConnectionRecovery(sleep=lambda _delay: None),
                executable,
                expected_login=999,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            with self.assertRaises(RecoveryFailed):
                supervisor.connect()
            self.assertEqual(machine.state, ConnectionState.FAILED)

    def test_connection_supervisor_retries_only_explicit_transient_disconnects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)

            class RecoversAfterOneAttempt(_FakeMT5):
                def __init__(self) -> None:
                    super().__init__(connected=False)
                    self.reads = 0

                def terminal_info(self) -> SimpleNamespace:
                    self.reads += 1
                    return SimpleNamespace(
                        connected=self.reads > 1,
                        path=str(Path(self.terminal_path).parent),
                        build=4600,
                        company="Broker Ltd",
                    )

            api = RecoversAfterOneAttempt()
            machine = ConnectionStateMachine()
            supervisor = ConnectionSupervisor(
                OfficialMetaTrader5Adapter(api),
                machine,
                ConnectionRecovery(
                    max_attempts=2,
                    base_delay_seconds=0,
                    max_delay_seconds=0,
                    sleep=lambda _delay: None,
                ),
                executable,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            snapshot = supervisor.connect()
            self.assertTrue(snapshot.account_verified)
            self.assertEqual(api.reads, 2)
            self.assertEqual(machine.state, ConnectionState.CONNECTED)
            supervisor.close()

    def test_account_is_not_verified_without_both_expected_identity_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            adapter = OfficialMetaTrader5Adapter(_FakeMT5())
            snapshot = adapter.connect(executable)
            self.assertTrue(snapshot.broker_connected)
            self.assertFalse(snapshot.account_verified)
            adapter.shutdown()

    def test_runtime_runs_launch_verify_and_window_activation_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            account = AccountIdentity(123456, "Broker-Demo", company="Broker Ltd")
            snapshot = ConnectionSnapshot(
                observed_at=datetime.now(UTC),
                terminal_path=executable,
                terminal_version=TerminalVersion(500, 0, 4600),
                terminal_connected=True,
                account=account,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                account_matches=True,
                data_freshness=DataFreshness.FRESH,
                tick_time_utc=datetime.now(UTC),
                last_error=None,
                observed_terminal_path=executable.parent,
                terminal_path_matches=True,
                terminal_build_matches=True,
                terminal_broker_matches=True,
                terminal_responsive=True,
            )
            launch = SimpleNamespace(
                executable=executable, pid=456, reused_existing=False, process_stamp=123
            )
            launcher = Mock()
            launcher.launch.return_value = launch
            supervisor = Mock()
            supervisor.connect.return_value = snapshot
            window = WindowObservation(10, 456, WindowState.VISIBLE, True, True)
            controller = Mock()
            controller.activate_and_maximize.return_value = window
            runtime = TerminalRuntime(
                executable,
                launcher,
                supervisor,
                window_factory=lambda _path: controller,
                process_stamper=lambda _pid: 123,
                monitor_enabled=False,
            )
            result = runtime.start()
            self.assertEqual(result.launch, launch)
            self.assertEqual(result.connection, snapshot)
            self.assertEqual(result.window, window)
            self.assertTrue(result.connected)
            controller.identify.assert_called_once_with(123456, "Broker-Demo")
            controller.attach.assert_called_once()
            runtime.close()
            controller.stop.assert_called_once()
            supervisor.close.assert_called_once()

    def test_runtime_cleans_up_connection_when_window_activation_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            snapshot = ConnectionSnapshot(
                observed_at=datetime.now(UTC),
                terminal_path=executable,
                terminal_version=TerminalVersion(500, 0, 4600),
                terminal_connected=True,
                account=AccountIdentity(123456, "Broker-Demo", company="Broker Ltd"),
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                account_matches=True,
                data_freshness=DataFreshness.FRESH,
                tick_time_utc=datetime.now(UTC),
                last_error=None,
                observed_terminal_path=executable.parent,
                terminal_path_matches=True,
                terminal_build_matches=True,
                terminal_broker_matches=True,
                terminal_responsive=True,
            )
            launcher = Mock()
            launcher.launch.return_value = SimpleNamespace(
                executable=executable, pid=456, reused_existing=False, process_stamp=123
            )
            supervisor = Mock()
            supervisor.connect.return_value = snapshot
            controller = Mock()
            controller.activate_and_maximize.side_effect = RuntimeError("window failed")
            runtime = TerminalRuntime(
                executable,
                launcher,
                supervisor,
                window_factory=lambda _path: controller,
                process_stamper=lambda _pid: 123,
                monitor_enabled=False,
            )
            with self.assertRaises(RuntimeError):
                runtime.start()
            controller.stop.assert_called_once()
            supervisor.close.assert_called_once()

    def test_monitor_detects_account_identity_change_without_reinitializing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = _FakeMT5()
            adapter = OfficialMetaTrader5Adapter(api)
            machine = ConnectionStateMachine()
            supervisor = ConnectionSupervisor(
                adapter,
                machine,
                ConnectionRecovery(sleep=lambda _delay: None),
                executable,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            supervisor.connect()
            api.login = 999999
            changes = []
            monitor = ConnectionMonitor(
                supervisor,
                auto_recover=False,
                on_identity_change=changes.append,
            )
            snapshot = monitor.poll_once()
            self.assertEqual(snapshot.account.login, 999999)
            self.assertEqual(machine.state, ConnectionState.DEGRADED)
            self.assertEqual(len(changes), 1)
            self.assertEqual(changes[0].previous_login, 123456)
            self.assertEqual(changes[0].current_login, 999999)
            self.assertEqual(changes[0].observed_at, snapshot.observed_at)
            self.assertEqual(len(api.initialize_calls), 1)
            api.login = 888888
            monitor_without_callback = ConnectionMonitor(supervisor, auto_recover=False)
            with self.assertLogs("mt5_platform.terminal.monitor", level="WARNING") as captured:
                monitor_without_callback.poll_once()
            log_text = "\\n".join(captured.output)
            self.assertNotIn("888888", log_text)
            self.assertNotIn("999999", log_text)
            self.assertNotIn("Broker-Demo", log_text)
            supervisor.close()

    def test_monitor_preflight_recovers_exited_process_before_api_poll(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = _FakeMT5()
            machine = ConnectionStateMachine()
            supervisor = ConnectionSupervisor(
                OfficialMetaTrader5Adapter(api),
                machine,
                ConnectionRecovery(sleep=lambda _delay: None),
                executable,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            initial = supervisor.connect()
            preflight = Mock(return_value=TerminalObservation(executable, (), (), False, False))
            with patch.object(
                supervisor,
                "refresh",
                side_effect=AssertionError("API polling must not precede crash recovery"),
            ):
                monitor = ConnectionMonitor(
                    supervisor,
                    preflight=preflight,
                    recovery_callback=supervisor.recover,
                )
                recovered = monitor.poll_once()
            self.assertTrue(recovered.connection_ready)
            self.assertEqual(machine.state, ConnectionState.CONNECTED)
            self.assertEqual(len(api.initialize_calls), 2)
            self.assertIsNotNone(initial)

    def test_monitor_preflight_marks_unresponsive_window_degraded_without_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = _FakeMT5()
            machine = ConnectionStateMachine()
            supervisor = ConnectionSupervisor(
                OfficialMetaTrader5Adapter(api),
                machine,
                ConnectionRecovery(sleep=lambda _delay: None),
                executable,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            supervisor.connect()
            preflight = Mock(
                return_value=TerminalObservation(
                    executable,
                    (456,),
                    (WindowObservation(10, 456, WindowState.NOT_RESPONDING, False),),
                    True,
                    True,
                )
            )
            with patch.object(
                supervisor,
                "refresh",
                side_effect=AssertionError("unresponsive terminal must not be polled"),
            ):
                monitor = ConnectionMonitor(supervisor, preflight=preflight)
                with self.assertRaises(TerminalWindowUnresponsiveError):
                    monitor.poll_once()
            self.assertEqual(machine.state, ConnectionState.DEGRADED)
            self.assertEqual(len(api.initialize_calls), 1)
            supervisor.close()

    def test_monitor_does_not_infer_crash_but_fails_closed_on_unknown_process_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = _FakeMT5()
            machine = ConnectionStateMachine()
            supervisor = ConnectionSupervisor(
                OfficialMetaTrader5Adapter(api),
                machine,
                ConnectionRecovery(sleep=lambda _delay: None),
                executable,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            supervisor.connect()
            recovery = Mock()
            monitor = ConnectionMonitor(
                supervisor,
                preflight=lambda: TerminalObservation(executable, (), (), None, None),
                recovery_callback=recovery,
            )
            with patch.object(
                supervisor,
                "refresh",
                side_effect=AssertionError("unknown process identity must not be polled"),
            ):
                with self.assertRaises(TerminalProcessIdentityUnverifiedError):
                    monitor.poll_once()
            self.assertEqual(machine.state, ConnectionState.DEGRADED)
            self.assertEqual(len(api.initialize_calls), 1)
            recovery.assert_not_called()
            supervisor.close()

    def test_monitor_fails_closed_when_live_process_identity_is_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = _FakeMT5()
            machine = ConnectionStateMachine()
            supervisor = ConnectionSupervisor(
                OfficialMetaTrader5Adapter(api),
                machine,
                ConnectionRecovery(sleep=lambda _delay: None),
                executable,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            supervisor.connect()
            monitor = ConnectionMonitor(
                supervisor,
                preflight=lambda: TerminalObservation(executable, (456,), (), True, None),
            )
            with patch.object(
                supervisor,
                "refresh",
                side_effect=AssertionError("unverified process identity must not be polled"),
            ):
                with self.assertRaises(TerminalProcessIdentityUnverifiedError):
                    monitor.poll_once()
            self.assertEqual(machine.state, ConnectionState.DEGRADED)
            self.assertEqual(len(api.initialize_calls), 1)
            supervisor.close()

    def test_monitor_fails_closed_when_process_has_no_main_window_or_unknown_window_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            cases = (
                ((), TerminalWindowMissingError),
                (
                    (WindowObservation(10, 456, WindowState.UNKNOWN, False),),
                    TerminalWindowStateUnknownError,
                ),
            )
            for windows, error_type in cases:
                api = _FakeMT5()
                machine = ConnectionStateMachine()
                supervisor = ConnectionSupervisor(
                    OfficialMetaTrader5Adapter(api),
                    machine,
                    ConnectionRecovery(sleep=lambda _delay: None),
                    executable,
                    expected_login=123456,
                    expected_server="Broker-Demo",
                    expected_broker="Broker Ltd",
                    freshness_symbol="EURUSD",
                )
                supervisor.connect()
                monitor = ConnectionMonitor(
                    supervisor,
                    preflight=lambda windows=windows: TerminalObservation(
                        executable, (456,), windows, True, True
                    ),
                )
                with patch.object(
                    supervisor,
                    "refresh",
                    side_effect=AssertionError("unverified window state must not be polled"),
                ):
                    with self.assertRaises(error_type):
                        monitor.poll_once()
                self.assertEqual(machine.state, ConnectionState.DEGRADED)
                self.assertEqual(len(api.initialize_calls), 1)
                supervisor.close()

    def test_monitor_start_stop_runs_periodic_observations(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = _FakeMT5()
            adapter = OfficialMetaTrader5Adapter(api)
            machine = ConnectionStateMachine()
            supervisor = ConnectionSupervisor(
                adapter,
                machine,
                ConnectionRecovery(sleep=lambda _delay: None),
                executable,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            supervisor.connect()
            observed = threading.Event()
            monitor = ConnectionMonitor(
                supervisor,
                interval_seconds=0.01,
                on_snapshot=lambda _snapshot: observed.set(),
            )
            monitor.start()
            self.assertTrue(observed.wait(1.0))
            monitor.stop()
            self.assertFalse(monitor._thread)
            supervisor.close()

    def test_monitor_rejects_duplicate_start(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            adapter = OfficialMetaTrader5Adapter(_FakeMT5())
            supervisor = ConnectionSupervisor(
                adapter,
                ConnectionStateMachine(),
                ConnectionRecovery(sleep=lambda _delay: None),
                executable,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            supervisor.connect()
            monitor = ConnectionMonitor(supervisor, interval_seconds=0.1)
            monitor.start()
            with self.assertRaises(RuntimeError):
                monitor.start()
            monitor.stop()
            supervisor.close()

    def test_monitor_recovers_broker_disconnect_with_bounded_supervisor_policy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)

            class DisconnectsForOneObservation(_FakeMT5):
                def __init__(self) -> None:
                    super().__init__()
                    self.reads = 0

                def terminal_info(self) -> SimpleNamespace:
                    self.reads += 1
                    return SimpleNamespace(
                        connected=self.reads != 2,
                        path=str(Path(self.terminal_path).parent),
                        build=4600,
                        company="Broker Ltd",
                    )

            api = DisconnectsForOneObservation()
            machine = ConnectionStateMachine()
            supervisor = ConnectionSupervisor(
                OfficialMetaTrader5Adapter(api),
                machine,
                ConnectionRecovery(
                    max_attempts=2,
                    base_delay_seconds=0,
                    max_delay_seconds=0,
                    sleep=lambda _delay: None,
                ),
                executable,
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                freshness_symbol="EURUSD",
            )
            supervisor.connect()
            monitor = ConnectionMonitor(supervisor, auto_recover=True)
            recovered = monitor.poll_once()
            self.assertTrue(recovered.account_verified)
            self.assertEqual(api.reads, 3)
            self.assertEqual(machine.state, ConnectionState.CONNECTED)
            supervisor.close()

    def test_runtime_recovery_reuses_launcher_and_reactivates_verified_window(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            snapshot = ConnectionSnapshot(
                observed_at=datetime.now(UTC),
                terminal_path=executable,
                terminal_version=TerminalVersion(500, 0, 4600),
                terminal_connected=True,
                account=AccountIdentity(123456, "Broker-Demo", company="Broker Ltd"),
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                account_matches=True,
                data_freshness=DataFreshness.FRESH,
                tick_time_utc=datetime.now(UTC),
                last_error=None,
                observed_terminal_path=executable.parent,
                terminal_path_matches=True,
                terminal_build_matches=True,
                terminal_broker_matches=True,
                terminal_responsive=True,
            )
            first_launch = SimpleNamespace(
                executable=executable, pid=456, reused_existing=False, process_stamp=123
            )
            second_launch = SimpleNamespace(
                executable=executable, pid=789, reused_existing=False, process_stamp=123
            )
            launcher = Mock()
            launcher.launch.side_effect = [first_launch, second_launch]
            supervisor = Mock()
            supervisor.connect.return_value = snapshot
            supervisor.recover.return_value = snapshot
            first_controller = Mock()
            second_controller = Mock()
            first_controller.activate_and_maximize.return_value = WindowObservation(
                10, 456, WindowState.VISIBLE, True, True
            )
            second_controller.activate_and_maximize.return_value = WindowObservation(
                11, 789, WindowState.VISIBLE, True, True
            )
            controllers = iter((first_controller, second_controller))
            runtime = TerminalRuntime(
                executable,
                launcher,
                supervisor,
                window_factory=lambda _path: next(controllers),
                process_stamper=lambda _pid: 123,
                monitor_enabled=False,
            )
            runtime.start()
            recovered = runtime.recover()
            self.assertEqual(recovered.launch, second_launch)
            supervisor.recover.assert_called_once()
            first_controller.stop.assert_called_once()
            with patch(
                "mt5_platform.terminal.runtime.inspect_terminal_status",
                return_value=TerminalObservation(executable, (789,), (), True),
            ) as inspect:
                status = runtime.inspect_status()
            self.assertTrue(status.process_running)
            inspect.assert_called_once()
            self.assertEqual(Path(inspect.call_args.args[0]).resolve(), executable.resolve())
            self.assertEqual(
                inspect.call_args.kwargs,
                {"known_pids": (789,), "known_process_stamps": ((789, 123),)},
            )
            runtime.close()
            second_controller.stop.assert_called_once()

    def test_runtime_wires_monitor_recovery_to_full_runtime_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            snapshot = ConnectionSnapshot(
                observed_at=datetime.now(UTC),
                terminal_path=executable,
                terminal_version=TerminalVersion(500, 0, 4600),
                terminal_connected=True,
                account=AccountIdentity(123456, "Broker-Demo", company="Broker Ltd"),
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                account_matches=True,
                data_freshness=DataFreshness.FRESH,
                tick_time_utc=datetime.now(UTC),
                last_error=None,
                observed_terminal_path=executable.parent,
                terminal_path_matches=True,
                terminal_build_matches=True,
                terminal_broker_matches=True,
                terminal_responsive=True,
            )
            launcher = Mock()
            launcher.launch.return_value = SimpleNamespace(
                executable=executable, pid=456, reused_existing=False, process_stamp=123
            )
            supervisor = Mock()
            supervisor.connect.return_value = snapshot
            controller = Mock()
            controller.activate_and_maximize.return_value = WindowObservation(
                10, 456, WindowState.VISIBLE, True, True
            )
            with patch("mt5_platform.terminal.runtime.ConnectionMonitor") as monitor_factory:
                monitor = monitor_factory.return_value
                runtime = TerminalRuntime(
                    executable,
                    launcher,
                    supervisor,
                    window_factory=lambda _path: controller,
                    process_stamper=lambda _pid: 123,
                    monitor_enabled=True,
                )
                result = runtime.start()
                self.assertTrue(result.connected)
                monitor_factory.assert_called_once()
                self.assertEqual(
                    monitor_factory.call_args.kwargs["recovery_callback"],
                    runtime.recover_connection,
                )
                self.assertEqual(
                    monitor_factory.call_args.kwargs["preflight"],
                    runtime.inspect_status,
                )
                monitor.start.assert_called_once()
                runtime.close()
                monitor.stop.assert_called_once()

    def test_runtime_closes_all_resources_when_monitor_stop_times_out(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            snapshot = ConnectionSnapshot(
                observed_at=datetime.now(UTC),
                terminal_path=executable,
                terminal_version=TerminalVersion(500, 0, 4600),
                terminal_connected=True,
                account=AccountIdentity(123456, "Broker-Demo", company="Broker Ltd"),
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                account_matches=True,
                data_freshness=DataFreshness.FRESH,
                tick_time_utc=datetime.now(UTC),
                last_error=None,
                observed_terminal_path=executable.parent,
                terminal_path_matches=True,
                terminal_build_matches=True,
                terminal_broker_matches=True,
                terminal_responsive=True,
            )
            launcher = Mock()
            launcher.launch.return_value = SimpleNamespace(
                executable=executable, pid=456, reused_existing=False, process_stamp=123
            )
            supervisor = Mock()
            supervisor.connect.return_value = snapshot
            controller = Mock()
            controller.activate_and_maximize.return_value = WindowObservation(
                10, 456, WindowState.VISIBLE, True, True
            )
            with patch("mt5_platform.terminal.runtime.ConnectionMonitor") as monitor_factory:
                monitor = monitor_factory.return_value
                monitor.stop.side_effect = TimeoutError("mt5.monitor.stop_timeout")
                runtime = TerminalRuntime(
                    executable,
                    launcher,
                    supervisor,
                    window_factory=lambda _path: controller,
                    process_stamper=lambda _pid: 123,
                    monitor_enabled=True,
                )
                runtime.start()
                with self.assertRaises(TimeoutError):
                    runtime.close()
            controller.stop.assert_called_once()
            supervisor.close.assert_called_once()
            self.assertEqual(runtime.lifecycle.state.value, "stopped")
            self.assertIsNone(runtime._monitor)

    def test_runtime_rejects_executable_build_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            snapshot = ConnectionSnapshot(
                observed_at=datetime.now(UTC),
                terminal_path=executable,
                terminal_version=TerminalVersion(500, 0, 4600),
                terminal_connected=True,
                account=AccountIdentity(123456, "Broker-Demo", company="Broker Ltd"),
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                account_matches=True,
                data_freshness=DataFreshness.FRESH,
                tick_time_utc=datetime.now(UTC),
                last_error=None,
                observed_terminal_path=executable.parent,
                terminal_path_matches=True,
                terminal_build_matches=True,
                terminal_broker_matches=True,
                terminal_responsive=True,
            )
            launcher = Mock()
            launcher.launch.return_value = SimpleNamespace(
                executable=executable, pid=456, reused_existing=False, process_stamp=123
            )
            supervisor = Mock()
            supervisor.connect.return_value = snapshot
            runtime = TerminalRuntime(
                executable,
                launcher,
                supervisor,
                expected_build=4601,
                process_stamper=lambda _pid: 123,
                monitor_enabled=False,
            )
            with self.assertRaisesRegex(RuntimeError, "executable_build_mismatch"):
                runtime.start()
            supervisor.close.assert_called_once()

    def test_runtime_rejects_invalid_expected_build(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            for expected_build in (True, 0, 1.5):
                with self.subTest(expected_build=expected_build), self.assertRaises(ValueError):
                    TerminalRuntime(
                        executable,
                        Mock(),
                        Mock(),
                        expected_build=expected_build,
                        monitor_enabled=False,
                    )

    def test_runtime_rejects_connection_snapshot_from_another_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._executable(directory)
            other = root / "Other"
            other.mkdir()
            other_executable = self._executable(str(other))
            snapshot = ConnectionSnapshot(
                observed_at=datetime.now(UTC),
                terminal_path=other_executable,
                terminal_version=TerminalVersion(500, 0, 4600),
                terminal_connected=True,
                account=AccountIdentity(123456, "Broker-Demo", company="Broker Ltd"),
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                account_matches=True,
                data_freshness=DataFreshness.FRESH,
                tick_time_utc=datetime.now(UTC),
                last_error=None,
                observed_terminal_path=other_executable.parent,
                terminal_path_matches=True,
                terminal_build_matches=True,
                terminal_broker_matches=True,
                terminal_responsive=True,
            )
            launcher = Mock()
            launcher.launch.return_value = SimpleNamespace(
                executable=executable, pid=456, reused_existing=False, process_stamp=123
            )
            supervisor = Mock()
            supervisor.connect.return_value = snapshot
            window_factory = Mock()
            runtime = TerminalRuntime(
                executable,
                launcher,
                supervisor,
                window_factory=window_factory,
                process_stamper=lambda _pid: 123,
                monitor_enabled=False,
            )
            with self.assertRaisesRegex(RuntimeError, "connection_terminal_mismatch"):
                runtime.start()
            window_factory.assert_not_called()
            supervisor.close.assert_called_once()

    def test_runtime_revalidates_process_creation_stamp_after_window_activation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            snapshot = ConnectionSnapshot(
                observed_at=datetime.now(UTC),
                terminal_path=executable,
                terminal_version=TerminalVersion(500, 0, 4600),
                terminal_connected=True,
                account=AccountIdentity(123456, "Broker-Demo", company="Broker Ltd"),
                expected_login=123456,
                expected_server="Broker-Demo",
                expected_broker="Broker Ltd",
                account_matches=True,
                data_freshness=DataFreshness.FRESH,
                tick_time_utc=datetime.now(UTC),
                last_error=None,
                observed_terminal_path=executable.parent,
                terminal_path_matches=True,
                terminal_build_matches=True,
                terminal_broker_matches=True,
                terminal_responsive=True,
            )
            launcher = Mock()
            launcher.launch.return_value = SimpleNamespace(
                executable=executable, pid=456, reused_existing=False, process_stamp=123
            )
            supervisor = Mock()
            supervisor.connect.return_value = snapshot
            controller = Mock()
            controller.activate_and_maximize.return_value = WindowObservation(
                10, 456, WindowState.VISIBLE, True, True
            )
            stamps = iter((123, 456))
            runtime = TerminalRuntime(
                executable,
                launcher,
                supervisor,
                window_factory=lambda _path: controller,
                process_stamper=lambda _pid: next(stamps),
                monitor_enabled=False,
            )
            with self.assertRaisesRegex(RuntimeError, "process_identity_unverified"):
                runtime.start()
            controller.stop.assert_called_once()
            supervisor.close.assert_called_once()

    def test_runtime_rejects_recovery_before_start(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            runtime = TerminalRuntime(
                executable, Mock(), Mock(), window_factory=lambda _path: Mock()
            )
            with self.assertRaises(RuntimeError):
                runtime.recover()


if __name__ == "__main__":
    unittest.main()
