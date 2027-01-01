"""Minimal target-domain model required by the adopted discovery component.

Adapted from the data contract used by PhaCod/ZoneTradingApp-OSS.
The original application's persistence and secret-management layer is not imported.
"""
from __future__ import annotations
from dataclasses import dataclass

TERMINAL_EXE = "terminal64.exe"

@dataclass(frozen=True, slots=True)
class TerminalInstance:
    """A configured MT5 terminal instance, identified by executable path."""
    id: str
    name: str
    terminalPath: str
    portable: bool = False
    login: int | None = None
    server: str = ""
