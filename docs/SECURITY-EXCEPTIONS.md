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
  arguments are passed as separate argv elements; NUL characters are rejected;
  the process identity is checked after launch; the B404 suppression is limited
  to the import line. No Bandit rule is globally disabled.
- **Separate open control:** The launch API's arbitrary argument surface must
  remain restricted to non-secret, explicitly supported MT5 switches. This
  exception does not approve passing credentials or secrets on the command line.
- **Approval:** Technical manager review, 2027-01-01.
