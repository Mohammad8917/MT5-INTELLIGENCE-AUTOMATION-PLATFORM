"""Windows process inspection tests for the MT5 terminal adapter."""

import ctypes
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock, patch

from mt5_platform.terminal import processes


class ProcessInspectionTests(unittest.TestCase):
    def test_normalize_uses_canonical_path_and_falls_back_when_resolution_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sub" / ".." / "terminal64.exe"
            expected = os.path.normcase(os.path.normpath(str(path.resolve())))
            self.assertEqual(processes.normalize(path), expected)
            with patch.object(Path, "resolve", side_effect=OSError("denied")):
                fallback = os.path.normcase(os.path.abspath(str(path.expanduser())))
                self.assertEqual(processes.normalize(path), fallback)

    def test_process_stamp_returns_creation_time_and_closes_handle(self) -> None:
        api = Mock()
        api.OpenProcess.return_value = 123
        api.GetExitCodeProcess.side_effect = lambda _handle, pointer: (
            setattr(pointer._obj, "value", 259) or True
        )

        def set_times(
            _handle: object,
            created: object,
            _exited: object,
            _kernel: object,
            _user: object,
        ) -> bool:
            file_time = cast(Any, created)._obj
            file_time.dwHighDateTime = 1
            file_time.dwLowDateTime = 2
            return True

        api.GetProcessTimes.side_effect = set_times
        with patch.object(processes.ctypes, "WinDLL", return_value=api):
            self.assertEqual(processes.process_stamp(456), (1 << 32) | 2)
        api.CloseHandle.assert_called_once_with(123)

    def test_process_stamp_rejects_unavailable_and_exited_processes(self) -> None:
        api = Mock()
        api.OpenProcess.return_value = 123
        with patch.object(processes.ctypes, "WinDLL", return_value=api):
            api.GetExitCodeProcess.return_value = False
            self.assertIsNone(processes.process_stamp(456))
            api.GetExitCodeProcess.side_effect = lambda _handle, pointer: (
                setattr(pointer._obj, "value", 0) or True
            )
            self.assertIsNone(processes.process_stamp(456))
            api.GetExitCodeProcess.side_effect = lambda _handle, pointer: (
                setattr(pointer._obj, "value", 259) or True
            )
            api.GetProcessTimes.return_value = False
            self.assertIsNone(processes.process_stamp(456))
        self.assertEqual(api.CloseHandle.call_count, 3)

    def test_process_stamp_returns_none_when_open_process_fails(self) -> None:
        api = Mock()
        api.OpenProcess.return_value = 0
        with patch.object(processes.ctypes, "WinDLL", return_value=api):
            self.assertIsNone(processes.process_stamp(456))
        api.CloseHandle.assert_not_called()

    def test_running_executables_enumerates_only_queryable_processes(self) -> None:
        api = Mock()

        def enumerate_processes(pids: object, _size: int, needed: object) -> bool:
            process_array = cast(Any, pids)
            process_array[0] = 123
            process_array[1] = 456
            cast(Any, needed)._obj.value = 2 * ctypes.sizeof(processes.wintypes.DWORD)
            return True

        api.K32EnumProcesses.side_effect = enumerate_processes
        api.OpenProcess.side_effect = [100, 0]

        def query_image(
            _handle: object,
            _flags: int,
            buffer: object,
            length: object,
        ) -> bool:
            image_buffer = cast(Any, buffer)
            image_buffer.value = r"C:\Broker\terminal64.exe"
            cast(Any, length)._obj.value = len(image_buffer.value)
            return True

        api.QueryFullProcessImageNameW.side_effect = query_image
        with patch.object(processes.ctypes, "WinDLL", return_value=api):
            result = processes.running_executables()
        self.assertEqual(result, {123: r"C:\Broker\terminal64.exe"})
        api.CloseHandle.assert_called_once_with(100)

    def test_process_stamp_is_unavailable_off_windows(self) -> None:
        with patch.object(processes.os, "name", "posix"):
            self.assertIsNone(processes.process_stamp(456))

    def test_running_executables_is_empty_off_windows(self) -> None:
        with patch.object(processes.os, "name", "posix"):
            self.assertEqual(processes.running_executables(), {})

    def test_running_executables_expands_pid_buffer_when_full(self) -> None:
        api = Mock()
        calls = 0

        def enumerate_processes(pids: object, _size: int, needed: object) -> bool:
            nonlocal calls
            calls += 1
            process_array = cast(Any, pids)
            needed_value = cast(Any, needed)._obj
            if calls == 1:
                needed_value.value = ctypes.sizeof(process_array)
            else:
                process_array[0] = 123
                needed_value.value = ctypes.sizeof(processes.wintypes.DWORD)
            return True

        api.K32EnumProcesses.side_effect = enumerate_processes
        api.OpenProcess.return_value = 0
        with patch.object(processes.ctypes, "WinDLL", return_value=api):
            self.assertEqual(processes.running_executables(), {})
        self.assertEqual(api.K32EnumProcesses.call_count, 2)

    def test_running_executables_returns_empty_when_process_enumeration_fails(self) -> None:
        api = Mock()
        api.K32EnumProcesses.return_value = False
        with patch.object(processes.ctypes, "WinDLL", return_value=api):
            self.assertEqual(processes.running_executables(), {})

    def test_running_executables_uses_psapi_fallback(self) -> None:
        kernel32 = SimpleNamespace(
            OpenProcess=Mock(return_value=0),
            QueryFullProcessImageNameW=Mock(),
            CloseHandle=Mock(),
        )
        psapi = SimpleNamespace(EnumProcesses=Mock(return_value=False))
        with patch.object(processes.ctypes, "WinDLL", side_effect=[kernel32, psapi]):
            self.assertEqual(processes.running_executables(), {})
        psapi.EnumProcesses.assert_called_once()

    def test_pids_under_matches_directory_boundary_not_prefix_siblings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "MT5"
            sibling = Path(directory) / "MT5-copy"
            inside = root / "terminal64.exe"
            outside = sibling / "terminal64.exe"
            result = processes.pids_under(
                root,
                {10: str(inside), 11: str(outside), 12: str(root / "MQL5" / "terminal.exe")},
            )
        self.assertEqual(result, [10, 12])

    def test_request_close_posts_only_to_visible_windows_owned_by_requested_pids(self) -> None:
        api = Mock()

        def enumerate_windows(callback: object, parameter: object) -> bool:
            callback_function = cast(Any, callback)
            callback_function(101, parameter)
            callback_function(202, parameter)
            return True

        api.EnumWindows.side_effect = enumerate_windows
        api.GetWindowThreadProcessId.side_effect = lambda hwnd, pointer: setattr(
            pointer._obj, "value", 10 if hwnd == 101 else 20
        )
        api.IsWindowVisible.return_value = True
        api.PostMessageW.return_value = True
        with patch.object(processes.ctypes, "WinDLL", return_value=api):
            self.assertEqual(processes.request_close([10]), 1)
        api.PostMessageW.assert_called_once_with(101, processes.WM_CLOSE, 0, 0)

    def test_request_close_is_noop_without_windows_or_pids(self) -> None:
        with patch.object(processes.os, "name", "posix"):
            self.assertEqual(processes.request_close([10]), 0)
        self.assertEqual(processes.request_close([]), 0)

    def test_wait_exit_returns_when_processes_disappear(self) -> None:
        with (
            patch.object(processes, "pids_under", side_effect=[[10], []]),
            patch.object(processes.time, "sleep") as sleep,
        ):
            self.assertTrue(processes.wait_exit(Path("C:/Broker"), timeout=1))
        sleep.assert_called_once_with(0.5)

    def test_wait_exit_returns_false_when_process_remains(self) -> None:
        with (
            patch.object(processes, "pids_under", return_value=[10]),
            patch.object(processes.time, "monotonic", side_effect=[0.0, 1.0]),
            patch.object(processes.time, "sleep"),
        ):
            self.assertFalse(processes.wait_exit(Path("C:/Broker"), timeout=1))


if __name__ == "__main__":
    unittest.main()
