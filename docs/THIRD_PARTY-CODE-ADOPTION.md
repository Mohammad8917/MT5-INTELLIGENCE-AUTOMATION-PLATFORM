# Third-party code adoption register

## PhaCod/ZoneTradingApp-OSS

- Repository: https://github.com/PhaCod/ZoneTradingApp-OSS
- Upstream ref inspected: `main`
- Upstream tree commit: `59d441aaa0df8fa883f240ef303c59a11f11f935`
- License: Apache License 2.0; full text retained at `third_party/licenses/ZoneTrading-Apache-2.0.txt`.
- Attribution: upstream `NOTICE` retained at `third_party/notices/ZoneTrading-NOTICE.txt`.
- Adopted source files:
  - `core/desktop/zonetrading_server/mt5/discovery.py` → `src/mt5_platform/terminal/discovery.py`
  - `core/desktop/zonetrading_server/mt5/processes.py` → `src/mt5_platform/terminal/processes.py`
  - `core/desktop/zonetrading_server/mt5/window_identity.py` → `src/mt5_platform/terminal/window_identity.py`
  - `core/desktop/zonetrading_server/mt5/terminal_windows.py` → `src/mt5_platform/terminal/windows.py`
- Upstream blob SHAs:
  - discovery.py: `837587eb0381bbec952132817fe2ada5f79e76c5`
  - processes.py: `f44e64b941bc2f251950ccbc1cbaa4e9da8ad044`
  - window_identity.py: `a2a54f8be592e09d8a126ab4821b590c09a5ab15`
  - terminal_windows.py: `16aa5fe0652dc248f3c44d31fdd980ea4714c0a6`
- Adaptations: imports were redirected into `mt5_platform.terminal`; discovery now consumes the target's minimal `TerminalInstance` model; logger namespace changed. Core process/window algorithms are adopted from upstream.
- Not imported: ZoneTrading persistence, credential storage, worker/core runtime, trading/order modules, installer/uninstaller and UI. Their internal dependencies and product scope were not accepted as a safe direct transplant.
- Adapted upstream test: `core/desktop/tests/test_window_identity.py` (upstream blob `62f0f374afdf491bc6e9cdca5346223fc3bb5a52`) → `tests/terminal/test_window_identity.py`; unrelated `algo_trading` assertions were excluded because that component is outside this adoption scope.
- Validation status: code and selected upstream tests copied/adapted and import paths redirected. Target-side tests, static checks, Windows runtime checks and live MT5/broker checks have NOT yet been run. This is an adoption stage, not a completed or accepted terminal subsystem.

## Scope status against the 15 requested requirements

| # | Requirement | Status after this adoption |
|---:|---|---|
| 1 | Discover valid MT5 installations | Partially covered: registry, Program Files, configured and portable/data-folder scans are adopted; Windows execution not yet tested. |
| 2 | Executable path and terminal version | Executable path discovery adopted; version reporting not implemented. |
| 3 | Build number | Not implemented. |
| 4 | Running instances | Process executable/PID discovery adopted. |
| 5 | Select correct instance | Window identity can match launched PID, account/server title or unambiguous executable path; end-to-end selection not tested. |
| 6 | Auto-launch when closed | Not implemented. |
| 7 | Activate and maximize | Restore/foreground operations adopted; maximize is not implemented. |
| 8 | Minimized/hidden/not responding/crash detection | Visibility primitives adopted; minimized, hung and crash classification not implemented. |
| 9 | Prevent unintended duplicate instances | Path-based PID discovery exists; launch locking/race prevention not implemented. |
| 10 | Broker and server identification | Window-title matching accepts login/server hints; authoritative broker/server identity is not implemented. |
| 11 | Account and visible account information | Not implemented. |
| 12 | Detect account/environment changes | Attachment invalidation on changed identity exists; monitored state-change reporting is not implemented. |
| 13 | Connection state machine | Not implemented. |
| 14 | Recovery and disconnection handling | Window monitor exists; terminal/broker recovery is not implemented. |
| 15 | Exact successful-connection criteria | Not implemented. |

No requirement in this table is marked complete. Opening or finding a terminal window is not treated as a successful broker connection.


## Other repositories evaluated (not copied in this commit)

| Repository | License evidence | Relevant contribution | Decision |
|---|---|---|---|
| [ariadng/metatrader-mcp-server](https://github.com/ariadng/metatrader-mcp-server) | MIT; LICENSE inspected | Python MetaTrader5 connection, terminal/account information and version/build access | Not copied yet. Its project is explicitly trading-capable, has a broad dependency set, and the inspected connection retry loop retries authorization failures. Only read-only adapter pieces may be considered after isolating the trading surface and reviewing tests. The inspected PyPI release 5.0.6231 publishes Windows wheels for CPython 3.13 and 3.14, but not 3.15 or 3.16; adopting it as a mandatory dependency would therefore fail the notebook's full interpreter matrix. See https://pypi.org/project/metatrader5/5.0.6231/. |
| [RAo797bit/mt5-multi-terminal-manager](https://github.com/RAo797bit/mt5-multi-terminal-manager) | MIT; LICENSE inspected | Multi-terminal process matching and launch polling | Not copied. The inspected manager imports project-specific Account/logger modules and relies on psutil; it does not establish broker connectivity. |
| [BigMitchGit/mt5_remote](https://github.com/BigMitchGit/mt5_remote) | MIT; LICENSE.txt inspected | Multi-terminal remote process architecture | Not copied. It introduces a remote/RPyC deployment model and pins older MT5/pywin32 dependencies; that is not justified for this local Windows terminal-management slice. |
| [AceWritesCode/fx-freeplay](https://github.com/AceWritesCode/fx-freeplay) | No license file found in the inspected repository tree | Terminal discovery | Not copied; no reuse without a verifiable license grant. |
| [arman360x/MT5-MT4-Manager](https://github.com/arman360x/MT5-MT4-Manager) | No LICENSE/ LICENSE.txt found at inspected paths | Process and terminal management | Not copied; licensing was not established. |

The MQL5 Terminal Manager articles were also used as behavioral references for the distinction between process startup and an asynchronous EA/broker handshake. They are not treated as a code license and no article code was copied.
