# Security exception register

This register records narrow, reviewed tool-rule exceptions. An exception does
not waive the underlying security requirement.

## SEC-EXC-001 — Bandit B404 for the MT5 process launcher

- **Rule:** Bandit B404 (subprocess import).
- **Location:** `src/mt5_platform/terminal/launcher.py`, the subprocess import only.
- **Status:** Approved as a narrow tool false-positive exception.
- **Reason:** The launcher must create and retain a process handle/PID for the
  exact, canonical `terminal64.exe`. It uses `subprocess.Popen` with an argv
  sequence and explicitly sets `shell=False`; it does not invoke a shell or
  interpolate a command string.
- **Controls:** The executable path is resolved and validated before launch;
  the only caller-controlled launch mode is the boolean `portable` option,
  translated internally to the fixed `/portable` switch. The public launcher
  API accepts no arbitrary argument list, so credentials or unreviewed switches
  cannot be injected through that surface. Process identity is checked after
  launch; the B404 suppression is limited to the import line. No Bandit rule is
  globally disabled.
- **Approval:** Technical manager review, 2027-01-02.
