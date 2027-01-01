"""Tests for PID-safe Win32 window inspection and terminal status."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mt5_platform.terminal.contracts import WindowState
from mt5_platform.terminal.window_state import (
    TerminalObservation,
    WindowControlError,
    WindowObservation,
    _process_alive,
    activate_and_maximize,
    inspect_terminal_status,
    inspect_window,
)


class WindowStateTests(unittest.TestCase):
    @staticmethod
    def _api(
        *,
        owner_pid: int = 123,
        send_result: int = 1,
        visible: bool = True,
        iconic: bool = False,
        maximized: bool = True,
        foreground: int = 100,
    ) -> Mock:
        api = Mock()
        api.IsWindow.return_value = True
        api.GetWindowThreadProcessId.side_effect = lambda _hwnd, pointer: (
            setattr(pointer._obj, "value", owner_pid) or 1
        )
        api.SendMessageTimeoutW.return_value = send_result
        api.IsWindowVisible.return_value = visible
        api.IsIconic.return_value = iconic
        api.IsZoomed.return_value = maximized
        api.GetForegroundWindow.return_value = foreground
        return api

    def test_inspect_window_verifies_owner_pid_and_visible_foreground_state(self) -> None:
        api = self._api()
        with patch("mt5_platform.terminal.window_state._user32", return_value=api):
            result = inspect_window(100, 123)
        self.assertEqual(result.state, WindowState.VISIBLE)
        self.assertTrue(result.maximized)
        self.assertTrue(result.foreground)
        self.assertTrue(result.responsive)

    def test_inspect_window_distinguishes_hidden_and_minimized_states(self) -> None:
        for visible, iconic, expected in (
            (False, False, WindowState.HIDDEN),
            (True, True, WindowState.MINIMIZED),
        ):
            api = self._api(visible=visible, iconic=iconic)
            with patch("mt5_platform.terminal.window_state._user32", return_value=api):
                result = inspect_window(100, 123)
            self.assertEqual(result.state, expected)
            self.assertTrue(result.responsive)

    def test_inspect_window_rejects_wrong_owner_pid(self) -> None:
        api = self._api(owner_pid=999)
        with patch("mt5_platform.terminal.window_state._user32", return_value=api):
            result = inspect_window(100, 123)
        self.assertEqual(result.state, WindowState.UNKNOWN)
        self.assertFalse(result.responsive)
        api.SendMessageTimeoutW.assert_not_called()

    def test_inspect_window_distinguishes_timeout_from_other_win32_failure(self) -> None:
        for error, expected in (
            (1460, WindowState.NOT_RESPONDING),
            (5, WindowState.UNKNOWN),
        ):
            api = self._api(send_result=0)
            with (
                patch(
                    "mt5_platform.terminal.window_state._user32",
                    return_value=api,
                ),
                patch(
                    "mt5_platform.terminal.window_state.ctypes.get_last_error",
                    return_value=error,
                ),
            ):
                result = inspect_window(100, 123)
            self.assertEqual(result.state, expected)

    def test_inspect_window_invalid_handle_uses_process_liveness_without_guessing(self) -> None:
        api = self._api()
        api.IsWindow.return_value = False
        for alive, expected in (
            (False, WindowState.PROCESS_EXITED),
            (True, WindowState.UNKNOWN),
            (None, WindowState.UNKNOWN),
        ):
            with (
                patch(
                    "mt5_platform.terminal.window_state._user32",
                    return_value=api,
                ),
                patch(
                    "mt5_platform.terminal.window_state._process_alive",
                    return_value=alive,
                ),
            ):
                result = inspect_window(100, 123)
            self.assertEqual(result.state, expected)

    def test_inspect_window_rejects_invalid_arguments(self) -> None:
        with self.assertRaises(ValueError):
            inspect_window(0, 123)
        with self.assertRaises(ValueError):
            inspect_window(100, 0)
        with self.assertRaises(ValueError):
            inspect_window(100, 123, timeout_ms=0)

    def test_inspect_window_rejects_non_integer_or_non_positive_timeout(self) -> None:
        for timeout in (True, 0, -1, 1.5):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                inspect_window(100, 123, timeout_ms=timeout)

    def test_inspect_terminal_rejects_non_windows_platform(self) -> None:
        executable = Path.cwd() / "MT5" / "terminal64.exe"
        with (
            patch("mt5_platform.terminal.window_state.os.name", "posix"),
            self.assertRaises(WindowControlError) as caught,
        ):
            from mt5_platform.terminal.window_state import inspect_terminal

            inspect_terminal(executable)
        self.assertEqual(caught.exception.key, "mt5.window.unsupported")

    def test_activate_and_maximize_requires_one_exact_main_window(self) -> None:
        path = Path.cwd() / "MT5" / "terminal64.exe"
        with (
            patch("mt5_platform.terminal.window_state._user32", return_value=Mock()),
            patch("mt5_platform.terminal.window_state._main_windows", return_value=[]),
            self.assertRaises(WindowControlError) as caught,
        ):
            activate_and_maximize(path)
        self.assertEqual(caught.exception.key, "mt5.window.not_found")
        with (
            patch("mt5_platform.terminal.window_state._user32", return_value=Mock()),
            patch(
                "mt5_platform.terminal.window_state._main_windows",
                return_value=[(1, 2), (3, 4)],
            ),
            self.assertRaises(WindowControlError) as caught,
        ):
            activate_and_maximize(path)
        self.assertEqual(caught.exception.key, "mt5.window.ambiguous")

    def test_activate_and_maximize_rejects_unresponsive_or_unverified_window(self) -> None:
        path = Path.cwd() / "MT5" / "terminal64.exe"
        for state, key in (
            (WindowState.NOT_RESPONDING, "mt5.window.not_responding"),
            (WindowState.PROCESS_EXITED, "mt5.window.process_exited"),
            (WindowState.UNKNOWN, "mt5.window.identity_unverified"),
        ):
            with (
                patch("mt5_platform.terminal.window_state._user32", return_value=Mock()),
                patch(
                    "mt5_platform.terminal.window_state._main_windows",
                    return_value=[(1, 2)],
                ),
                patch(
                    "mt5_platform.terminal.window_state.inspect_window",
                    return_value=WindowObservation(1, 2, state, False),
                ),
                self.assertRaises(WindowControlError) as caught,
            ):
                activate_and_maximize(path)
            self.assertEqual(caught.exception.key, key)

    def test_activate_and_maximize_verifies_restore_maximize_and_foreground(self) -> None:
        api = self._api()
        before = WindowObservation(1, 2, WindowState.MINIMIZED, False, False)
        after = WindowObservation(1, 2, WindowState.VISIBLE, True, True)
        with (
            patch("mt5_platform.terminal.window_state._user32", return_value=api),
            patch(
                "mt5_platform.terminal.window_state._main_windows",
                return_value=[(1, 2)],
            ),
            patch(
                "mt5_platform.terminal.window_state.inspect_window",
                side_effect=[before, after],
            ),
        ):
            result = activate_and_maximize(
                Path.cwd() / "MT5" / "terminal64.exe",
                monotonic=iter((0.0, 0.1)).__next__,
                sleep=lambda _delay: None,
            )
        self.assertEqual(result, after)
        self.assertEqual(
            api.ShowWindowAsync.call_args_list,
            [unittest.mock.call(1, 9), unittest.mock.call(1, 3)],
        )
        api.SetForegroundWindow.assert_called_once_with(1)

    def test_activate_and_maximize_reports_maximize_and_activation_failures_separately(
        self,
    ) -> None:
        path = Path.cwd() / "MT5" / "terminal64.exe"
        for final, key in (
            (
                WindowObservation(1, 2, WindowState.VISIBLE, False, True),
                "mt5.window.maximize_unconfirmed",
            ),
            (
                WindowObservation(1, 2, WindowState.VISIBLE, True, False),
                "mt5.window.activation_unconfirmed",
            ),
        ):
            with (
                patch("mt5_platform.terminal.window_state._user32", return_value=Mock()),
                patch(
                    "mt5_platform.terminal.window_state._main_windows",
                    return_value=[(1, 2)],
                ),
                patch(
                    "mt5_platform.terminal.window_state.inspect_window",
                    side_effect=[final, final, final],
                ),
                self.assertRaises(WindowControlError) as caught,
            ):
                activate_and_maximize(
                    path,
                    timeout_seconds=0.1,
                    monotonic=iter((0.0, 0.2)).__next__,
                    sleep=lambda _delay: None,
                )
            self.assertEqual(caught.exception.key, key)

    def test_activate_and_maximize_rejects_non_finite_or_invalid_timeout(self) -> None:
        for timeout in (True, 0, -1, float("nan"), float("inf"), "2"):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                activate_and_maximize(
                    Path.cwd() / "MT5" / "terminal64.exe", timeout_seconds=timeout
                )

    def test_process_alive_returns_unknown_when_open_process_is_denied(self) -> None:
        api = Mock()
        api.OpenProcess.return_value = None
        with patch("mt5_platform.terminal.window_state._kernel32", return_value=api):
            self.assertIsNone(_process_alive(123))
        api.CloseHandle.assert_not_called()

    def test_process_alive_distinguishes_running_exited_and_unknown(self) -> None:
        api = Mock()
        api.OpenProcess.return_value = 456
        for wait_result, expected in (
            (0x00000102, True),
            (0x00000000, False),
            (0xFFFFFFFF, None),
        ):
            api.WaitForSingleObject.return_value = wait_result
            with patch("mt5_platform.terminal.window_state._kernel32", return_value=api):
                self.assertIs(_process_alive(123), expected)
        self.assertEqual(api.CloseHandle.call_count, 3)

    def test_inspect_terminal_status_verifies_process_creation_stamp(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "terminal64.exe"
            executable.write_bytes(b"terminal")
            with (
                patch(
                    "mt5_platform.terminal.window_state.processes.running_executables",
                    return_value={123: str(executable)},
                ),
                patch(
                    "mt5_platform.terminal.window_state.processes.process_stamp",
                    return_value=987,
                ),
                patch(
                    "mt5_platform.terminal.window_state._main_windows",
                    return_value=[],
                ),
            ):
                result = inspect_terminal_status(executable, known_process_stamps=((123, 987),))
            self.assertTrue(result.process_running)
            self.assertTrue(result.process_identity_verified)
            self.assertFalse(result.windows)

    def test_inspect_terminal_status_rejects_pid_reuse_and_preserves_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "terminal64.exe"
            executable.write_bytes(b"terminal")
            for stamp, alive, expected_running, expected_identity in (
                (111, False, False, False),
                (None, True, True, None),
                (None, None, None, None),
            ):
                with (
                    patch(
                        "mt5_platform.terminal.window_state.processes.running_executables",
                        return_value={},
                    ),
                    patch(
                        "mt5_platform.terminal.window_state.processes.process_stamp",
                        return_value=stamp,
                    ),
                    patch(
                        "mt5_platform.terminal.window_state._process_alive",
                        return_value=alive,
                    ),
                    patch(
                        "mt5_platform.terminal.window_state._main_windows",
                        side_effect=WindowControlError("mt5.window.not_found"),
                    ),
                ):
                    result = inspect_terminal_status(executable, known_process_stamps=((123, 987),))
                self.assertIs(result.process_running, expected_running)
                self.assertIs(result.process_identity_verified, expected_identity)
                self.assertEqual(result.windows, ())

    def test_inspect_terminal_status_handles_known_pids_without_creation_stamps(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "terminal64.exe"
            executable.write_bytes(b"terminal")
            with (
                patch(
                    "mt5_platform.terminal.window_state.processes.running_executables",
                    return_value={123: str(executable)},
                ),
                patch(
                    "mt5_platform.terminal.window_state._main_windows",
                    return_value=[(1, 123)],
                ),
                patch(
                    "mt5_platform.terminal.window_state.inspect_window",
                    return_value=WindowObservation(1, 123, WindowState.VISIBLE, True),
                ),
            ):
                result = inspect_terminal_status(executable, known_pids=(123,))
            self.assertTrue(result.process_running)
            self.assertIsNone(result.process_identity_verified)
            self.assertEqual(len(result.windows), 1)

    def test_terminal_observation_crash_property_is_tristate(self) -> None:
        path = Path.cwd() / "MT5" / "terminal64.exe"
        self.assertTrue(TerminalObservation(path, (), (), False).crashed_or_exited)
        self.assertFalse(TerminalObservation(path, (1,), (), True).crashed_or_exited)
        self.assertFalse(TerminalObservation(path, (), (), None).crashed_or_exited)


if __name__ == "__main__":
    unittest.main()
