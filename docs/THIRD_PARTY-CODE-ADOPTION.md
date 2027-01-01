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
- Adapted upstream tests:
  - `core/desktop/tests/test_window_identity.py` (upstream blob `62f0f374afdf491bc6e9cdca5346223fc3bb5a52`) → `tests/terminal/test_window_identity.py`; 12 of 13 upstream test cases were retained or adapted. The target deliberately reverses the upstream account-title/path-override behavior: account/server text cannot override a conflicting executable path or launched PID, as required by Notebook §9.2.5. The one AlgoTrading integration test was excluded because trading controls are outside this read-only subsystem.
  - `core/desktop/tests/test_terminal_windows.py` (upstream blob `74c926cb95e2826922942269cb0b853127fec6c6`) → `tests/terminal/test_windows.py`; ten controller/identity tests were adapted. The remaining upstream cases depend on ZoneTrading-specific UI, worker, service and configuration layers absent from this target. The native Tk/Win32 smoke test is not counted as ported; native Windows behavior remains an explicit integration-evidence requirement.
- Validation status: upstream code and selected tests are copied/adapted with provenance recorded. The latest completed Windows unit run `53204215108` passed 161 tests on Python 3.13, 3.14 and 3.15; it was cancelled during Python 3.16 setup after later commits. The current-head run is pending. Static/security/build gates have partial successful evidence, but exact-current-commit acceptance is pending. Live MT5/broker acceptance remains outstanding.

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
- `runtime.py`: composes launch, account verification and exact-window activation; tracks the launched PID, reports process status and can relaunch/reconnect during recovery.
- `monitor.py`: periodic account/server identity monitoring, state-change callbacks and bounded reconnect. The callback is injectable, but this branch does not wire it to `TerminalRuntime` by default; the default is `supervisor.recover`, which does not relaunch a crashed terminal. Full monitor-to-runtime recovery remains an open integration defect.
- `tests/terminal/test_lifecycle.py`: 33 unit-test cases added for launch decisions, API snapshots, identity checks, state transitions, monitoring, recovery and runtime orchestration.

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
| 8 | Minimized/hidden/not responding/crash detection | Window-state inspection, bounded responsiveness probe and known-PID process-exit check; runtime retains the launched PID | Code added; Windows failure-path proof pending |
| 9 | Prevent duplicate launch | Cross-process lock plus exact-path process check and ambiguity refusal | Code added; concurrency test/runtime proof pending |
| 10 | Identify broker and server | Official terminal/account API snapshot | Code added; requires compatible MetaTrader5 binary and live terminal |
| 11 | Read account information | Read-only account identity and non-secret account metadata | Code added; live account proof pending |
| 12 | Detect account/environment changes | Non-disruptive periodic snapshot monitor compares exact expected login/server and emits state changes | Code and tests added; live account-switch proof pending |
| 13 | Connection state machine | Explicit disconnected/ready/verified/degraded/recovering/failed states | Code and tests added; matrix execution reported below |
| 14 | Connection recovery | `TerminalRuntime` wires `ConnectionMonitor` to `recover_connection`, which performs launch/process revalidation, API reconnect and exact-window reactivation. Fake-API and process-preflight tests cover the path; live MT5 crash/reconnect remains unverified. | Implemented / UNIT-TESTED; live acceptance pending. |
| 15 | Exact successful-connection criteria | Terminal connected + account present + exact expected login/server match; tick freshness remains a separate dimension | Code added; live broker proof pending |

### Validation status — do not interpret as acceptance

- The latest completed unit-test evidence before the current rerun is GitHub Actions run `53204215108`: 161 tests passed on Windows/Python 3.13, 3.14 and 3.15. The run was cancelled during Python 3.16 setup after later commits; it does not establish a Python 3.16 result. The latest exact-head run is pending.
- A spawned independent-process lock-contention and forced-owner-termination test is included and passed in the three completed Python jobs. This proves the OS-backed lock behavior in CI, not coordination between two live MT5 applications.
- Quality run `53201981609` on an earlier commit proved Bandit, pip-audit, strict mypy, import-linter, SBOM export, distribution build and third-party license/NOTICE packaging. Ruff lint/format failed on two overlong test lines, and pre-commit failed on the same Ruff findings. Those lines were fixed in a later commit; exact-current-commit revalidation is pending.
- The same quality run executed 151 tests and measured 85.16% line/branch coverage. The 100% threshold remains enabled; the coverage gate therefore failed and is not accepted.
- Mutation testing is separated into its own Windows workflow. The current policy requires 100% killed mutants. A legacy run on an earlier commit remains stuck under the old concurrency group; the workflow now uses a separate concurrency group with cancellation enabled so current-head validation can proceed independently. No run under the final policy has completed yet.
- Gitleaks was changed from its commercially licensed GitHub Action to the MIT-licensed CLI v8.30.1, downloaded with SHA-256 verification. The current workflow rerun is pending.
- These CI tests use a fake MetaTrader5 API for connection-contract tests. They do not prove official MetaTrader5 package compatibility on Python 3.15/3.16, nor live broker authentication, real account-switch detection, terminal crash recovery or live reconnect.
- Accordingly, this stage is **implementation in progress**, not accepted completion. No item above is marked fully verified.


## Additional bridge candidate evaluated (not adopted)

- Repository: https://github.com/0xbarss/mt5-bridge
- Inspected upstream commit: `7d5b320614137ab6b59c5164e51b45d4493f4e0b` (v0.10.0 release preparation, 2026-12-29).
- License: MIT; inspected LICENSE blob `a3d98d374ef8f5074f8aa3bb3fac00327a3a629d`.
- Main EA blob inspected: `mql5/Experts/mt5_bridge.mq5`, blob `95feb58f3487f1e4635e8e98f2ecbeeb6affd5a3`.
- Relevance: local named-pipe EA architecture, account/terminal data modules and Python/Rust client; the Python extension uses PyO3.
- Rejection reason: the EA and protocol include order submission/modification/closing and kill-switch/trading handlers; its setup requires enabling Algo Trading and DLL imports. Transplanting the EA wholesale would violate this subsystem's read-only connection boundary and increase operational permissions. The Python binding's published classifiers list CPython 3.11–3.14; no 3.15/3.16 compatibility was verified.
- Decision: **not copied**. It remains a candidate source only for a separately reviewed, strictly read-only EA/protocol fork. No source from this repository has been added to the target branch.


## Quality-engineering and process-management sources evaluated

| Repository | Inspected ref | License | Relevant material | Decision |
|---|---|---|---|---|
| [rudikershaw/python-uv-nox-ruff-bandit-pytest](https://github.com/rudikershaw/python-uv-nox-ruff-bandit-pytest) | `1c1b678365ce134d3695f7cd4e61d7c3e09a6130` | MIT | uv project groups, Ruff, mypy, Bandit, pytest-cov, and dependency audit sessions | Selected as a configuration reference; only relevant configuration patterns are adapted, not its placeholder project. |
| [smarlhens/python-boilerplate](https://github.com/smarlhens/python-boilerplate) | `04b900bba60795387beeb03e89a1e7bfc40c005f` | MIT | Least-privilege GitHub Actions, immutable action SHAs, locked uv installation, type/lint/test gates, wheel build | Selected for CI design patterns only. Its `requires-python >=3.15` excludes this project's 3.13/3.14 target, so its project configuration is not copied wholesale. |
| [boxed/mutmut](https://github.com/boxed/mutmut) | `b533ee208f1c6e84e39f240e41c4d0d6b02ba002` (release 3.10.0) | BSD-3-Clause | Mutation testing runner and survivor re-verification | Selected as a development tool dependency; no mutmut source code is copied. CI uses `confirm_survivors = true`, runs `mutmut run` and `mutmut results --all`, and enforces a 100% killed-mutant threshold; every surviving, untested, timed-out or unclassified result blocks acceptance. Mutation runs on the terminal feature branch, PRs to main and the weekly schedule. |
| [gitleaks/gitleaks](https://github.com/gitleaks/gitleaks) | `v8.30.1` | MIT | Secret scanning across repository history | CI downloads the official Windows/Linux binary appropriate to its runner, verifies the release SHA-256 checksum, scans all fetched refs, and stores SARIF evidence. No Gitleaks source is copied; the commercially licensed `gitleaks-action` is not used. |
| [HypothesisWorks/hypothesis](https://github.com/HypothesisWorks/hypothesis) | `05b86a76d215d78de7d26491847f5f7f2a841fa2` | MPL-2.0 | Rule-based stateful property testing and invariants | Selected through the existing test dependency group; a state-machine property test exercises generated lifecycle transition sequences. No Hypothesis source code is copied. |
| [import-linter/import-linter](https://github.com/import-linter/import-linter) | `a426846de1bcbede5125f319277cbc6bbebb9c8c` | BSD-2-Clause | Static import graph analysis, acyclic-sibling and layered-architecture contracts | Selected as an architecture-only development tool; no import-linter source code is copied. Contracts are run in CI and pre-commit. |
| [giampaolo/psutil](https://github.com/giampaolo/psutil) | `6cd3813ef66d6f71b7cad24f8d2a731b5a2ee50c` | BSD-3-Clause | Process enumeration, process creation time, PID-reuse detection | Evaluated but not adopted as a dependency: the current subsystem already uses native Windows process APIs and process creation stamps; replacing them without demonstrated correctness or coverage benefit would add a dependency and duplicate the existing implementation. |
| [pywinauto/pywinauto](https://github.com/pywinauto/pywinauto) | `46b1b0ae8b6cc1a5cb066ada7f88e44677231a47` | BSD-3-Clause | Windows GUI automation and control discovery | Not adopted for this terminal-lifecycle slice. Existing MT5 window matching relies on its specific Win32 main-window class and PID/account identity; pywinauto would add a broad automation dependency without replacing that identity contract. |
| [ryankanno/cookiecutter-py](https://github.com/ryankanno/cookiecutter-py) | `4f4fcf6db8dc1a840c371813265d14d2cb0d3a93` | MIT | uv, mypy, pytest, coverage, Ruff and pre-commit template | Not adopted: its declared Python range is `>=3.11,<3.14`, incompatible with the project's Python 3.14–3.16 target range. |
| [Ranteck/PyStrict-strict-python](https://github.com/Ranteck/PyStrict-strict-python) | `develop` (inspected 2027-01-01) | No license file found in inspected root tree | Strict Ruff and basedpyright configuration | Not copied or adapted because a reusable license grant was not established. |

The process-management and GUI candidates were not adopted merely to increase dependency count. Reuse is accepted only where it improves the current subsystem without creating a second implementation of an already-covered responsibility.


## Current integration and acceptance boundary

The runtime now explicitly composes the terminal lifecycle:

- `TerminalRuntime.from_discovery()` calls discovery and requires deterministic selection by executable path or configured installation ID. Multiple valid candidates without an explicit selection are rejected.
- `TerminalRuntime.from_config()` builds the launcher, official MetaTrader5 adapter, connection state machine, bounded recovery supervisor and runtime from validated TOML settings.
- `TerminalRuntime.start()` verifies the launched process creation stamp, official terminal/account identity, fresh tick, and the selected window's PID/responsiveness/visibility/maximize/foreground state before returning a successful result.
- `TerminalRuntime` starts `ConnectionMonitor` with both `preflight=self.inspect_status` and `recovery_callback=self.recover_connection`. A confirmed process exit therefore routes through the complete runtime launch/reconnect/window-activation sequence; it is not merely a broker API reinitialization.
- The monitor detects account identity changes and reports them as events. Identity mismatch and stale/invalid data do not trigger an automatic account switch.
- A not-responding window is marked degraded and reported; the runtime does not forcibly kill the terminal.

These are code-level integration claims. They do **not** constitute live Windows MT5/broker evidence. The official MetaTrader5 API has only been exercised through a fake API in automated tests so far. Real process-crash recovery, actual broker identity, account switching, and sustained operation remain blocked on a controlled live integration run.

The rejected `0xbarss/mt5-bridge` source remains excluded: its EA/protocol surface includes order placement/modification/closure and requires additional terminal permissions that conflict with the read-only boundary of this terminal subsystem.
