"""Windows-only MT5 main-window state inspection and activation."""

from __future__ import annotations

import ctypes
import os
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from . import processes, window_identity
from .contracts import WindowState


class WindowControlError(RuntimeError):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


@dataclass(frozen=True, slots=True)
class WindowObservation:
    hwnd: int
    pid: int
    state: WindowState
    maximized: bool
    foreground: bool = False


def _user32() -> object:
    if os.name != "nt":
        raise WindowControlError("mt5.window.unsupported")
    api = ctypes.WinDLL("user32", use_last_error=True)
    api.IsWindow.argtypes = [wintypes.HWND]
    api.IsWindow.restype = wintypes.BOOL
    api.IsWindowVisible.argtypes = [wintypes.HWND]
    api.IsWindowVisible.restype = wintypes.BOOL
    api.IsIconic.argtypes = [wintypes.HWND]
    api.IsIconic.restype = wintypes.BOOL
    api.IsZoomed.argtypes = [wintypes.HWND]
    api.IsZoomed.restype = wintypes.BOOL
    api.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    api.ShowWindowAsync.restype = wintypes.BOOL
    api.SetForegroundWindow.argtypes = [wintypes.HWND]
    api.SetForegroundWindow.restype = wintypes.BOOL
    api.GetForegroundWindow.restype = wintypes.HWND
    api.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    api.SendMessageTimeoutW.restype = wintypes.LPARAM
    return api


def _main_windows(
    path: Path,
    login: int | None = None,
    server: str = "",
    attachment: window_identity.Attachment | None = None,
) -> list[tuple[int, int]]:
    try:
        rows = window_identity.select_windows(
            path, login, server, attachment=attachment
        )
    except window_identity.WindowIdentityError as error:
        raise WindowControlError(str(error)) from error
    return [(hwnd, pid) for hwnd, pid, _visible, owned in rows if not owned]


def inspect_window(hwnd: int, pid: int, *, timeout_ms: int = 1500) -> WindowObservation:
    if timeout_ms <= 0:
        raise ValueError("timeout_ms must be positive")
    api = _user32()
    if not api.IsWindow(hwnd):
        alive = _process_alive(pid)
        state = WindowState.PROCESS_EXITED if alive is False else WindowState.UNKNOWN
        return WindowObservation(hwnd, pid, state, False, False)
    result = ctypes.c_size_t()
    # A bounded WM_NULL round-trip avoids classifying a slow but healthy window
    # as hung based only on elapsed time in the caller.
    ctypes.set_last_error(0)
    responded = api.SendMessageTimeoutW(
        hwnd, 0, 0, 0, 0x0002, timeout_ms, ctypes.byref(result)
    )
    if not responded:
        return WindowObservation(hwnd, pid, WindowState.NOT_RESPONDING, False)
    if not api.IsWindowVisible(hwnd):
        state = WindowState.HIDDEN
    elif api.IsIconic(hwnd):
        state = WindowState.MINIMIZED
    else:
        state = WindowState.VISIBLE
    return WindowObservation(
        hwnd, pid, state, bool(api.IsZoomed(hwnd)), api.GetForegroundWindow() == hwnd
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
    attachment: object | None = None,
) -> WindowObservation:
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    api = _user32()
    windows = _main_windows(Path(path).resolve(), login, server, attachment)
    if len(windows) != 1:
        raise WindowControlError(
            "mt5.window.not_found" if not windows else "mt5.window.ambiguous"
        )
    hwnd, pid = windows[0]
    current = inspect_window(hwnd, pid)
    if current.state == WindowState.NOT_RESPONDING:
        raise WindowControlError("mt5.window.not_responding")
    if current.state == WindowState.PROCESS_EXITED:
        raise WindowControlError("mt5.window.process_exited")

    # SW_RESTORE unminimizes; SW_MAXIMIZE requests maximized placement.
    # ShowWindowAsync returns the previous visibility state, not success.
    # Verify the resulting state below instead of interpreting False as failure.
    api.ShowWindowAsync(hwnd, 9)
    api.ShowWindowAsync(hwnd, 3)
    api.SetForegroundWindow(hwnd)

    deadline = monotonic() + timeout_seconds
    while monotonic() < deadline:
        observed = inspect_window(hwnd, pid)
        if observed.state == WindowState.NOT_RESPONDING:
            raise WindowControlError("mt5.window.not_responding")
        if (
            observed.maximized
            and observed.state == WindowState.VISIBLE
            and observed.foreground
        ):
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

    @property
    def crashed_or_exited(self) -> bool:
        return self.process_running is False


def _process_alive(pid: int) -> bool | None:
    """Return None when Windows denies inspection; never call that a crash."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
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


def inspect_terminal_status(
    path: Path, *, known_pids: tuple[int, ...] = ()
) -> TerminalObservation:
    executable = Path(path).expanduser().resolve()
    if os.name != "nt":
        raise WindowControlError("mt5.window.unsupported")
    target = processes.normalize(executable)
    pids = tuple(sorted(
        pid for pid, image in processes.running_executables().items()
        if processes.normalize(image) == target
    ))
    if pids:
        process_running: bool | None = True
    elif known_pids:
        statuses = tuple(_process_alive(pid) for pid in known_pids)
        process_running = (
            False if statuses and all(status is False for status in statuses)
            else True if any(status is True for status in statuses)
            else None
        )
    else:
        # Absence from a queryable process list is not proof of a crash.
        process_running = None

    try:
        windows = tuple(
            inspect_window(hwnd, pid) for hwnd, pid in _main_windows(executable)
        )
    except WindowControlError as error:
        if str(error) == "mt5.window.not_found":
            windows = ()
        else:
            raise
    return TerminalObservation(executable, pids, windows, process_running)
