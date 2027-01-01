"""Tests for MT5 installation discovery and deterministic selection."""

from __future__ import annotations

import builtins
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mt5_platform.terminal.discovery import (
    DATA_HASH,
    DataFolder,
    Installation,
    InstallationSelectionError,
    discover,
    folder_size,
    is_metatrader5_name,
    program_folders,
    read_origin,
    read_uninstall_entries,
    registry_installations,
    resolve_entry_folder,
    scan_data_folders,
    scan_folder_installs,
    select_installation,
    terminal_data_root,
)
from mt5_platform.terminal.lifecycle import TerminalLifecycleState
from mt5_platform.terminal.models import TerminalInstance
from mt5_platform.terminal.runtime import TerminalRuntime
from mt5_platform.terminal.version_info import ExecutableVersion, ExecutableVersionError


class _RegistryRoot:
    def __init__(self, hive: int, view: int) -> None:
        self.hive = hive
        self.view = view

    def __enter__(self) -> _RegistryRoot:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class _RegistrySubkey:
    def __init__(self, root: _RegistryRoot, name: str) -> None:
        self.root = root
        self.name = name

    def __enter__(self) -> _RegistrySubkey:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class _FakeWinreg:
    HKEY_LOCAL_MACHINE = 1
    HKEY_CURRENT_USER = 2
    KEY_READ = 0x20019
    KEY_WOW64_64KEY = 0x100
    KEY_WOW64_32KEY = 0x200

    def OpenKey(
        self, parent: object, subkey: str, _reserved: int = 0, access: int = 0
    ) -> _RegistryRoot | _RegistrySubkey:
        if isinstance(parent, int):
            return _RegistryRoot(parent, access)
        return _RegistrySubkey(parent, subkey)

    @staticmethod
    def EnumKey(_root: _RegistryRoot, index: int) -> str:
        if index == 0:
            return "mt5-uninstall-key"
        raise OSError("no more registry keys")

    @staticmethod
    def QueryValueEx(_key: _RegistrySubkey, name: str) -> tuple[str, int]:
        values = {
            "DisplayName": "MetaTrader 5",
            "InstallLocation": "C:/MT5",
            "UninstallString": '"C:/MT5/uninstall.exe" /remove',
            "QuietUninstallString": '"C:/MT5/uninstall.exe" /quiet',
            "DisplayIcon": '"C:/MT5/terminal64.exe",0',
            "Publisher": "Broker",
        }
        if name not in values:
            raise OSError("value missing")
        return values[name], 1


class DiscoveryTests(unittest.TestCase):
    @staticmethod
    def _install(parent: Path, name: str = "MT5") -> Path:
        folder = parent / name
        folder.mkdir(parents=True, exist_ok=True)
        executable = folder / "terminal64.exe"
        executable.write_bytes(b"terminal")
        return executable

    def test_mt5_name_filter_excludes_mt4_and_unrelated_products(self) -> None:
        self.assertTrue(is_metatrader5_name("MetaTrader 5"))
        self.assertTrue(is_metatrader5_name("Broker MetaTrader Terminal"))
        self.assertFalse(is_metatrader5_name("MetaTrader 4"))
        self.assertFalse(is_metatrader5_name("Trading Terminal"))

    def test_resolve_entry_folder_uses_install_location_then_icon_and_uninstaller(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._install(root)
            folder, found = resolve_entry_folder({"InstallLocation": str(executable.parent)})
            self.assertEqual(folder, executable.parent)
            self.assertTrue(found)
            icon_folder, icon_found = resolve_entry_folder({"DisplayIcon": f'"{executable}",0'})
            self.assertEqual(icon_folder, executable.parent)
            self.assertTrue(icon_found)
            uninstall_folder, uninstall_found = resolve_entry_folder(
                {"UninstallString": f'"{executable.parent / "uninstall.exe"}" /S'}
            )
            self.assertEqual(uninstall_folder, executable.parent)
            self.assertTrue(uninstall_found)

    def test_resolve_entry_folder_reports_missing_executable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing"
            folder, found = resolve_entry_folder({"InstallLocation": str(missing)})
            self.assertEqual(folder, missing)
            self.assertFalse(found)
            self.assertEqual(resolve_entry_folder({}), (None, False))

    def test_registry_installations_separates_valid_stale_and_mt4_entries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._install(Path(directory))
            entries = [
                {
                    "DisplayName": "MetaTrader 5",
                    "InstallLocation": str(executable.parent),
                    "_key": "valid",
                },
                {
                    "DisplayName": "MetaTrader 5 Old",
                    "InstallLocation": str(Path(directory) / "deleted"),
                    "_key": "stale",
                },
                {
                    "DisplayName": "MetaTrader 4",
                    "InstallLocation": str(executable.parent),
                },
                {"DisplayName": "Unrelated Product"},
            ]
            installations = registry_installations(entries)
            self.assertEqual(len(installations), 2)
            self.assertFalse(installations[0].stale)
            self.assertEqual(installations[0].terminal_path, executable)
            self.assertTrue(installations[1].stale)
            self.assertEqual(installations[1].registry_key, "stale")

    def test_read_uninstall_entries_reads_both_registry_views(self) -> None:
        fake = _FakeWinreg()
        with patch.dict("sys.modules", {"winreg": fake}):
            entries = read_uninstall_entries()
        self.assertEqual(len(entries), 4)
        self.assertTrue(any("view-64" in item["_key"] for item in entries))
        self.assertTrue(any("view-32" in item["_key"] for item in entries))

    def test_read_uninstall_entries_is_empty_when_registry_api_is_unavailable(self) -> None:
        original_import = builtins.__import__

        def import_without_winreg(name: str, *args: object, **kwargs: object) -> object:
            if name == "winreg":
                raise ImportError("registry unavailable")
            return original_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=import_without_winreg):
            self.assertEqual(read_uninstall_entries(), [])

    def test_program_folders_and_terminal_data_root_use_supplied_environment(self) -> None:
        folders = program_folders(
            {
                "ProgramFiles": "C:/Program Files",
                "ProgramFiles(x86)": "C:/Program Files (x86)",
                "ProgramW6432": "C:/Program Files",
                "LOCALAPPDATA": "C:/Users/Test/AppData/Local",
            }
        )
        self.assertEqual(
            folders,
            [
                Path("C:/Program Files"),
                Path("C:/Program Files (x86)"),
                Path("C:/Users/Test/AppData/Local/Programs"),
            ],
        )
        self.assertEqual(
            terminal_data_root({"APPDATA": "C:/Users/Test/AppData/Roaming"}),
            Path("C:/Users/Test/AppData/Roaming/MetaQuotes/Terminal"),
        )
        self.assertIsNone(terminal_data_root({}))

    def test_scan_folder_installs_finds_direct_and_first_level_installations(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            direct = self._install(root, "Direct")
            nested_root = root / "Programs"
            nested_root.mkdir()
            nested = self._install(nested_root, "Nested")
            missing = scan_folder_installs([root / "does-not-exist"])
            self.assertEqual(missing, [])
            found = scan_folder_installs([direct.parent, nested_root])
            self.assertEqual({item.terminal_path for item in found}, {direct, nested})
            self.assertEqual(len(scan_folder_installs([direct, direct.parent])), 1)

    def test_origin_reader_supports_utf16_utf8_and_invalid_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "origin.txt").write_text("C:/MT5", encoding="utf-16")
            self.assertEqual(read_origin(folder), "C:/MT5")
            (folder / "origin.txt").write_text("C:/MT5-UTF8", encoding="utf-8-sig")
            self.assertEqual(read_origin(folder), "C:/MT5-UTF8")
            (folder / "origin.txt").write_bytes(b"\xff\xfe\xff")
            self.assertIsNone(read_origin(folder))
            self.assertIsNone(read_origin(folder / "missing"))

    def test_scan_data_folders_filters_hash_directories_and_requires_origin(self) -> None:
        self.assertIsNotNone(DATA_HASH.fullmatch("0123456789ABCDEF0123456789ABCDEF"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            valid = root / "0123456789ABCDEF0123456789ABCDEF"
            valid.mkdir()
            (valid / "origin.txt").write_text("C:/MT5", encoding="utf-8")
            no_origin = root / "ABCDEF0123456789ABCDEF0123456789"
            no_origin.mkdir()
            (root / "not-a-hash").mkdir()
            folders = scan_data_folders(root)
            self.assertEqual(folders, [DataFolder(valid, "C:/MT5")])
            self.assertEqual(scan_data_folders(None), [])
            self.assertEqual(scan_data_folders(root / "missing"), [])

    def test_folder_size_counts_files_and_ignores_missing_or_non_directory_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "data"
            nested = folder / "nested"
            nested.mkdir(parents=True)
            (folder / "a.bin").write_bytes(b"1234")
            (nested / "b.bin").write_bytes(b"567")
            self.assertEqual(folder_size(folder), 7)
            self.assertIsNone(folder_size(None))
            self.assertIsNone(folder_size(root / "missing"))
            self.assertIsNone(folder_size(folder / "a.bin"))

    def test_select_installation_requires_one_valid_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = self._install(root, "First")
            second = self._install(root, "Second")
            items = [
                Installation(
                    name="First",
                    install_dir=first.parent,
                    terminal_path=first,
                    configured_ids=["first"],
                ),
                Installation(
                    name="Second",
                    install_dir=second.parent,
                    terminal_path=second,
                    configured_ids=["second"],
                ),
                Installation(name="Stale", install_dir=None, stale=True),
            ]
            with self.assertRaises(InstallationSelectionError) as ambiguous:
                select_installation(items)
            self.assertEqual(ambiguous.exception.key, "mt5.discovery.selection_ambiguous")
            self.assertEqual(
                select_installation(items, selected_path=first.parent).terminal_path,
                first,
            )
            self.assertEqual(
                select_installation(items, selected_id="second").terminal_path,
                second,
            )
            with self.assertRaises(InstallationSelectionError):
                select_installation(items, selected_id="missing")
            with self.assertRaises(ValueError):
                select_installation(items, selected_id=" ")

    def test_discover_merges_registry_folder_configuration_process_and_data_sources(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._install(root / "Program Files", "Broker MT5")
            app_data = root / "AppData"
            roaming = root / "Roaming"
            data_root = roaming / "MetaQuotes" / "Terminal"
            data = data_root / "0123456789ABCDEF0123456789ABCDEF"
            data.mkdir(parents=True)
            (data / "origin.txt").write_text(str(executable.parent), encoding="utf-8")
            managed_exe = self._install(app_data / "mt5", "Portable")
            stale_entry = {
                "DisplayName": "MetaTrader 5 Removed",
                "InstallLocation": str(root / "removed"),
                "_key": "stale-key",
            }
            result = discover(
                [TerminalInstance("broker", "Broker", str(executable))],
                app_data,
                registry_reader=lambda: [
                    {
                        "DisplayName": "MetaTrader 5",
                        "InstallLocation": str(executable.parent),
                        "_key": "registry-key",
                    },
                    stale_entry,
                ],
                environ={
                    "ProgramFiles": str(root / "Program Files"),
                    "APPDATA": str(roaming),
                },
                process_lister=lambda: {123: str(executable)},
                with_sizes=True,
            )
            primary = next(item for item in result if item.terminal_path == executable)
            portable = next(item for item in result if item.terminal_path == managed_exe)
            stale = next(item for item in result if item.stale)
            self.assertIn("broker", primary.configured_ids)
            self.assertEqual(primary.running_pids, [123])
            self.assertIn("registry", primary.sources)
            self.assertIn("folder", primary.sources)
            self.assertEqual(len(primary.data_folders), 1)
            self.assertGreater(primary.size, 0)
            self.assertTrue(portable.managed)
            self.assertGreater(portable.size, 0)
            self.assertEqual(stale.registry_key, "stale-key")

    def test_runtime_factory_records_discovery_and_explicit_selection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._install(root)
            installation = Installation(
                name="Configured MT5",
                install_dir=executable.parent,
                terminal_path=executable,
                configured_ids=["primary"],
            )
            supervisor = Mock(
                terminal_path=executable.resolve(),
                expected_login=None,
                expected_server="",
            )
            with patch(
                "mt5_platform.terminal.runtime.discover",
                return_value=[installation],
            ):
                runtime = TerminalRuntime.from_discovery(
                    [TerminalInstance("primary", "Primary", str(executable))],
                    root,
                    Mock(),
                    supervisor,
                    selected_id="primary",
                    monitor_enabled=False,
                )
            self.assertEqual(runtime.executable, executable.resolve())
            self.assertEqual(runtime.lifecycle.state, TerminalLifecycleState.SELECTED)
            self.assertEqual(
                runtime.lifecycle.history[0].previous,
                TerminalLifecycleState.DISCOVERED,
            )
            runtime.close()
            self.assertEqual(runtime.lifecycle.state, TerminalLifecycleState.STOPPED)

    def test_runtime_factory_preserves_portable_mode_and_checks_account_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._install(root, "Portable")
            instance = TerminalInstance(
                "portable",
                "Portable",
                str(executable),
                portable=True,
                login=123456,
                server="Broker-Demo",
            )
            installation = Installation(
                name="Portable",
                install_dir=executable.parent,
                terminal_path=executable,
                configured_ids=["portable"],
            )
            supervisor = Mock(
                terminal_path=executable.resolve(),
                expected_login=123456,
                expected_server="Broker-Demo",
            )
            with patch(
                "mt5_platform.terminal.runtime.discover",
                return_value=[installation],
            ):
                runtime = TerminalRuntime.from_discovery(
                    [instance],
                    root,
                    Mock(),
                    supervisor,
                    selected_id="portable",
                    monitor_enabled=False,
                )
            self.assertTrue(runtime.portable)
            runtime.close()

    def test_runtime_factory_rejects_multiple_configured_instances_without_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._install(root, "Shared")
            instances = [
                TerminalInstance(
                    "demo", "Demo", str(executable), login=123456, server="Broker-Demo"
                ),
                TerminalInstance(
                    "live", "Live", str(executable), login=654321, server="Broker-Live"
                ),
            ]
            installation = Installation(
                name="Shared",
                install_dir=executable.parent,
                terminal_path=executable,
                configured_ids=["demo", "live"],
            )
            supervisor = Mock(
                terminal_path=executable.resolve(),
                expected_login=123456,
                expected_server="Broker-Demo",
            )
            with (
                patch("mt5_platform.terminal.runtime.discover", return_value=[installation]),
                self.assertRaisesRegex(InstallationSelectionError, "configured_instance_ambiguous"),
            ):
                TerminalRuntime.from_discovery(
                    instances, root, Mock(), supervisor, monitor_enabled=False
                )

    def test_runtime_factory_rejects_supervisor_target_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._install(root, "Selected")
            other = self._install(root, "Other")
            installation = Installation(
                name="Selected",
                install_dir=executable.parent,
                terminal_path=executable,
            )
            with (
                patch("mt5_platform.terminal.runtime.discover", return_value=[installation]),
                self.assertRaisesRegex(InstallationSelectionError, "supervisor_path_mismatch"),
            ):
                TerminalRuntime.from_discovery(
                    [], root, Mock(), Mock(terminal_path=other), monitor_enabled=False
                )

    def test_runtime_factory_refuses_ambiguous_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = self._install(root, "First")
            second = self._install(root, "Second")
            installations = [
                Installation("First", first.parent, first),
                Installation("Second", second.parent, second),
            ]
            with (
                patch(
                    "mt5_platform.terminal.runtime.discover",
                    return_value=installations,
                ),
                self.assertRaises(InstallationSelectionError),
            ):
                TerminalRuntime.from_discovery(
                    [],
                    root,
                    Mock(),
                    Mock(),
                    monitor_enabled=False,
                )

    def test_discover_keeps_unmatched_data_folder_as_orphan(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app_data = root / "App"
            roaming = root / "Roaming"
            data = roaming / "MetaQuotes" / "Terminal" / "0123456789ABCDEF0123456789ABCDEF"
            data.mkdir(parents=True)
            (data / "origin.txt").write_text("C:/Missing/terminal64.exe", encoding="utf-8")
            result = discover(
                [],
                app_data,
                registry_reader=lambda: [],
                environ={"APPDATA": str(roaming)},
            )
            orphan = next(item for item in result if item.orphan)
            self.assertEqual(orphan.sources, {"data"})
            self.assertEqual(orphan.data_folders[0].origin, "C:/Missing/terminal64.exe")


class ExecutableVersionDiscoveryTests(unittest.TestCase):
    def test_discovery_records_executable_version_and_build_number(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "Broker" / "terminal64.exe"
            executable.parent.mkdir()
            executable.write_bytes(b"test executable")
            instance = TerminalInstance("demo", "Demo", str(executable))
            version = ExecutableVersion((5, 0, 6231, 0), (5, 0, 6231, 0), 6231)
            installations = discover(
                [instance],
                root / "AppData",
                registry_reader=lambda: [],
                environ={
                    "ProgramFiles": str(root / "Program Files"),
                    "ProgramFiles(x86)": str(root / "Program Files (x86)"),
                    "APPDATA": str(root / "Roaming"),
                },
                process_lister=lambda: {},
                version_reader=lambda _path: version,
            )
            self.assertEqual(len(installations), 1)
            self.assertEqual(installations[0].executable_version, version)
            self.assertEqual(installations[0].build_number, 6231)
            self.assertIsNone(installations[0].version_error)

    def test_discovery_keeps_installation_when_executable_version_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "Broker" / "terminal64.exe"
            executable.parent.mkdir()
            executable.write_bytes(b"test executable")
            instance = TerminalInstance("demo", "Demo", str(executable))

            def unavailable(_path: Path) -> ExecutableVersion:
                raise ExecutableVersionError("mt5.version.resource_unavailable")

            installations = discover(
                [instance],
                root / "AppData",
                registry_reader=lambda: [],
                environ={
                    "ProgramFiles": str(root / "Program Files"),
                    "ProgramFiles(x86)": str(root / "Program Files (x86)"),
                    "APPDATA": str(root / "Roaming"),
                },
                process_lister=lambda: {},
                version_reader=unavailable,
            )
            self.assertEqual(len(installations), 1)
            self.assertIsNone(installations[0].executable_version)
            self.assertIsNone(installations[0].build_number)
            self.assertEqual(
                installations[0].version_error,
                "mt5.version.resource_unavailable",
            )

    def test_runtime_factory_carries_selected_installation_build(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "Broker" / "terminal64.exe"
            executable.parent.mkdir()
            executable.write_bytes(b"test executable")
            version = ExecutableVersion((5, 0, 6231, 0), (5, 0, 6231, 0), 6231)
            installation = Installation(
                name="Broker",
                install_dir=executable.parent,
                terminal_path=executable,
                configured_ids=["demo"],
                executable_version=version,
            )
            supervisor = Mock(
                terminal_path=executable.resolve(),
                expected_login=None,
                expected_server="",
            )
            with patch("mt5_platform.terminal.runtime.discover", return_value=[installation]):
                runtime = TerminalRuntime.from_discovery(
                    [TerminalInstance("demo", "Demo", str(executable))],
                    root,
                    Mock(),
                    supervisor,
                    selected_id="demo",
                    monitor_enabled=False,
                )
            self.assertEqual(runtime.expected_build, 6231)
            runtime.close()


if __name__ == "__main__":
    unittest.main()
