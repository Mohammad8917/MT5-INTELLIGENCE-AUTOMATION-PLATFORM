"""Windows-only MT5 main-window state inspection and activation."""

from __future__ import annotations

import ctypes
from math import isfinite
import os
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

from . import processes, window_identity
from .contracts import WindowState


class WindowControlError(RuntimeError):
    """A failed or unverifiable Win32 window operation."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


class _Win32Function(Protocol):
    argtypes: list[object]
    restype: object

    def __call__(self, *args: object) -> int: ...


class _User32Api(Protocol):
    IsWindow: _Win32Function
    IsWindowVisible: _Win32Function
    IsIconic: _Win32Function
    IsZoomed: _Win32Function
    GetWindowThreadProcessId: _Win32Function
    ShowWindowAsync: _Win32Function
    SetForegroundWindow: _Win32Function
    GetForegroundWindow: _Win32Function
    SendMessageTimeoutW: _Win32Function


class _Kernel32Api(Protocol):
    OpenProcess: _Win32Function
    WaitForSingleObject: _Win32Function
    CloseHandle: _Win32Function


@dataclass(frozen=True, slots=True)
class WindowObservation:
    hwnd: int
    pid: int
    state: WindowState
    maximized: bool
    foreground: bool = False

    @property
    def responsive(self) -> bool:
        return self.state not in {
            WindowState.NOT_RESPONDING,
            WindowState.PROCESS_EXITED,
            WindowState.UNKNOWN,
        }


def _user32() -> _User32Api:
    if os.name != "nt":
        raise WindowControlError("mt5.window.unsupported")
    api = cast(_User32Api, ctypes.WinDLL("user32", use_last_error=True))
    api.IsWindow.argtypes = [wintypes.HWND]
    api.IsWindow.restype = wintypes.BOOL
    api.IsWindowVisible.argtypes = [wintypes.HWND]
    api.IsWindowVisible.restype = wintypes.BOOL
    api.IsIconic.argtypes = [wintypes.HWND]
    api.IsIconic.restype = wintypes.BOOL
    api.IsZoomed.argtypes = [wintypes.HWND]
    api.IsZoomed.restype = wintypes.BOOL
    api.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    api.GetWindowThreadProcessId.restype = wintypes.DWORD
    api.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    api.ShowWindowAsync.restype = wintypes.BOOL
    api.SetForegroundWindow.argtypes = [wintypes.HWND]
    api.SetForegroundWindow.restype = wintypes.BOOL
    api.GetForegroundWindow.restype = wintypes.HWND
    api.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    api.SendMessageTimeoutW.restype = wintypes.LPARAM
    return api


def _kernel32() -> _Kernel32Api:
    if os.name != "nt":
        raise WindowControlError("mt5.window.unsupported")
    api = cast(_Kernel32Api, ctypes.WinDLL("kernel32", use_last_error=True))
    api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    api.OpenProcess.restype = wintypes.HANDLE
    api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    api.WaitForSingleObject.restype = wintypes.DWORD
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.CloseHandle.restype = wintypes.BOOL
    return api


def _main_windows(
    path: Path,
    login: int | None = None,
    server: str = "",
    attachment: window_identity.Attachment | None = None,
) -> list[tuple[int, int]]:
    try:
        rows = window_identity.select_windows(path, login, server, attachment=attachment)
    except window_identity.WindowIdentityError as error:
        raise WindowControlError(str(error)) from error
    return [(hwnd, pid) for hwnd, pid, _visible, owned in rows if not owned]


def inspect_window(hwnd: int, pid: int, *, timeout_ms: int = 1500) -> WindowObservation:
    """Inspect a specific HWND, verifying owner PID and bounded responsiveness."""
    if hwnd <= 0 or pid <= 0:
        raise ValueError("hwnd and pid must be positive")
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or timeout_ms <= 0:
        raise ValueError("timeout_ms must be a positive integer")
    api = _user32()
    if not api.IsWindow(hwnd):
        alive = _process_alive(pid)
        state = WindowState.PROCESS_EXITED if alive is False else WindowState.UNKNOWN
        return WindowObservation(hwnd, pid, state, False, False)

    actual_pid = wintypes.DWORD()
    thread_id = api.GetWindowThreadProcessId(hwnd, ctypes.byref(actual_pid))
    if thread_id == 0 or actual_pid.value != pid:
        return WindowObservation(hwnd, pid, WindowState.UNKNOWN, False, False)

    result = ctypes.c_size_t()
    # WM_NULL with SMTO_ABORTIFHUNG distinguishes a timed-out window from
    # unrelated Win32 failures. A non-timeout failure is UNKNOWN, not a hang.
    ctypes.set_last_error(0)
    responded = api.SendMessageTimeoutW(hwnd, 0, 0, 0, 0x0002, timeout_ms, ctypes.byref(result))
    if not responded:
        state = (
            WindowState.NOT_RESPONDING if ctypes.get_last_error() == 1460 else WindowState.UNKNOWN
        )
        return WindowObservation(hwnd, pid, state, False, False)

    if not api.IsWindowVisible(hwnd):
        state = WindowState.HIDDEN
    elif api.IsIconic(hwnd):
        state = WindowState.MINIMIZED
    else:
        state = WindowState.VISIBLE
    return WindowObservation(
        hwnd,
        pid,
        state,
        bool(api.IsZoomed(hwnd)),
        api.GetForegroundWindow() == hwnd,
    )


def inspect_terminal(path: Path) -> list[WindowObservation]:
    if os.name != "nt":
        raise WindowControlError("mt5.window.unsupported")
    return [inspect_window(hwnd, pid) for hwnd, pid in _main_windows(path)]


def activate_and_maximize(
    path: Path,
    *,
    timeout_seconds: float = 3.0,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    login: int | None = None,
    server: str = "",
    attachment: window_identity.Attachment | None = None,
) -> WindowObservation:
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or not isfinite(timeout_seconds)
        or timeout_seconds <= 0
    ):
        raise ValueError("timeout_seconds must be finite and positive")
    api = _user32()
    windows = _main_windows(Path(path).resolve(), login, server, attachment)
    if len(windows) != 1:
        raise WindowControlError("mt5.window.not_found" if not windows else "mt5.window.ambiguous")
    hwnd, pid = windows[0]
    current = inspect_window(hwnd, pid)
    if current.state == WindowState.NOT_RESPONDING:
        raise WindowControlError("mt5.window.not_responding")
    if current.state == WindowState.PROCESS_EXITED:
        raise WindowControlError("mt5.window.process_exited")
    if current.state == WindowState.UNKNOWN:
        raise WindowControlError("mt5.window.identity_unverified")

    # ShowWindowAsync returns previous visibility, not operation success.
    # Verify the resulting state instead of interpreting False as failure.
    api.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
    api.ShowWindowAsync(hwnd, 3)  # SW_MAXIMIZE
    api.SetForegroundWindow(hwnd)

    deadline = monotonic() + timeout_seconds
    while monotonic() < deadline:
        observed = inspect_window(hwnd, pid)
        if observed.state == WindowState.NOT_RESPONDING:
            raise WindowControlError("mt5.window.not_responding")
        if observed.state == WindowState.UNKNOWN:
            raise WindowControlError("mt5.window.identity_unverified")
        if observed.maximized and observed.state == WindowState.VISIBLE and observed.foreground:
            return observed
        sleep(0.05)
    final = inspect_window(hwnd, pid)
    if not final.maximized or final.state != WindowState.VISIBLE:
        raise WindowControlError("mt5.window.maximize_unconfirmed")
    raise WindowControlError("mt5.window.activation_unconfirmed")


@dataclass(frozen=True, slots=True)
class TerminalObservation:
    executable: Path
    process_pids: tuple[int, ...]
    windows: tuple[WindowObservation, ...]
    process_running: bool | None
    process_identity_verified: bool | None = None

    @property
    def crashed_or_exited(self) -> bool:
        return self.process_running is False


def _process_alive(pid: int) -> bool | None:
    """Return None when Windows denies inspection; never call that a crash."""
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return None
    try:
        result = kernel32.WaitForSingleObject(handle, 0)
        if result == 0x00000102:  # WAIT_TIMEOUT: process is still running
            return True
        if result == 0x00000000:  # WAIT_OBJECT_0: process has exited
            return False
        return None
    finally:
        kernel32.CloseHandle(handle)


def _known_process_status(
    known_process_stamps: tuple[tuple[int, int], ...],
) -> tuple[bool | None, bool | None]:
    statuses: list[bool | None] = []
    verified = False
    for pid, expected_stamp in known_process_stamps:
        actual_stamp = processes.process_stamp(pid)
        if actual_stamp is not None:
            matches = actual_stamp == expected_stamp
            statuses.append(matches)
            verified = verified or matches
        else:
            statuses.append(_process_alive(pid))
    if any(status is True for status in statuses):
        return True, True if verified else None
    if statuses and all(status is False for status in statuses):
        return False, False
    return None, None


def inspect_terminal_status(
    path: Path,
    *,
    known_pids: tuple[int, ...] = (),
    known_process_stamps: tuple[tuple[int, int], ...] = (),
) -> TerminalObservation:
    executable = Path(path).expanduser().resolve()
    if os.name != "nt":
        raise WindowControlError("mt5.window.unsupported")

    def same_executable(image: str) -> bool:
        try:
            return os.path.samefile(image, executable)
        except (OSError, ValueError):
            return processes.normalize(image) == processes.normalize(executable)

    pids = tuple(
        sorted(
            pid for pid, image in processes.running_executables().items() if same_executable(image)
        )
    )
    if known_process_stamps:
        process_running, identity_verified = _known_process_status(known_process_stamps)
    elif known_pids:
        if any(pid in pids for pid in known_pids):
            process_running, identity_verified = True, None
        else:
            statuses = tuple(_process_alive(pid) for pid in known_pids)
            process_running = (
                False if statuses and all(status is False for status in statuses) else None
            )
            identity_verified = False if process_running is False else None
    elif pids:
        process_running, identity_verified = True, None
    else:
        # Absence from a queryable process list is not proof of a crash.
        process_running, identity_verified = None, None

    try:
        windows = tuple(inspect_window(hwnd, pid) for hwnd, pid in _main_windows(executable))
    except WindowControlError as error:
        if error.key == "mt5.window.not_found":
            windows = ()
        else:
            raise
    return TerminalObservation(
        executable,
        pids,
        windows,
        process_running,
        identity_verified,
    )
