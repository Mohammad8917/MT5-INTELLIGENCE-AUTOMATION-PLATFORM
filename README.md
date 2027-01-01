# MT5 Intelligence Automation Platform

This repository currently contains the **local MetaTrader 5 terminal lifecycle and read-only connection subsystem**. It is not yet the complete intelligence, strategy, backtesting, risk, or trading platform.

The subsystem discovers and selects a local MT5 installation, launches or reuses one unambiguous process, verifies the exact process instance, connects through the official MetaTrader5 Python package, verifies terminal/account identity and fresh market data, activates the matching window, and monitors the connection. It does not submit, modify, or close trading orders.

## Safety and acceptance boundary

A running `terminal64.exe` process or a visible MT5 window is **not** treated as a successful broker connection.

The runtime reports `connected=True` only when all of the following are simultaneously verified:

- The selected executable path is the expected terminal path.
- The process PID still has the same creation stamp observed at launch (protecting against PID reuse).
- The official API responds and reports a connection to the trade server.
- The observed terminal path and terminal build match the selected terminal.
- The terminal-reported broker/company matches the configured broker.
- The observed account login, server, and company match the configured identity.
- A tick for the configured freshness symbol is present and within the configured age limit; materially future-dated ticks are rejected.
- The main window belongs to the verified process, responds to a bounded Win32 probe, is visible, maximized, and foregrounded.

Identity mismatch, unknown process identity, stale/invalid market data, and an unresponsive window fail closed. The monitor automatically recovers broker disconnects and confirmed process exits; it does not silently switch to another account. It does not forcibly terminate an unresponsive terminal because doing so could discard unsaved terminal state.

## Current terminal subsystem

| Capability | Implementation |
|---|---|
| Installation discovery | Registry 32/64-bit views, known program folders, caller-supplied search roots, configured instances, managed folder |
| Deterministic selection | Exact executable path or configured installation ID; ambiguous selection is rejected |
| Process lifecycle | Single-instance lock, controlled launch, exact executable matching, process creation-stamp verification |
| Terminal identity | Official API terminal path, version/build, broker/company, connected flag |
| Account identity | Login, server, broker/company, and account snapshot |
| Data freshness | Configured symbol tick timestamp, UTC conversion, stale and future-timestamp rejection |
| Window lifecycle | HWND/PID ownership, bounded responsiveness probe, minimized/hidden/not-responding detection, verified maximize/foreground |
| Connection lifecycle | Explicit state machine with bounded recovery and transition history |
| Runtime supervision | Preflight process/window inspection, account-identity change events, runtime-level restart callback |
| Configuration | Strict TOML configuration with explicit environment-variable overrides |

The discovery search is bounded to the Windows registry, known program folders, the managed folder, configured terminal instances, and explicitly supplied search roots. It does not claim to scan every arbitrary directory on the machine.

## Configuration

Copy the example file and replace its example values:

```powershell
Copy-Item config/terminal.example.toml config/terminal.toml
```

The local `config/terminal.toml` file is ignored by Git. Do not commit local account or environment identifiers.

Environment variables can override TOML values:

- `MT5_TERMINAL_PATH`
- `MT5_EXPECTED_LOGIN`
- `MT5_EXPECTED_SERVER`
- `MT5_EXPECTED_BROKER`
- `MT5_FRESHNESS_SYMBOL`
- `MT5_MAX_TICK_AGE_SECONDS`
- `MT5_PORTABLE`
- `MT5_MONITOR_INTERVAL_SECONDS`
- `MT5_AUTO_RECOVER`

The runtime can be composed from the validated configuration:

```python
from pathlib import Path

from mt5_platform.terminal.config import TerminalConfig
from mt5_platform.terminal.runtime import TerminalRuntime

config = TerminalConfig.from_toml(Path("config/terminal.toml"))
runtime = TerminalRuntime.from_config(
    config,
    Path.home() / "AppData/Local/MT5-Intelligence-Platform/locks",
)

result = runtime.start()
try:
    if not result.connected:
        raise RuntimeError("MT5 connection acceptance was not met")
    print(runtime.inspect_status())
finally:
    runtime.close()
```

`TerminalRuntime.from_discovery(...)` is also available when the caller supplies configured terminal instances and wants discovery plus deterministic selection. If multiple valid installations remain and no selection is supplied, selection fails rather than guessing.

## Python and dependency setup

The package targets Python **3.13 or newer**. Python 3.13 is the primary development and production validation target. CI also exercises newer interpreter versions; prerelease Python results are compatibility signals, not a claim that prerelease interpreters or the MT5 binary package are production-supported.

The official `MetaTrader5` Python package is an optional Windows dependency, not a test double:

```powershell
uv sync --no-default-groups --extra mt5
```

For development and the complete quality toolchain:

```powershell
uv sync --all-groups
uv run pre-commit install
```

The MT5 optional dependency is constrained to interpreter/platform combinations for which the official package is available. The automated unit tests use a controlled fake API and do **not** prove a live broker connection.

## Local verification

```powershell
uv lock --check
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src
uv run pytest --cov=mt5_platform --cov-branch --cov-report=term-missing --cov-fail-under=100
uv run bandit -r src
uv run pip-audit
uv run pip-licenses --format=markdown --with-urls
uv run pre-commit run --all-files
uv export --frozen --no-default-groups --extra mt5 --format cyclonedx1.5 --output-file sbom-runtime.cdx.json
uv build
```

Mutation testing uses the pinned Mutmut 3.10.0 release and runs in the Windows CI job on branch pushes, pull requests, scheduled runs, and manual dispatches. This release supports Windows through `spawn` process isolation; it is slower than POSIX `fork`, but avoids claiming unsupported native Windows behavior:

```bash
uv sync --no-default-groups --group test --group mutation
uv run mutmut run
uv run mutmut results --all
```

The CI pipeline also exports runtime and development CycloneDX SBOM artifacts and runs full-history Gitleaks scanning. uv's native CycloneDX export is documented as a preview feature, so its output must be validated before being treated as a release artifact. A configured gate is not evidence of a successful run. Acceptance requires the corresponding CI job to pass on the exact commit under review.

## Engineering evidence and current limitations

- The implementation and third-party provenance are recorded in `docs/THIRD_PARTY-CODE-ADOPTION.md`.
- The authoritative requirement set is `docs/ENGINEERING-IMPLEMENTATION-REQUIREMENTS-NOTEBOOK.md`.
- Component boundaries, dependency direction and lifecycle sequencing are documented in `docs/TERMINAL-ARCHITECTURE.md`.
- The subsystem traceability and evidence status are recorded in `docs/REQUIREMENTS-TRACEABILITY.md`.
- The Windows CI tests use a fake MetaTrader5 API for deterministic unit coverage.
- A live Windows terminal/broker session, deliberate process-crash recovery, broker/account switching, and long-running stability still require execution evidence from a real MT5 installation.
- Repository branch protection and other GitHub owner-level settings are not established by source code or a green workflow and must be verified separately.

Until live integration and all requirement evidence are verified, this subsystem must be described as **implemented with outstanding acceptance evidence**, not as 100% production-complete.
