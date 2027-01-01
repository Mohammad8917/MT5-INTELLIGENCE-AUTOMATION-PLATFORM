"""Tests for the Windows PE version-resource reader."""

import ctypes
import tempfile
import unittest
from pathlib import Path
from typing import Any, cast
from unittest.mock import Mock, patch

from mt5_platform.terminal import version_info


class ExecutableVersionReaderTests(unittest.TestCase):
    def _executable(self, directory: str) -> Path:
        executable = Path(directory) / "terminal64.exe"
        executable.write_bytes(b"not a real PE file")
        return executable

    def _version_api(
        self,
        info: version_info._FixedFileInfo | None = None,
        *,
        size: int = 64,
        read_success: bool = True,
        query_success: bool = True,
        pointer_valid: bool = True,
        query_length: int | None = None,
    ) -> Mock:
        api = Mock()
        api.GetFileVersionInfoSizeW.return_value = size
        api.GetFileVersionInfoW.return_value = read_success

        def query_value(
            _buffer: object,
            _sub_block: str,
            value_pointer: object,
            length_pointer: object,
        ) -> bool:
            if not query_success:
                return False
            cast(Any, value_pointer)._obj.value = (
                ctypes.addressof(info) if pointer_valid and info is not None else 0
            )
            cast(Any, length_pointer)._obj.value = (
                query_length
                if query_length is not None
                else ctypes.sizeof(info)
                if info is not None
                else 0
            )
            return True

        api.VerQueryValueW.side_effect = query_value
        return api

    def _valid_info(
        self,
        *,
        signature: int = 0xFEEF04BD,
        file_build: int = 6231,
        product_build: int = 6231,
    ) -> version_info._FixedFileInfo:
        info = version_info._FixedFileInfo()
        info.dwSignature = signature
        info.dwFileVersionMS = 5 << 16
        info.dwFileVersionLS = file_build << 16
        info.dwProductVersionMS = 5 << 16
        info.dwProductVersionLS = product_build << 16
        return info

    def test_reads_file_and_product_versions_and_build(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            info = self._valid_info()
            api = self._version_api(info)
            with (
                patch.object(version_info.os, "name", "nt"),
                patch.object(version_info.ctypes, "WinDLL", return_value=api),
            ):
                result = version_info.read_executable_version(executable)
        self.assertEqual(result.file_version, (5, 0, 6231, 0))
        self.assertEqual(result.product_version, (5, 0, 6231, 0))
        self.assertEqual(result.build, 6231)

    def test_uses_file_build_when_product_build_is_zero(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = self._version_api(self._valid_info(file_build=6231, product_build=0))
            with (
                patch.object(version_info.os, "name", "nt"),
                patch.object(version_info.ctypes, "WinDLL", return_value=api),
            ):
                result = version_info.read_executable_version(executable)
        self.assertEqual(result.build, 6231)

    def test_reports_unsupported_platform(self) -> None:
        with (
            patch.object(version_info.os, "name", "posix"),
            self.assertRaisesRegex(
                version_info.ExecutableVersionError, "unsupported_platform"
            ),
        ):
            version_info.read_executable_version(Path("terminal64.exe"))

    def test_rejects_missing_or_wrong_executable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            wrong = Path(directory) / "not-terminal.exe"
            wrong.write_bytes(b"file")
            with patch.object(version_info.os, "name", "nt"):
                with self.assertRaisesRegex(
                    version_info.ExecutableVersionError, "invalid_executable"
                ):
                    version_info.read_executable_version(wrong)
                with self.assertRaisesRegex(
                    version_info.ExecutableVersionError, "invalid_executable"
                ):
                    version_info.read_executable_version(Path(directory) / "terminal64.exe")

    def test_reports_missing_version_resource(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = self._version_api(size=0)
            with (
                patch.object(version_info.os, "name", "nt"),
                patch.object(version_info.ctypes, "WinDLL", return_value=api),
                self.assertRaisesRegex(
                    version_info.ExecutableVersionError, "resource_unavailable"
                ),
            ):
                version_info.read_executable_version(executable)

    def test_reports_version_resource_read_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = self._version_api(read_success=False)
            with (
                patch.object(version_info.os, "name", "nt"),
                patch.object(version_info.ctypes, "WinDLL", return_value=api),
                self.assertRaisesRegex(
                    version_info.ExecutableVersionError, "read_failed"
                ),
            ):
                version_info.read_executable_version(executable)

    def test_reports_unavailable_fixed_info(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = self._version_api(query_success=False)
            with (
                patch.object(version_info.os, "name", "nt"),
                patch.object(version_info.ctypes, "WinDLL", return_value=api),
                self.assertRaisesRegex(
                    version_info.ExecutableVersionError, "fixed_info_unavailable"
                ),
            ):
                version_info.read_executable_version(executable)

    def test_reports_invalid_fixed_info_pointer_or_length(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            for api in (
                self._version_api(pointer_valid=False),
                self._version_api(self._valid_info(), query_length=1),
            ):
                with (
                    patch.object(version_info.os, "name", "nt"),
                    patch.object(version_info.ctypes, "WinDLL", return_value=api),
                    self.assertRaisesRegex(
                        version_info.ExecutableVersionError, "fixed_info_invalid"
                    ),
                ):
                    version_info.read_executable_version(executable)

    def test_reports_invalid_fixed_info_signature(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = self._executable(directory)
            api = self._version_api(self._valid_info(signature=0))
            with (
                patch.object(version_info.os, "name", "nt"),
                patch.object(version_info.ctypes, "WinDLL", return_value=api),
                self.assertRaisesRegex(
                    version_info.ExecutableVersionError, "signature_invalid"
                ),
            ):
                version_info.read_executable_version(executable)


if __name__ == "__main__":
    unittest.main()
