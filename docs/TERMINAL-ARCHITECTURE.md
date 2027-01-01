# Terminal Subsystem Architecture

## 1. Scope and boundary

The terminal subsystem owns discovery and lifecycle of a locally installed MetaTrader 5 terminal and read-only observation of its broker/account state. It does not contain strategy execution, order submission, trade modification, portfolio allocation, or risk authorization.

The official MetaTrader5 Python package is the only broker/terminal API adapter in this subsystem. Win32 calls are used only for local process/window inspection and interaction.

## 2. Component map

```mermaid
flowchart TD
    CFG[TerminalConfig TOML + environment] --> RT[TerminalRuntime]
    DISC[Installation discovery] --> SEL[Deterministic selection]
    SEL --> RT
    RT --> LAUNCH[TerminalLauncher + LaunchLock]
    LAUNCH --> PROC[Process enumeration + creation stamp]
    RT --> WIN[TerminalWindows]
    WIN --> WIN32[Bounded Win32 window probes]
    RT --> SUP[ConnectionSupervisor]
    SUP --> SM[ConnectionStateMachine]
    SUP --> REC[Bounded ConnectionRecovery]
    SUP --> API[OfficialMetaTrader5Adapter]
    API --> MT5[Local MT5 terminal + connected broker]
    RT --> MON[ConnectionMonitor]
    MON --> PREFLIGHT[Process/window preflight]
    MON --> SUP
    MON --> RT
```

### Modules and responsibilities

| Module | Single responsibility |
|---|---|
| `config.py` | Strict TOML parsing, environment overrides and configuration validation |
| `models.py` | Typed representation of configured terminal instances |
| `discovery.py` | Registry/folder/config/data-folder discovery and deterministic installation selection |
| `processes.py` | Local process enumeration, path normalization and process creation stamps |
| `single_instance.py` | Cross-process launch lock |
| `launcher.py` | Reuse or launch one exact terminal executable and verify its PID/process stamp |
| `window_identity.py` | Associate candidate windows with process/account identity |
| `window_state.py` | Bounded Win32 inspection, responsiveness, activation and terminal status |
| `windows.py` | Stateful window controller and lifecycle cleanup |
| `contracts.py` | Typed account, terminal, freshness, connection and window contracts |
| `connection.py` | Official MetaTrader5 API adapter; no order methods |
| `state_machine.py` | Validated connection-state transitions and UTC transition history |
| `recovery.py` | Bounded retry/backoff policy |
| `supervisor.py` | Connection acceptance, state transitions and adapter lifecycle |
| `monitor.py` | Periodic preflight, account identity change detection and recovery callback |
| `lifecycle.py` | Higher-level discovery/selection/launch/window/connection runtime lifecycle |
| `runtime.py` | Composition root for launch, verification, window activation, monitor and shutdown |

## 3. Dependency direction

- Contracts and configuration do not import the runtime.
- Discovery depends on terminal models and process inspection, not on the connection supervisor.
- The official API adapter depends on the connection contracts; it does not launch windows or submit orders.
- The connection supervisor composes the adapter, connection state machine and bounded recovery policy.
- The monitor depends on the supervisor and accepts process preflight/recovery as injected callbacks.
- The runtime is the composition root. It injects `inspect_status` and `recover_connection` into the monitor, avoiding a monitor-to-runtime import and avoiding a circular dependency.
- The window controller is injected through a Protocol so orchestration tests do not need a live desktop.

## 4. Start acceptance sequence

```mermaid
sequenceDiagram
    participant Caller
    participant Runtime
    participant Launcher
    participant Process as Process inspector
    participant Supervisor
    participant API as Official MT5 API
    participant Window as Win32 window controller
    participant Monitor

    Caller->>Runtime: start()
    Runtime->>Launcher: launch(exact executable)
    Launcher->>Process: enumerate and stamp PID
    Process-->>Launcher: exact PID + creation stamp
    Launcher-->>Runtime: LaunchResult
    Runtime->>Process: verify PID creation stamp
    Runtime->>Supervisor: connect()
    Supervisor->>API: initialize(path) + terminal/account/tick snapshot
    API-->>Supervisor: terminal, build, broker, account, tick
    Supervisor-->>Runtime: accepted ConnectionSnapshot
    Runtime->>Window: identify(account) + attach + activate/maximize
    Window-->>Runtime: HWND/PID + responsive/visible/maximized/foreground
    Runtime->>Runtime: evaluate complete acceptance contract
    Runtime->>Monitor: start(preflight, recovery callback)
    Runtime-->>Caller: TerminalRuntimeResult
```

The runtime does not return a successful result unless the process stamp, terminal/account identity, broker connection, fresh tick and exact window checks all pass.

## 5. Connection state machine

The connection state machine distinguishes:

- `DISCONNECTED`: terminal/API process is not reachable.
- `TERMINAL_READY`: terminal API responds, but trade-server connection is not established.
- `BROKER_CONNECTED`: terminal reports a broker connection, account identity not yet accepted.
- `ACCOUNT_VERIFIED`: expected account identity is accepted; market-data freshness is not yet accepted.
- `CONNECTED`: all connection acceptance predicates are satisfied.
- `DEGRADED`: terminal responds but account identity or data acceptance is not satisfied.
- `RECOVERING`: bounded recovery attempt is active.
- `FAILED`: recovery failed or a non-retryable condition occurred.
- `STOPPED`: supervisor has been closed; no further observations are permitted.

Transitions are validated and retained as a bounded UTC history. A stopped state is terminal.

The higher-level `TerminalLifecycleStateMachine` separately tracks discovery, selection, launch, process verification, window readiness, connection, degradation, recovery, failure and shutdown. Keeping the two state machines separate prevents process/window lifecycle from being conflated with broker connection state.

## 6. Recovery policy

1. The monitor first checks the known process PID and creation stamp.
2. If the process is confirmed exited or the PID no longer identifies the launched process, the monitor invokes `TerminalRuntime.recover_connection`.
3. Runtime recovery reuses or launches the exact executable, rechecks process identity, reconnects through the official API, verifies account identity/freshness and reactivates the exact window.
4. A broker disconnect with a responsive terminal is handled by the bounded supervisor retry policy.
5. Account/server/broker mismatch is not silently retried into a different account.
6. Stale or future-dated ticks degrade the connection; they are not accepted as fresh.
7. A not-responding window is marked degraded and reported. The runtime does not forcibly terminate it.
8. Recovery is bounded; retryable conditions are explicit. Unknown and non-retryable failures do not become success.

## 7. Safety invariants

- No external market-data API is used by this subsystem.
- No order placement, modification or closure methods are exposed by the adapter.
- The official API must identify the expected login, server and broker/company.
- Terminal path and build must match the selected executable.
- Data freshness is separate from broker connection.
- A materially future-dated tick is invalid.
- PID reuse is rejected using process creation stamps.
- A window is never trusted from title text alone; PID ownership is checked.
- Unknown process/window states do not become positive assertions.
- A local configuration file containing account/environment identifiers is ignored by Git.
- Runtime shutdown stops the monitor and adapter; it does not silently kill the terminal process.

## 8. Observability and evidence

The subsystem retains state-transition histories and emits account-identity-change events. Logging is provided at failure and monitor boundaries. The current implementation does not yet provide a metrics backend, distributed tracing, a long-term event store, or a benchmark suite.

Unit tests use fake process/window/API boundaries. They establish deterministic contract behavior only. Live Windows MT5/broker evidence, concurrency/stability runs and owner-level GitHub settings remain separate acceptance items; see `REQUIREMENTS-TRACEABILITY.md`.
