"""Identify one MT5 main window using process and canonical executable identity."""

# Modified from PhaCod/ZoneTradingApp-OSS at commit
# 59d441aaa0df8fa883f240ef303c59a11f11f935 (Apache-2.0).
# See docs/THIRD_PARTY-CODE-ADOPTION.md for provenance and adaptation details.

from __future__ import annotations

import ctypes
import logging
import os
import re
import threading
from collections.abc import Mapping, Sequence
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from . import processes

MAIN_CLASS = "MetaQuotes::MetaTrader::5.00"


class _ProcessHandle(Protocol):
    pid: int

    def poll(self) -> int | None: ...


_launches: dict[str, _ProcessHandle] = {}
_lock = threading.Lock()
_missing: dict[str, tuple[int | None, str, tuple[tuple[int, int, str], ...]]] = {}
logger = logging.getLogger("mt5_platform.terminal.window_identity")


class WindowIdentityError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Window:
    hwnd: int
    pid: int
    visible: bool
    owned: bool
    title: str
    class_name: str


@dataclass(frozen=True, slots=True)
class Attachment:
    pid: int
    stamp: int
    hwnd: int
    login: int | None
    server: str


def _account_pattern(login: int, server: str) -> re.Pattern[str]:
    # Server names may contain word characters, dots and dashes. Everything
    # else (including the colon used by demo accounts) is a valid delimiter.
    return re.compile(
        r"^\s*" + re.escape(str(login)) + r"\s*-\s*" + re.escape(server) + r"(?![\w.-])",
        re.I,
    )


def _safe_title(title: str, login: int | None, server: str) -> bool:
    account = re.match(r"^\s*(\d+)\s*(?:-|:)", title)
    if account is None or login is None:
        return True
    return int(account[1]) == int(login) and bool(_account_pattern(login, server).search(title))


def _not_found(path: str | Path, login: int | None, server: str, mains: Sequence[Window]) -> None:
    candidates = tuple((w.hwnd, w.pid, w.title[:200]) for w in mains[:12])
    state = (login, server, candidates)
    with _lock:
        if _missing.get(_key(path)) == state:
            return
        _missing[_key(path)] = state
    logger.warning(
        "mt5.window.not_found path=%r login=%s server=%r candidates=%r",
        str(path),
        login,
        server,
        candidates,
    )


def attach_existing(
    path: str | Path,
    login: int | None,
    server: str,
    terminal_path: str | Path | None = None,
) -> Attachment | None:
    """Remember a verified existing terminal for this controller's lifetime."""
    rows = enumerate_windows()
    selected = select_windows(path, login, server, rows=rows)
    if not selected and terminal_path:
        reported = Path(terminal_path)
        if reported.name.lower() != "terminal64.exe":
            reported = reported / "terminal64.exe"
        selected = select_windows(reported, login, server, rows=rows)
    mains = [row for row in selected if not row[3]]
    if len(mains) != 1:
        return None
    hwnd, pid, _, _ = mains[0]
    stamp = processes.process_stamp(pid)
    return Attachment(pid, stamp, hwnd, login, server) if stamp is not None else None


def _key(path: str | Path) -> str:
    return processes.normalize(path)


def remember_launch(path: str | Path, process: _ProcessHandle) -> None:
    # Popen.poll verifies this process handle, so PID reuse cannot select a new app.
    with _lock:
        _launches[_key(path)] = process


def launched_pid(path: str | Path) -> int | None:
    with _lock:
        process = _launches.get(_key(path))
        if process is not None and process.poll() is None:
            return process.pid
        _launches.pop(_key(path), None)
    return None


def enumerate_windows() -> list[Window]:
    api = ctypes.WinDLL("user32", use_last_error=True)
    api.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    api.IsWindowVisible.argtypes = [wintypes.HWND]
    api.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    api.GetWindow.restype = wintypes.HWND
    api.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    api.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    result = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def collect_window(hwnd: int, _param: int) -> bool:
        pid = wintypes.DWORD()
        title, name = ctypes.create_unicode_buffer(2048), ctypes.create_unicode_buffer(256)
        api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        api.GetClassNameW(hwnd, name, len(name))
        if name.value == MAIN_CLASS:
            if pid.value != os.getpid():
                api.GetWindowTextW(hwnd, title, len(title))
            else:
                # GetWindowText sends WM_GETTEXT inside our process. A monitor
                # thread must not block waiting for Tk while Tk waits for it.
                api.SendMessageTimeoutW.argtypes = [
                    wintypes.HWND,
                    wintypes.UINT,
                    wintypes.WPARAM,
                    wintypes.LPARAM,
                    wintypes.UINT,
                    wintypes.UINT,
                    ctypes.POINTER(ctypes.c_size_t),
                ]
                message_result = ctypes.c_size_t()
                api.SendMessageTimeoutW(
                    hwnd,
                    0x000D,
                    len(title),
                    ctypes.cast(title, ctypes.c_void_p).value,
                    0x0002,
                    50,
                    ctypes.byref(message_result),
                )
        result.append(
            Window(
                int(hwnd),
                int(pid.value),
                bool(api.IsWindowVisible(hwnd)),
                bool(api.GetWindow(hwnd, 4)),
                title.value,
                name.value,
            )
        )
        return True

    failures = []

    def collect(hwnd: int, param: int) -> bool:
        try:
            return collect_window(hwnd, param)
        except Exception as error:
            failures.append(error)
            return False

    callback = callback_type(collect)
    api.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    api.EnumWindows.restype = wintypes.BOOL
    completed = api.EnumWindows(callback, 0)
    if failures:
        raise WindowIdentityError("mt5.window.unavailable") from failures[0]
    if not completed:
        raise WindowIdentityError("mt5.window.unavailable")
    return result


def _matches_expected_account(title: str, login: int | None, server: str) -> bool:
    if login is None:
        return False
    account = re.match(r"^\\s*(\\d+)\\s*(?:-|:)", title)
    if account is None or int(account[1]) != login:
        return False
    return not server or bool(_account_pattern(login, server).search(title))


def select_windows(
    path: str | Path,
    login: int | None = None,
    server: str = "",
    *,
    rows: Sequence[Window] | None = None,
    executables: Mapping[int, str] | None = None,
    pid: int | None = None,
    attachment: Attachment | None = None,
) -> list[tuple[int, int, bool, bool]]:
    """Select only a window owned by the launched PID or exact executable path.

    Account/server title evidence may disambiguate processes at that exact path;
    it can never override a conflicting executable path or launched PID.
    """
    rows = enumerate_windows() if rows is None else rows
    mains = [w for w in rows if not w.owned and w.class_name == MAIN_CLASS]
    launched = launched_pid(path) if pid is None else pid

    # A live process handle is the strongest identity. If its window is absent
    # or its title contradicts the requested account, fail closed: do not fall
    # through to another process merely because its title looks familiar.
    if launched is not None:
        selected = [
            w for w in mains if w.pid == launched and _safe_title(w.title, login, server)
        ]
        if not selected:
            _not_found(path, login, server, mains)
            return []
    elif attachment is not None:
        attachment_valid = (
            attachment.login == login
            and attachment.server == server
            and processes.process_stamp(attachment.pid) == attachment.stamp
        )
        if attachment_valid:
            selected = [
                w
                for w in mains
                if w.pid == attachment.pid
                and w.hwnd == attachment.hwnd
                and _safe_title(w.title, login, server)
            ]
            if not selected:
                _not_found(path, login, server, mains)
                return []
        else:
            selected = []
    else:
        selected = []

    if not selected and launched is None:
        executables = processes.running_executables() if executables is None else executables
        wanted = {process_id for process_id, exe in executables.items() if _key(exe) == _key(path)}
        path_matches = [w for w in mains if w.pid in wanted]
        safe_matches = [w for w in path_matches if _safe_title(w.title, login, server)]
        account_matches = [
            w for w in safe_matches if _matches_expected_account(w.title, login, server)
        ]

        # If several processes share this exact executable path, an exact
        # account/server title may select one. An unnumbered title cannot.
        if len(wanted) > 1:
            selected = account_matches if len({w.pid for w in account_matches}) == 1 else []
            if not selected and path_matches:
                raise WindowIdentityError("mt5.window.ambiguous")
        else:
            selected = safe_matches

    if len(selected) > 1:
        raise WindowIdentityError("mt5.window.ambiguous")
    if not selected:
        _not_found(path, login, server, mains)
        return []
    with _lock:
        _missing.pop(_key(path), None)
    chosen = selected[0]
    # Owned dialogs belong to the chosen PID; unrelated process windows stay out.
    return [
        (w.hwnd, w.pid, w.visible, w.owned)
        for w in rows
        if w.hwnd == chosen.hwnd or (w.pid == chosen.pid and w.owned)
    ]
