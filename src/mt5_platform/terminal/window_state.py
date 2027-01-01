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


def _main_windows(path: Path) -> list[tuple[int, int]]:
    try:
        rows = window_identity.select_windows(path)
    except window_identity.WindowIdentityError as error:
        raise WindowControlError(str(error)) from error
    return [(hwnd, pid) for hwnd, pid, _visible, owned in rows if not owned]


def inspect_window(hwnd: int, pid: int, *, timeout_ms: int = 1500) -> WindowObservation:
    api = _user32()
    if not api.IsWindow(hwnd):
        alive = pid in processes.running_executables()
        state = WindowState.UNKNOWN if alive else WindowState.PROCESS_EXITED
        return WindowObservation(hwnd, pid, state, False, False)
    result = ctypes.c_size_t()
    # A bounded WM_NULL round-trip avoids classifying a slow but healthy window
    # as hung based only on elapsed time in the caller.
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
) -> WindowObservation:
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    api = _user32()
    windows = _main_windows(Path(path).resolve())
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
    if not api.ShowWindowAsync(hwnd, 9):
        raise WindowControlError("mt5.window.restore_failed")
    if not api.ShowWindowAsync(hwnd, 3):
        raise WindowControlError("mt5.window.maximize_failed")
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

    @property
    def crashed_or_exited(self) -> bool:
        return not self.process_pids


def inspect_terminal_status(path: Path) -> TerminalObservation:
    executable = Path(path).expanduser().resolve()
    if os.name != "nt":
        raise WindowControlError("mt5.window.unsupported")
    target = processes.normalize(executable)
    pids = tuple(sorted(
        pid for pid, image in processes.running_executables().items()
        if processes.normalize(image) == target
    ))
    windows = tuple(inspect_window(hwnd, pid) for hwnd, pid in _main_windows(executable))
    return TerminalObservation(executable, pids, windows)
