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


## Second implementation stage: terminal lifecycle and read-only connection

Implementation branch: `feature/mt5-terminal-lifecycle-connection-20270101`.

### Code added

- `contracts.py`: typed version, account, connection, freshness and window-state contracts.
- `version_info.py`: reads Windows PE file/product version resources; unknown or absent metadata raises a typed error rather than guessing.
- `launcher.py`: validates the exact executable, checks existing processes, serializes launch attempts, starts only the selected terminal executable and waits for process discovery.
- `single_instance.py`: cross-process byte-range lock; the lock file persists, while the OS releases ownership when the process exits.
- `window_state.py`: inspects visibility/minimized/maximized state, uses bounded window-message responsiveness checks, verifies foreground activation and maximize state, and reports process exit only when a previously observed PID can be positively checked as exited. Access-denied/ambiguous states remain unknown.
- `windows.py`: exposes the verified activate-and-maximize operation on the existing window controller.
- `connection.py`: read-only adapter over MetaQuotes' official Python API; reads terminal connectivity, account identity, version/build and optional tick freshness. It does not expose order or trade operations. Account verification requires both expected login and expected server.
- `state_machine.py`: explicit connection-state transitions with bounded transition history.
- `recovery.py`: bounded exponential-backoff retry primitive; retry eligibility is supplied by an explicit policy.
- `supervisor.py`: composes connection observation, exact account/server verification, state transitions and bounded recovery; account identity mismatch is non-retryable.
- `runtime.py`: composes launch, account verification and exact-window activation into one read-only startup sequence.
- `tests/terminal/test_lifecycle.py`: 27 unit-test cases added for launch decisions, API snapshots, identity checks, state transitions, recovery and runtime orchestration.

### Source and licensing decisions

- The discovery/process/window-identity foundation remains adopted from `PhaCod/ZoneTradingApp-OSS` under Apache-2.0, with the original license and NOTICE preserved as recorded above.
- No additional third-party source was copied in this stage. The new lifecycle orchestration and Windows PE version-resource reader are first-party implementations.
- The connection adapter follows the official MetaQuotes API contract: `initialize`, `terminal_info`, `account_info`, `version`, `last_error`, `symbol_info_tick` and `shutdown`. Official references: https://www.mql5.com/en/docs/python_metatrader5 and the individual terminal_info/account_info pages.
- The official `MetaTrader5 5.0.6231` PyPI release publishes Windows x64 wheels for CPython 3.13 and 3.14, but not 3.15 or 3.16 in the inspected release files. Therefore it is loaded lazily and is not made a mandatory dependency. This is a hard compatibility blocker for authoritative broker/account connection on Python 3.15/3.16 until MetaQuotes publishes compatible binaries or a separately validated alternative adapter is adopted. See https://pypi.org/project/metatrader5/5.0.6231/.
- MIT wrapper candidates that still depend on the official package do not remove this binary compatibility constraint; no such wrapper was copied.

### Updated status against the 15 requirements

| # | Requirement | Current implementation status | Acceptance status |
|---:|---|---|---|
| 1 | Discover all valid installations | Existing registry/folder/configured/data-folder discovery remains | Partial; source coverage and Windows runtime unverified |
| 2 | Executable path and terminal version | Executable path discovery plus PE version-resource reader and official API version reader | Code added; unverified |
| 3 | Build number | PE product/file version build extraction plus official API build field | Code added; unverified; PE metadata may be unavailable |
| 4 | Discover running instances | Existing PID/executable process enumeration | Partial; Windows runtime unverified |
| 5 | Select the correct instance | Existing PID/account/server/path window matching; ambiguity is refused | Partial; end-to-end selection unverified |
| 6 | Auto-launch closed terminal | Exact-path launcher with existing-process check and startup timeout | Code added; unverified |
| 7 | Restore, activate and maximize | Account-aware window selection, restore, maximize and foreground verification | Code added; unverified on Windows |
| 8 | Minimized/hidden/not responding/crash detection | Window state and bounded responsiveness checks; crash conclusion requires a previously known PID and positive process-exit evidence | Partial; no live failure/recovery test |
| 9 | Prevent duplicate launch | Cross-process lock plus exact-path process check and ambiguity refusal | Code added; concurrency test/runtime proof pending |
| 10 | Identify broker and server | Official terminal/account API snapshot | Code added; requires compatible MetaTrader5 binary and live terminal |
| 11 | Read account information | Read-only account identity and non-secret account metadata | Code added; live account proof pending |
| 12 | Detect account/environment changes | Expected login/server comparison on each snapshot; state machine reports mismatch | Partial; continuous polling/event delivery is not yet integrated |
| 13 | Connection state machine | Explicit disconnected/ready/verified/degraded/recovering/failed states | Code and tests added; tests not executed |
| 14 | Connection recovery | Bounded retry/backoff with explicit retry classification | Partial; not yet integrated with process-crash relaunch and long-running monitor |
| 15 | Exact successful-connection criteria | Terminal connected + account present + exact expected login/server match; tick freshness remains a separate dimension | Code added; live broker proof pending |

### Validation status — do not interpret as acceptance

- 27 unit-test methods were added, but they have **not been executed** in this environment.
- The Windows API paths, actual process launch, mutex/lock concurrency, MT5 terminal attachment, broker authentication, account identity and reconnect behavior have **not been tested live**.
- The workflow was extended to include this implementation branch. The latest checked push-commit workflow lookup returned no workflow runs; CI is therefore **not green and not verified**.
- The official MetaTrader5 package's missing CPython 3.15/3.16 wheels mean the four-version requirement is not satisfied for the broker adapter.
- Accordingly, this stage is **implementation in progress**, not accepted completion. No item above is marked fully verified.
