"""Read PE version-resource metadata from a local MT5 executable on Windows."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path


class ExecutableVersionError(RuntimeError):
    """Executable version metadata could not be read or validated."""


@dataclass(frozen=True, slots=True)
class ExecutableVersion:
    file_version: tuple[int, int, int, int]
    product_version: tuple[int, int, int, int]
    build: int | None


class _FixedFileInfo(ctypes.Structure):
    _fields_ = [
        ("dwSignature", wintypes.DWORD),
        ("dwStrucVersion", wintypes.DWORD),
        ("dwFileVersionMS", wintypes.DWORD),
        ("dwFileVersionLS", wintypes.DWORD),
        ("dwProductVersionMS", wintypes.DWORD),
        ("dwProductVersionLS", wintypes.DWORD),
        ("dwFileFlagsMask", wintypes.DWORD),
        ("dwFileFlags", wintypes.DWORD),
        ("dwFileOS", wintypes.DWORD),
        ("dwFileType", wintypes.DWORD),
        ("dwFileSubtype", wintypes.DWORD),
        ("dwFileDateMS", wintypes.DWORD),
        ("dwFileDateLS", wintypes.DWORD),
    ]


def _parts(high: int, low: int) -> tuple[int, int, int, int]:
    return high >> 16, high & 0xFFFF, low >> 16, low & 0xFFFF


def read_executable_version(path: Path) -> ExecutableVersion:
    if os.name != "nt":
        raise ExecutableVersionError("mt5.version.unsupported_platform")
    executable = Path(path).expanduser().resolve()
    if not executable.is_file() or executable.name.lower() != "terminal64.exe":
        raise ExecutableVersionError("mt5.version.invalid_executable")

    version_api = ctypes.WinDLL("version", use_last_error=True)
    version_api.GetFileVersionInfoSizeW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    version_api.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    version_api.GetFileVersionInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    version_api.GetFileVersionInfoW.restype = wintypes.BOOL
    version_api.VerQueryValueW.argtypes = [
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.UINT),
    ]
    version_api.VerQueryValueW.restype = wintypes.BOOL

    ignored = wintypes.DWORD()
    size = version_api.GetFileVersionInfoSizeW(str(executable), ctypes.byref(ignored))
    if not size:
        raise ExecutableVersionError("mt5.version.resource_unavailable")
    buffer = ctypes.create_string_buffer(size)
    if not version_api.GetFileVersionInfoW(str(executable), 0, size, buffer):
        raise ExecutableVersionError("mt5.version.read_failed")

    value = ctypes.c_void_p()
    length = wintypes.UINT()
    if not version_api.VerQueryValueW(buffer, "\\", ctypes.byref(value), ctypes.byref(length)):
        raise ExecutableVersionError("mt5.version.fixed_info_unavailable")
    if not value.value or length.value < ctypes.sizeof(_FixedFileInfo):
        raise ExecutableVersionError("mt5.version.fixed_info_invalid")

    info = ctypes.cast(value, ctypes.POINTER(_FixedFileInfo)).contents
    if info.dwSignature != 0xFEEF04BD:
        raise ExecutableVersionError("mt5.version.signature_invalid")
    file_version = _parts(info.dwFileVersionMS, info.dwFileVersionLS)
    product_version = _parts(info.dwProductVersionMS, info.dwProductVersionLS)
    build = product_version[2] or file_version[2] or None
    return ExecutableVersion(file_version, product_version, build)
