# MT5 Intelligence Automation Platform

## Current implementation scope

The code currently present in this repository implements an **MT5 terminal-management and read-only connection subsystem**. It is not yet the complete intelligence, analysis, or automation platform.

Implemented source areas:
- Discovery of configured and common local MetaTrader 5 installations.
- Process and window identity matching, with ambiguity rejection.
- Guarded terminal launch and cross-process launch locking.
- Window-state inspection, activation, restore, and maximize verification.
- Read-only connection inspection through the official MetaTrader5 Python API.
- Account/server identity checks, connection state tracking, and bounded reconnect primitives.
- Unit tests for lifecycle, connection contracts, and window identity.

## Explicitly not implemented in this branch

This branch does not yet implement the wider product capabilities such as AI/multi-agent analysis, ICT/SMC analysis, strategy research, backtesting, independent risk evaluation, or any trade execution workflow. Their presence in the product vision must not be interpreted as implemented code.

The terminal adapter exposes no order submission, position modification, or trade execution operations. A verified terminal/account connection is not permission to trade.

## Runtime and compatibility

- Target Python: `>=3.13`.
- Windows is the current runtime target for terminal process and window control.
- CI tests Python 3.13, 3.14, 3.15, and the Python 3.16 prerelease separately. A prerelease CI pass is compatibility evidence only, not a production-support claim.
- The official MetaTrader5 Python package is an optional integration dependency. Release `5.0.6231` provides Windows wheels for CPython 3.13 and 3.14; compatible official wheels for 3.15 and 3.16 were not present in the inspected release. On those versions, live official-API connection remains unverified.

## Development

Install the pinned development environment:

```powershell
uv sync --all-groups
```

Install the optional official MetaTrader5 integration on supported Python versions:

```powershell
uv sync --all-groups --extra mt5
```

Run the existing unit tests:

```powershell
uv run pytest
```

Run lint, formatting, and type checks:

```powershell
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src
```

## Acceptance status

**The terminal subsystem is not yet accepted as complete.** The current CI unit suite uses a fake MetaTrader5 API for deterministic contract tests. It does not replace Windows integration tests with real MT5 installations, live broker/account verification, multi-instance tests, or live recovery tests.

The authoritative implementation requirements and acceptance rules are in [the engineering requirements notebook](docs/ENGINEERING-IMPLEMENTATION-REQUIREMENTS-NOTEBOOK.md). Third-party source provenance and rejected candidates are recorded in [the adoption register](docs/THIRD_PARTY-CODE-ADOPTION.md).
