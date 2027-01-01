"""Adapted upstream tests for exact MT5 window identity and PID safety."""

# Modified from PhaCod/ZoneTradingApp-OSS at commit
# 59d441aaa0df8fa883f240ef303c59a11f11f935 (Apache-2.0).
# Upstream blob: 62f0f374afdf491bc6e9cdca5346223fc3bb5a52.
# The account-title path-override test is deliberately inverted to enforce the
# target requirement that account/server evidence cannot override executable identity.
# See docs/THIRD_PARTY-CODE-ADOPTION.md for provenance and adaptation details.

import os
import unittest
from unittest.mock import Mock, patch

from mt5_platform.terminal import window_identity as identity
from mt5_platform.terminal import windows as terminal_windows


class WindowIdentityTests(unittest.TestCase):
    def test_native_process_creation_stamp_is_stable(self) -> None:
        first = identity.processes.process_stamp(os.getpid())
        if os.name == "nt":
            self.assertIsInstance(first, int)
            self.assertEqual(identity.processes.process_stamp(os.getpid()), first)
        self.assertIsNone(identity.processes.process_stamp(0))

    def setUp(self) -> None:
        self.old, self.new = "C:/MT5/old/terminal64.exe", "C:/MT5/new/terminal64.exe"
        self.rows = [
            identity.Window(101, 10, False, False, "111 - Broker-Demo - Old", identity.MAIN_CLASS),
            identity.Window(202, 20, True, False, "222 - Broker-Demo - New", identity.MAIN_CLASS),
            identity.Window(203, 20, True, True, "Login", "#32770"),
        ]
        self.aliases = {10: self.old, 20: self.old}
        self.correct_paths = {10: self.old, 20: self.new}
        with identity._lock:
            identity._launches.clear()
            identity._missing.clear()
        self.addCleanup(identity._launches.clear)

    def select(
        self,
        login: int | None = None,
        server: str = "Broker-Demo",
        **kwargs: object,
    ) -> list[tuple[int, int, bool, bool]]:
        return identity.select_windows(
            self.new, login, server, rows=self.rows, executables=self.aliases, **kwargs
        )

    def test_account_title_never_overrides_wrong_executable_path(self) -> None:
        self.assertEqual(self.select(222), [])
        self.assertEqual(
            identity.select_windows(
                self.new, 222, "Broker-Demo", rows=self.rows, executables=self.correct_paths
            ),
            [(202, 20, True, False), (203, 20, True, True)],
        )
        self.assertEqual(
            identity.select_windows(
                self.new, 22, "Broker-Demo", rows=self.rows, executables=self.correct_paths
            ),
            [],
        )
        self.assertEqual(
            identity.select_windows(
                self.new, 222, "Other-Demo", rows=self.rows, executables=self.correct_paths
            ),
            [],
        )

    def test_server_delimiters_include_demo_colon_but_never_a_longer_server(self) -> None:
        titles = (
            "53182812 - ICMarketsSC-Demo: Tài khoản Demo - Hedge - Raw Trading Ltd",
            "53182812 - ICMarketsSC-Demo [Demo Account]",
            "53182812 - ICMarketsSC-Demo (Hedge)",
            "53182812 - ICMarketsSC-Demo",
        )
        for title in titles:
            with self.subTest(title=title):
                rows = [identity.Window(202, 20, True, False, title, identity.MAIN_CLASS)]
                self.assertEqual(
                    identity.select_windows(
                        self.new,
                        53182812,
                        "ICMarketsSC-Demo",
                        rows=rows,
                        executables=self.correct_paths,
                    ),
                    [(202, 20, True, False)],
                )
        for server in (
            "ICMarketsSC-Demo2",
            "ICMarketsSC-Demo_2",
            "ICMarketsSC-Demo-2",
            "ICMarketsSC-Demo.2",
        ):
            rows = [
                identity.Window(
                    202,
                    20,
                    True,
                    False,
                    "53182812 - " + server + ": Demo",
                    identity.MAIN_CLASS,
                )
            ]
            self.assertEqual(
                identity.select_windows(
                    self.new,
                    53182812,
                    "ICMarketsSC-Demo",
                    rows=rows,
                    executables={20: self.new},
                ),
                [],
            )
        rows = [
            identity.Window(
                202,
                20,
                True,
                False,
                "222 - Exness-MT5Real18 - Hedge",
                identity.MAIN_CLASS,
            )
        ]
        self.assertEqual(
            identity.select_windows(
                self.new, 222, "Exness-MT5Real18", rows=rows, executables={20: self.new}
            )[0][1],
            20,
        )

    def test_unique_path_fallback_accepts_unnumbered_title_but_refuses_another_account(
        self,
    ) -> None:
        rows = [identity.Window(202, 20, True, False, "MetaTrader 5", identity.MAIN_CLASS)]
        args = dict(rows=rows, executables={20: self.new})
        self.assertEqual(
            identity.select_windows(self.new, 222, "Broker-Demo", **args),
            [(202, 20, True, False)],
        )
        for title in ("333 - Broker-Demo: Live EA", "222 - Other-Demo: Demo"):
            args["rows"] = [identity.Window(202, 20, True, False, title, identity.MAIN_CLASS)]
            self.assertEqual(identity.select_windows(self.new, 222, "Broker-Demo", **args), [])
        with self.assertRaises(identity.WindowIdentityError):
            identity.select_windows(
                self.new,
                222,
                "Broker-Demo",
                rows=rows,
                executables={20: self.new, 30: self.new},
            )

    def test_missing_window_logs_once_per_state_without_account_or_titles(self) -> None:
        self.aliases = self.correct_paths
        with patch.object(identity, "logger") as logger:
            self.assertEqual(self.select(999), [])
            self.assertEqual(self.select(999), [])
            logger.warning.assert_called_once()
            args = logger.warning.call_args.args
            self.assertIn("mt5.window.not_found", args[0])
            self.assertEqual(args[1:], (True, True, 2))
            self.assertNotIn("999", repr(args))
            self.assertNotIn("Broker-Demo", repr(args))
            self.assertNotIn("111 - Broker-Demo - Old", repr(args))
            self.select(222)  # recovery resets the missing-state warning
            self.assertEqual(self.select(999), [])
            self.assertEqual(logger.warning.call_count, 2)

    def test_attach_existing_keeps_verified_pid_across_title_changes_and_rejects_reuse(
        self,
    ) -> None:
        self.rows[1] = identity.Window(
            202,
            20,
            True,
            False,
            "222 - Broker-Demo: Tài khoản Demo",
            identity.MAIN_CLASS,
        )
        controller = terminal_windows.TerminalWindows(self.new)
        controller.identify(222, "Broker-Demo")
        with (
            patch.object(identity, "enumerate_windows", side_effect=lambda: self.rows),
            patch.object(
                identity.processes, "running_executables", return_value=self.correct_paths
            ),
            patch.object(identity.processes, "process_stamp", return_value=123) as stamp,
        ):
            controller.attach("C:/MT5/new")
            self.assertEqual(controller._attachment.pid, 20)
            self.rows[1] = identity.Window(
                202, 20, True, False, "MetaTrader 5", identity.MAIN_CLASS
            )
            self.assertEqual(controller.matching_windows()[0][1], 20)
            self.rows[1] = identity.Window(
                202,
                20,
                True,
                False,
                "333 - Broker-Demo: Other account",
                identity.MAIN_CLASS,
            )
            self.assertEqual(controller.matching_windows(), [])
            self.rows[1] = identity.Window(
                202, 20, True, False, "MetaTrader 5", identity.MAIN_CLASS
            )
            stamp.return_value = 456
            self.assertEqual(controller.matching_windows(), [])

    def test_worker_reported_path_can_attach_one_unnumbered_existing_terminal(self) -> None:
        rows = [identity.Window(202, 20, True, False, "MetaTrader 5", identity.MAIN_CLASS)]
        with (
            patch.object(identity, "enumerate_windows", return_value=rows),
            patch.object(identity.processes, "running_executables", return_value={20: self.new}),
            patch.object(identity.processes, "process_stamp", return_value=123),
        ):
            attached = identity.attach_existing(
                "C:/MT5/missing/terminal64.exe", 222, "Broker-Demo", "C:/MT5/new"
            )
            self.assertEqual(attached.pid, 20)

    def test_owned_app_pid_is_rejected_when_account_title_mismatches(self) -> None:
        process = Mock(pid=20)
        process.poll.return_value = None
        identity.remember_launch(self.new, process)
        self.assertEqual(self.select(111), [])  # live launched PID cannot be overridden by title
        process.poll.return_value = 0
        self.aliases = self.correct_paths
        self.assertEqual(self.select(222)[0][1], 20)  # exact path after launched handle exits
        self.assertIsNone(identity.launched_pid(self.new))

    def test_duplicate_logins_or_path_matches_are_refused(self) -> None:
        self.rows.append(
            identity.Window(
                303,
                30,
                True,
                False,
                "222 - Broker-Demo - Duplicate",
                identity.MAIN_CLASS,
            )
        )
        with self.assertRaises(identity.WindowIdentityError):
            identity.select_windows(
                self.new,
                222,
                "Broker-Demo",
                rows=self.rows,
                executables={20: self.new, 30: self.new},
            )
        self.rows[-1] = identity.Window(
            303, 30, True, False, "333 - Broker-Demo - Other", identity.MAIN_CLASS
        )
        self.assertEqual(
            identity.select_windows(
                self.new,
                222,
                "Broker-Demo",
                rows=self.rows,
                executables={20: self.new, 30: self.new},
            )[0][1],
            20,
        )
        with self.assertRaises(identity.WindowIdentityError):
            identity.select_windows(self.old, rows=self.rows, executables=self.aliases)

    def test_non_mt5_window_with_same_title_never_matches(self) -> None:
        self.rows = [identity.Window(500, 50, True, False, "222 - Broker-Demo", "SomeOtherApp")]
        self.assertEqual(self.select(222), [])

    def test_hide_missing_window_raises_instead_of_reporting_success(self) -> None:
        controller = terminal_windows.TerminalWindows(self.new)
        controller.identify(999, "Broker-Demo")
        with (
            patch.object(identity, "enumerate_windows", return_value=self.rows),
            patch.object(identity.processes, "running_executables", return_value=self.aliases),
            patch.object(terminal_windows, "_user32") as api,
        ):
            with self.assertRaises(terminal_windows.TerminalWindowError) as caught:
                controller.hide()
            self.assertEqual(caught.exception.key, "mt5.window.not_found")
            self.assertFalse(controller.hidden)
            api.assert_not_called()

    def test_zero_hide_result_only_succeeds_if_the_matched_main_is_already_hidden(self) -> None:
        controller = terminal_windows.TerminalWindows(self.new)
        with (
            patch.object(controller, "current_pids", return_value={20}),
            patch.object(controller, "_apply", return_value=0),
            patch.object(controller, "matching_windows", return_value=[]) as matches,
            patch.object(controller, "_start_monitor"),
        ):
            with self.assertRaises(terminal_windows.TerminalWindowError) as caught:
                controller.hide()
            self.assertEqual(caught.exception.key, "mt5.window.not_found")
            matches.return_value = [(202, 20, True, False), (203, 20, True, True)]
            with self.assertRaises(terminal_windows.TerminalWindowError) as caught:
                controller.hide()
            # An active setup flow is refused before hiding; a main that stays
            # visible otherwise could not be hidden.
            self.assertEqual(caught.exception.key, "mt5.window.unavailable")
            matches.return_value = [(202, 20, False, False)]
            self.assertEqual(controller.hide(), 0)


if __name__ == "__main__":
    unittest.main()
