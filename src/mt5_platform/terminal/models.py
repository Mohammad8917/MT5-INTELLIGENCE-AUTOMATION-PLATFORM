"""Minimal target-domain model required by the adopted discovery component.

Adapted from the data contract used by PhaCod/ZoneTradingApp-OSS.
The original application's persistence and secret-management layer is not imported.
"""

# Modified from PhaCod/ZoneTradingApp-OSS at commit
# 59d441aaa0df8fa883f240ef303c59a11f11f935 (Apache-2.0).
# See docs/THIRD_PARTY-CODE-ADOPTION.md for provenance and adaptation details.

from __future__ import annotations

from dataclasses import dataclass

TERMINAL_EXE = "terminal64.exe"


@dataclass(frozen=True, slots=True)
class TerminalInstance:
    """A configured MT5 terminal instance, identified by executable path."""

    id: str
    name: str
    terminal_path: str
    portable: bool = False
    login: int | None = None
    server: str = ""

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.name.strip() or not self.terminal_path.strip():
            raise ValueError("terminal instance id, name, and path are required")
        if self.login is not None and self.login <= 0:
            raise ValueError("terminal instance login must be positive")
        if self.login is not None and not self.server.strip():
            raise ValueError("terminal instance server is required when login is set")
