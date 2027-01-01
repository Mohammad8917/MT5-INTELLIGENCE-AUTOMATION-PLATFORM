# Terminal Subsystem — Requirements Traceability and Evidence Status

**Scope:** the local MT5 terminal lifecycle and read-only connection subsystem only. This register does not claim that the broader intelligence, analysis, backtesting, risk, or trading platform has been implemented.

**Reference requirement:** `docs/ENGINEERING-IMPLEMENTATION-REQUIREMENTS-NOTEBOOK.md`.

**Status vocabulary**

- **IMPLEMENTED / UNIT-TESTED:** implementation and deterministic automated tests exist.
- **PARTIAL:** some required behavior exists, but the full requirement or its evidence is incomplete.
- **NOT VERIFIED:** there is not enough repository or execution evidence to make a positive claim.
- **BLOCKED ON LIVE EVIDENCE:** code and fake-API tests exist, but acceptance requires a real Windows MT5 terminal/broker session.
- **OWNER-SETTING:** requires a GitHub or workstation setting that source code cannot prove.

A green unit-test or static-analysis job is not equivalent to live terminal/broker acceptance.

## A. Functional MT5 requirements

| ID | Requirement | Current implementation / evidence | Status |
|---|---|---|---|
| FR-01 | Discover valid MT5 installations | `terminal/discovery.py`: uninstall registry in 32/64-bit views, known program folders, configured instances, managed folder, caller-supplied search roots, data-folder association. Arbitrary full-disk discovery is intentionally not claimed. | PARTIAL |
| FR-02 | Identify executable path and terminal version | `terminal/discovery.py`, `terminal/connection.py`: executable path and official API version for the selected terminal. Version metadata for every discovered candidate is not independently collected. | PARTIAL |
| FR-03 | Identify terminal Build Number | Official API `terminal_info().build` is compared with `version()` build in `connection.py`; fake-API tests exercise matching behavior. | BLOCKED ON LIVE EVIDENCE |
| FR-04 | Identify running terminal instances | `terminal/processes.py`, `terminal/launcher.py`, process creation stamps and known-PID inspection. The monitor fails closed when the selected process identity is unverified and when a verified process has no main window. Orphan windows whose owning process is absent are not yet modeled; live Windows process enumeration still needs evidence. | PARTIAL |
| FR-05 | Select the correct MT5 instance | `select_installation()` supports explicit path or configured ID and rejects missing/ambiguous selection. Window identity also checks PID and account-title evidence. | IMPLEMENTED / UNIT-TESTED |
| FR-06 | Launch a closed terminal | `terminal/launcher.py` starts the selected executable, uses a launch lock, and verifies the launched PID/process stamp. | BLOCKED ON LIVE EVIDENCE |
| FR-07 | Activate and maximize the terminal window | `terminal/window_state.py`, `terminal/windows.py`: HWND ownership, responsiveness probe, visibility, maximize and foreground verification. | IMPLEMENTED / UNIT-TESTED |
| FR-08 | Detect minimized, hidden, not-responding, exited and unexpected-crash states | `WindowState`, `inspect_window()`, `inspect_terminal_status()` and `ConnectionMonitor`: minimized/hidden are accepted as responsive states; not-responding, missing window, unknown window state and unknown process identity fail closed; confirmed process exit enters recovery. Normal exit is not yet distinguished from crash/unexpected termination. | PARTIAL |
| FR-09 | Prevent unintended multiple instances | `terminal/single_instance.py` uses an OS-backed cross-process lock; `launcher.py` rejects ambiguous duplicate processes. A separate-process contention and forced-owner-termination test passed on Windows/Python 3.13, 3.14 and 3.15 in run `53204215108` (161 tests total). Same-path multiple-instance operation is intentionally rejected; live MT5 application-level contention remains unverified. | PARTIAL |
| FR-10 | Identify broker and server | Official API terminal company and account server/company are compared to configured expected identity. | BLOCKED ON LIVE EVIDENCE |
| FR-11 | Identify account and observable account information | `AccountIdentity` contains login, server, company, name, currency, trade mode, leverage, balances, equity, margin and trading flags. | BLOCKED ON LIVE EVIDENCE |
| FR-12 | Detect account, broker, server, profile and terminal-instance changes | `ConnectionMonitor` compares login, server and company/broker identity and degrades on account mismatch. It does not yet detect the active MT5 profile, identify the source of each change event, persist an audit event, or explicitly record session invalidation. | PARTIAL |
| FR-13 | Define terminal and connection state machines | `TerminalLifecycleStateMachine` and `ConnectionStateMachine` define guarded transitions with UTC timestamps and reasons. Histories are process-local and truncated to 256 entries; durable, tamper-resistant audit persistence and explicit transition timeout/cancellation contracts are not implemented. | PARTIAL |
| FR-14 | Recover from disconnect/crash | Bounded retry in `ConnectionSupervisor`; runtime monitor detects confirmed process exit and calls `TerminalRuntime.recover()`. Unverified process/window identity fails closed rather than triggering a speculative restart. Real process-crash/restart and broker reconnect still need live execution. | BLOCKED ON LIVE EVIDENCE |
| FR-15 | Define exact successful connection conditions | `TerminalRuntimeResult.connected` requires process creation-stamp match, terminal path/build/broker identity, expected account identity, broker connection, fresh tick, and matching responsive/visible/maximized/foreground window. | BLOCKED ON LIVE EVIDENCE |

### Functional acceptance evidence still required

1. On a Windows workstation, enumerate and compare all known MT5 installations against Registry, filesystem and configured terminal IDs.
2. Launch a closed terminal and prove its process creation stamp, executable path, version/build, selected window HWND/PID and account identity.
3. Connect to the intended broker/server/account and record the official API observations without exposing credentials.
4. Demonstrate stale tick, future-dated tick, broker disconnect, account switch, terminal process exit, and not-responding window behavior.
5. Demonstrate concurrent launch attempts and verify that no duplicate terminal is created.
6. Run a sustained observation/recovery session and retain timestamped logs and test artifacts.

## B. Engineering requirements

| ID | Notebook requirement | Current implementation / evidence | Status |
|---|---|---|---|
| ENG-01 | Complete type hints | Production `src/` is configured for Ruff annotations and strict mypy. Test files currently have annotation exemptions. | PARTIAL |
| ENG-02 | Modern Python features | Python target is `>=3.13`; code uses modern typing, `StrEnum`, slots dataclasses and standard-library TOML support. | IMPLEMENTED |
| ENG-03 | Pydantic v2 or dataclasses | Immutable/slotted dataclasses and explicit runtime invariants are used for contracts, configuration and lifecycle events. | IMPLEMENTED |
| ENG-04 | Enum / Protocol / ABC / Generic | Enums and Protocol-based window abstractions are used. ABC/Generic are not introduced where they do not provide a concrete contract benefit. | PARTIAL |
| ENG-05 | Unified error handling | Domain-specific errors and stable error keys exist; broad catches remain only around cleanup/callback boundaries. A repository-wide error taxonomy audit is outstanding. | PARTIAL |
| ENG-06 | Avoid duplication and hidden dependencies | Adapter, process, window and recovery dependencies are injected at construction boundaries. Module-level mutable registries remain in `window_identity.py` and `windows.py`; their lifecycle, ownership and replacement with explicit coordinators require a dedicated audit. | PARTIAL |
| ENG-07 | Single Responsibility Principle | Discovery, process, window, connection, state, recovery, config and runtime orchestration are separated into modules. Full file-by-file responsibility review remains. | PARTIAL |
| ENG-08 | Clean / Hexagonal / DDD / SOLID | Protocols and injected adapters support boundary isolation; a complete architecture conformance review and architecture decision record are still outstanding. | PARTIAL |
| ENG-09 | Dependency Injection / DIP | Runtime accepts window/process adapters and supervisor dependencies; monitor accepts recovery and preflight callbacks. | IMPLEMENTED / UNIT-TESTED |
| ENG-10 | Modular Monolith | The terminal subsystem is a cohesive Python package with explicit module boundaries. Whole-repository modular-monolith boundaries are not yet audited. | PARTIAL |
| ENG-11 | Explicit, testable contracts | Snapshot dataclasses validate UTC, identity, path/build and freshness invariants; state machines reject invalid transitions. | IMPLEMENTED / UNIT-TESTED |
| ENG-12 | Prevent circular imports | No complete automated import-graph/cycle report has yet been retained. | NOT VERIFIED |
| ENG-13 | uv / pyproject / lockfile | `pyproject.toml`, `uv.lock`, pinned project requirements and `uv lock --check` CI gate exist. Exact commit CI result must be checked before acceptance. | PARTIAL |
| ENG-14 | Ruff, type checking, pytest, Hypothesis, coverage, mutation, security tools | Ruff, mypy, pytest, coverage, Hypothesis, mutmut, Bandit and pip-audit are configured. Latest unit evidence is 161 Windows tests passed on Python 3.13–3.15 in run `53204215108`; the run was cancelled during Python 3.16 setup. The last completed coverage measurement was 85.16%, and no 100% coverage or final 100% mutation result is yet evidenced. | PARTIAL |
| ENG-15 | Dependency security, pre-commit and CI/CD | Pinned Node 24 GitHub Actions, Dependabot, pre-commit, Bandit, pip-audit, runtime/development SBOM export and full-history Gitleaks CLI scanning with pinned binary SHA-256 are configured. Exact-current-commit execution, manual review of the generated license inventory against an approved license policy, and branch-protection verification remain outstanding. | PARTIAL |
| ENG-16 | Strict configuration and reproducibility | Strict TOML configuration, environment overrides, local-config ignore rule and uv lockfile exist. Machine-specific values and live terminal environment still require controlled setup. | PARTIAL |

## C. Cross-cutting Notebook controls

| Area | Current evidence | Status |
|---|---|---|
| Requirements traceability | This register links functional requirements to source files and test evidence. | PARTIAL |
| Security / supply chain | Third-party provenance and Apache-2.0 notices are retained; Bandit, pip-audit, Gitleaks and runtime/development SBOM generation are configured. Exact-acceptance-commit evidence and review of the generated license inventory remain pending. | PARTIAL |
| Data/time correctness | API timestamps are converted to UTC; naive/non-UTC timestamps and materially future ticks are rejected. Broker/server clock behavior still needs live evidence. | PARTIAL |
| Resilience | Bounded retry, explicit state transitions, process preflight and runtime recovery callback exist. Live crash recovery is not proven. | PARTIAL |
| Observability | State transition history, identity-change events, logging and callbacks exist. Metrics, structured event export and long-run telemetry are not complete. | PARTIAL |
| Performance | No retained benchmark or latency budget evidence yet. | NOT VERIFIED |
| Configuration/deployment | TOML config and runtime factory exist. Installer/service deployment and workstation provisioning are not implemented. | PARTIAL |
| CI/CD and Git governance | Workflows and Dependabot exist. Main-branch protection and required-review settings must be verified in GitHub. | OWNER-SETTING |
| Documentation / technical debt | README, adoption register and traceability register exist. A complete debt inventory and final acceptance review remain. | PARTIAL |
| Operational safety | This subsystem uses the official read-only terminal API and does not implement order submission. Broader AI/trading safety controls are outside this subsystem's current scope. | PARTIAL |
| Completion | Live Windows/broker evidence and all remaining static/quality gates are still required. | NOT ACCEPTED |

## D. Explicit non-claims

- A passing fake-API test does not prove a live broker connection.
- A running process does not prove that the selected terminal is responsive or connected.
- A visible window does not prove account identity.
- Python prerelease CI does not establish production support for that prerelease or for the official MT5 package on that interpreter.
- A configured quality gate does not count as a passed gate until the exact commit's completed run is inspected.
- No branch protection, required review, or GitHub security setting is claimed unless verified in repository settings.

**Current conclusion:** the terminal subsystem has substantial implementation and deterministic test coverage, but the Notebook is **not yet 100% satisfied**. The outstanding statuses above must remain open until their stated evidence is produced.
