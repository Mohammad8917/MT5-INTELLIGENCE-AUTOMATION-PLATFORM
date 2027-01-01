"""Tests for the explicit terminal lifecycle transition contract."""

from __future__ import annotations

import unittest

from mt5_platform.terminal.lifecycle import (
    InvalidLifecycleTransition,
    TerminalLifecycleState,
    TerminalLifecycleStateMachine,
)


class TerminalLifecycleStateMachineTests(unittest.TestCase):
    def test_full_start_recovery_and_stop_sequence_is_audited(self) -> None:
        machine = TerminalLifecycleStateMachine(TerminalLifecycleState.DISCOVERED)
        sequence = (
            TerminalLifecycleState.SELECTED,
            TerminalLifecycleState.LAUNCHING,
            TerminalLifecycleState.PROCESS_STARTED,
            TerminalLifecycleState.CONNECTING,
            TerminalLifecycleState.WINDOW_READY,
            TerminalLifecycleState.CONNECTED,
            TerminalLifecycleState.DEGRADED,
            TerminalLifecycleState.RECOVERING,
            TerminalLifecycleState.PROCESS_STARTED,
            TerminalLifecycleState.CONNECTING,
            TerminalLifecycleState.WINDOW_READY,
            TerminalLifecycleState.CONNECTED,
            TerminalLifecycleState.STOPPED,
        )
        for state in sequence:
            self.assertIs(machine.transition(state, f"verified:{state.value}"), state)
        self.assertEqual(machine.state, TerminalLifecycleState.STOPPED)
        self.assertEqual(len(machine.history), len(sequence))
        self.assertEqual(machine.history[0].previous, TerminalLifecycleState.DISCOVERED)
        self.assertEqual(machine.history[-1].current, TerminalLifecycleState.STOPPED)
        self.assertTrue(
            all(item.observed_at.utcoffset().total_seconds() == 0 for item in machine.history)
        )

    def test_repeated_state_is_a_noop_and_blank_reason_is_rejected(self) -> None:
        machine = TerminalLifecycleStateMachine()
        self.assertIs(
            machine.transition(TerminalLifecycleState.SELECTED, "already selected"),
            TerminalLifecycleState.SELECTED,
        )
        self.assertEqual(machine.history, ())
        with self.assertRaises(ValueError):
            machine.transition(TerminalLifecycleState.SELECTED, " ")
        with self.assertRaises(ValueError):
            machine.transition(TerminalLifecycleState.SELECTED, None)

    def test_invalid_transition_is_rejected(self) -> None:
        machine = TerminalLifecycleStateMachine()
        with self.assertRaises(InvalidLifecycleTransition):
            machine.transition(TerminalLifecycleState.CONNECTED, "skip launch")

    def test_failure_and_stop_are_idempotent(self) -> None:
        machine = TerminalLifecycleStateMachine()
        machine.fail("launch failed")
        self.assertEqual(machine.state, TerminalLifecycleState.FAILED)
        machine.fail("repeat failure")
        machine.stop()
        machine.stop()
        machine.fail("late failure")
        self.assertEqual(machine.state, TerminalLifecycleState.STOPPED)
        self.assertEqual(
            [item.current for item in machine.history],
            [TerminalLifecycleState.FAILED, TerminalLifecycleState.STOPPED],
        )

    def test_transition_history_is_bounded(self) -> None:
        machine = TerminalLifecycleStateMachine()
        machine.transition(TerminalLifecycleState.LAUNCHING, "start")
        machine.transition(TerminalLifecycleState.PROCESS_STARTED, "pid")
        machine.transition(TerminalLifecycleState.CONNECTING, "connect")
        machine.transition(TerminalLifecycleState.WINDOW_READY, "window")
        machine.transition(TerminalLifecycleState.CONNECTED, "ready")
        for _ in range(50):
            machine.transition(TerminalLifecycleState.DEGRADED, "degraded")
            machine.transition(TerminalLifecycleState.RECOVERING, "retry")
            machine.transition(TerminalLifecycleState.PROCESS_STARTED, "process")
            machine.transition(TerminalLifecycleState.CONNECTING, "connect")
            machine.transition(TerminalLifecycleState.WINDOW_READY, "window")
            machine.transition(TerminalLifecycleState.CONNECTED, "ready")
        self.assertEqual(len(machine.history), 256)
        self.assertEqual(machine.state, TerminalLifecycleState.CONNECTED)
