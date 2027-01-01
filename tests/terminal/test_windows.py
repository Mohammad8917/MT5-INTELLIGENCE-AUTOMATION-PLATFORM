"""Terminal window behavior tests adapted from PhaCod/ZoneTradingApp-OSS.

Upstream: core/desktop/tests/test_terminal_windows.py
Commit: 59d441aaa0df8fa883f240ef303c59a11f11f935
Blob: 74c926cb95e2826922942269cb0b853127fec6c6
Adaptation: ten headless-safe controller/identity tests retained; application service,
worker, UI-localization and native Tk integration tests are outside this unit-test
module. Their unported coverage is recorded in docs/THIRD_PARTY-CODE-ADOPTION.md.
License: Apache-2.0; see third_party/licenses and third_party/notices.
"""

import unittest
from unittest.mock import Mock, patch

from mt5_platform.terminal import windows


class TerminalWindowTests(unittest.TestCase):
    def _fake_user32(self, pids: dict[int, int], visible: dict[int, bool]) -> Mock:
        api = Mock()
        api.GetWindowThreadProcessId.side_effect = lambda hwnd, pointer: setattr(
            pointer._obj, "value", pids[hwnd]
        )
        api.ShowWindowAsync.side_effect = lambda hwnd, command: (
            visible.__setitem__(hwnd, command != 0) or True
        )
        api.IsWindow.return_value = True
        api.IsWindowVisible.side_effect = lambda hwnd: visible[hwnd]
        api.IsIconic.return_value = False
        api.GetWindowTextLengthW.return_value = 0
        api.GetWindowLongW.return_value = 0
        api.SetForegroundWindow.return_value = True
        return api

    def test_new_install_leaves_other_hidden_instances_alone(self) -> None:
        old = windows.TerminalWindows("C:/Broker/terminal64.exe", True)
        other = windows.TerminalWindows("C:/Other/terminal64.exe", True)
        with (
            patch.object(old, "_apply", return_value=1) as old_apply,
            patch.object(other, "_apply", return_value=1) as other_apply,
            patch.object(old, "current_pids", return_value={10}),
        ):
            with windows.interactive_setup():
                self.assertTrue(windows.setup_active())
                self.assertFalse(windows.setup_active(old.path))
                self.assertTrue(old.hidden)
                old.reset_for_start(True)
                self.assertTrue(old.hidden)
                old.hide()
            self.assertFalse(windows.setup_active())
            old_apply.assert_called_once_with(False, explicit=True)
            other_apply.assert_not_called()
            self.assertTrue(other.hidden)

    def test_setup_for_one_path_suspends_only_that_controller(self) -> None:
        mine = windows.TerminalWindows("C:/Broker/terminal64.exe", True)
        other = windows.TerminalWindows("C:/Other/terminal64.exe", True)
        with (
            patch.object(mine, "_apply", return_value=1) as mine_apply,
            patch.object(other, "_apply", return_value=1) as other_apply,
        ):
            with windows.interactive_setup("C:/Broker/terminal64.exe"):
                self.assertTrue(windows.setup_active(mine.path))
                self.assertFalse(windows.setup_active(other.path))
                self.assertFalse(mine.hidden)
                with self.assertRaises(windows.TerminalWindowError) as caught:
                    mine.hide()
                self.assertEqual(caught.exception.key, "mt5.window.setup_active")
            mine_apply.assert_called_once_with(True)
            other_apply.assert_not_called()
            self.assertTrue(other.hidden)
            self.assertFalse(mine.hidden)
            mine.reset_for_start(True)
            self.assertTrue(mine.hidden)

    def test_exact_path_matching_excludes_nearby_terminal_and_worker(self) -> None:
        with patch.object(
            windows.processes,
            "running_executables",
            return_value={
                10: "C:/Broker/terminal64.exe",
                11: "C:/Broker/other.exe",
                12: "C:/Broker Copy/terminal64.exe",
            },
        ):
            self.assertEqual(windows.exact_pids("C:/Broker/terminal64.exe"), {10})

    def test_hide_and_show_touch_only_current_pid_and_keep_helper_windows_hidden(self) -> None:
        visible = {101: True, 102: False, 103: False}
        api = self._fake_user32({101: 10, 102: 10, 103: 10}, visible)
        controller = windows.TerminalWindows("C:/Broker/terminal64.exe")
        with (
            patch.object(windows, "_user32", return_value=api),
            patch.object(windows, "exact_pids", return_value={10}),
            patch.object(
                windows,
                "terminal_windows",
                return_value=[
                    (101, 10, True, False),
                    (102, 10, False, True),
                    (103, 10, False, True),
                ],
            ),
            patch.object(controller, "_start_monitor"),
        ):
            self.assertEqual(controller.hide(), 1)
            self.assertTrue(controller.hidden)
            self.assertEqual(api.ShowWindowAsync.call_args_list[0].args, (101, 0))
            self.assertEqual(controller.show(), 1)
            self.assertFalse(controller.hidden)
            self.assertEqual(api.ShowWindowAsync.call_args_list[-1].args, (101, 9))
            api.SetForegroundWindow.assert_called_once_with(101)

    def test_reused_window_handle_is_not_touched(self) -> None:
        api = self._fake_user32({101: 99}, {101: True})
        controller = windows.TerminalWindows("C:/Broker/terminal64.exe")
        with (
            patch.object(windows, "_user32", return_value=api),
            patch.object(windows, "terminal_windows", return_value=[(101, 10, True, False)]),
        ):
            self.assertEqual(controller.show(), 0)
        api.ShowWindowAsync.assert_not_called()

    def test_auto_hide_waits_while_login_or_setup_dialog_is_visible(self) -> None:
        visible = {101: True, 102: True}
        api = self._fake_user32({101: 10, 102: 10}, visible)
        controller = windows.TerminalWindows("C:/Broker/terminal64.exe", True)
        controller._pids = {10}
        with (
            patch.object(windows, "_user32", return_value=api),
            patch.object(windows, "exact_pids", return_value={10}),
            patch.object(
                windows,
                "terminal_windows",
                return_value=[(101, 10, True, False), (102, 10, True, True)],
            ),
        ):
            self.assertEqual(controller._apply(False), 0)
        api.ShowWindowAsync.assert_not_called()
        with (
            patch.object(windows, "_user32", return_value=api),
            patch.object(windows, "exact_pids", return_value={10}),
            patch.object(windows, "terminal_windows", return_value=[(101, 10, True, False)]),
        ):
            self.assertEqual(controller._apply(False), 1)
        api.ShowWindowAsync.assert_called_once_with(101, 0)

    def test_explicit_hide_also_hides_an_owned_alert_popup(self) -> None:
        visible = {101: True, 102: True}
        api = self._fake_user32({101: 10, 102: 10}, visible)
        controller = windows.TerminalWindows("C:/Broker/terminal64.exe")
        with (
            patch.object(windows, "_user32", return_value=api),
            patch.object(windows, "exact_pids", return_value={10}),
            patch.object(
                windows,
                "terminal_windows",
                return_value=[(101, 10, True, False), (102, 10, True, True)],
            ),
            patch.object(controller, "_start_monitor"),
        ):
            self.assertEqual(controller.hide(), 2)
            api.ShowWindowAsync.assert_any_call(101, 0)
            api.ShowWindowAsync.assert_any_call(102, 0)
            controller.stop()

    def test_monitor_never_captures_new_pid_or_rehides_reopened_window(self) -> None:
        visible = {101: True, 202: True, 203: True}
        api = self._fake_user32({101: 10, 202: 20, 203: 10}, visible)
        controller = windows.TerminalWindows("C:/Broker/terminal64.exe", True)
        with (
            patch.object(windows, "_user32", return_value=api),
            patch.object(windows, "exact_pids", return_value={10}),
            patch.object(windows, "terminal_windows", return_value=[(101, 10, True, False)]),
            patch.object(controller, "_start_monitor"),
        ):
            controller.start(False)
        api.ShowWindowAsync.assert_called_once_with(101, 0)
        with (
            patch.object(windows, "_user32", return_value=api),
            patch.object(windows, "exact_pids", return_value={10, 20}),
            patch.object(
                windows,
                "terminal_windows",
                return_value=[
                    (101, 10, True, False),
                    (202, 20, True, False),
                    (203, 10, True, True),
                ],
            ),
        ):
            controller._apply(False)
        api.ShowWindowAsync.assert_called_once_with(101, 0)

    def test_hidden_start_does_not_launch_a_second_terminal(self) -> None:
        controller = windows.TerminalWindows("C:/Broker/terminal64.exe", True)
        with (
            patch.object(controller, "_start_monitor"),
            patch.object(controller, "_apply") as apply,
            patch.object(windows, "exact_pids", return_value={10}),
        ):
            controller.start(True)
            apply.assert_called_once_with(False)
            self.assertEqual(controller._pids, {10})
        with (
            patch.object(controller, "_start_monitor"),
            patch.object(windows, "exact_pids", return_value=set()),
            patch.object(controller, "_apply"),
        ):
            controller.start(True)
            self.assertEqual(controller._pids, {10})

    def test_stopping_restores_owned_hidden_windows(self) -> None:
        controller = windows.TerminalWindows("C:/Broker/terminal64.exe", True)
        controller._hidden_windows.add((101, 10))
        with patch.object(controller, "_apply") as apply:
            controller.stop()
        apply.assert_called_once_with(True)

    def test_stopping_restores_hidden_windows_before_monitor_timeout(self) -> None:
        controller = windows.TerminalWindows("C:/Broker/terminal64.exe", True)
        controller._hidden_windows.add((101, 10))
        thread = Mock()
        thread.is_alive.return_value = True
        controller._thread = thread
        with patch.object(controller, "_apply") as apply:
            with self.assertRaises(TimeoutError):
                controller.stop()
        apply.assert_called_once_with(True)
        self.assertIs(controller._thread, thread)


if __name__ == "__main__":
    unittest.main()
