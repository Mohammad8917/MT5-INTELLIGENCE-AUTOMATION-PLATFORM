"""Runtime validation tests for configured MT5 terminal instances."""

import unittest

from mt5_platform.terminal.models import TerminalInstance


class TerminalInstanceTests(unittest.TestCase):
    def test_accepts_valid_instance_with_and_without_account_identity(self) -> None:
        configured = TerminalInstance(
            "demo",
            "Demo",
            "C:/Broker/terminal64.exe",
            portable=True,
            login=123456,
            server="Broker-Demo",
        )
        discovered = TerminalInstance(
            "portable",
            "Portable",
            "C:/Portable/terminal64.exe",
        )
        self.assertTrue(configured.portable)
        self.assertEqual(configured.login, 123456)
        self.assertIsNone(discovered.login)

    def test_rejects_missing_or_wrongly_typed_required_fields(self) -> None:
        for values in [
            {"id": "", "name": "Demo", "terminal_path": "C:/Broker/terminal64.exe"},
            {"id": "demo", "name": "", "terminal_path": "C:/Broker/terminal64.exe"},
            {"id": "demo", "name": "Demo", "terminal_path": ""},
            {"id": 1, "name": "Demo", "terminal_path": "C:/Broker/terminal64.exe"},
        ]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                TerminalInstance(**values)

    def test_rejects_non_boolean_portable_flag(self) -> None:
        with self.assertRaisesRegex(ValueError, "portable"):
            TerminalInstance("demo", "Demo", "C:/Broker/terminal64.exe", portable=1)

    def test_rejects_boolean_float_or_non_positive_login(self) -> None:
        for login in (True, 123.5, 0, -1):
            with self.subTest(login=login), self.assertRaises(ValueError):
                TerminalInstance(
                    "demo", "Demo", "C:/Broker/terminal64.exe", login=login, server="Broker-Demo"
                )

    def test_requires_non_empty_string_server_for_configured_login(self) -> None:
        for server in ("", "   ", None):
            with self.subTest(server=server), self.assertRaises(ValueError):
                TerminalInstance(
                    "demo", "Demo", "C:/Broker/terminal64.exe", login=123456, server=server
                )

    def test_requires_server_field_to_remain_a_string_without_login(self) -> None:
        with self.assertRaisesRegex(ValueError, "server"):
            TerminalInstance("demo", "Demo", "C:/Broker/terminal64.exe", server=123)


if __name__ == "__main__":
    unittest.main()
