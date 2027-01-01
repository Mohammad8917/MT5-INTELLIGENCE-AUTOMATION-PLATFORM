"""Property-based invariants for the terminal lifecycle state machine."""

from __future__ import annotations

import unittest
from datetime import timedelta
from itertools import pairwise
from string import ascii_letters

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    invariant,
    rule,
    run_state_machine_as_test,
)

from mt5_platform.terminal.lifecycle import (
    InvalidLifecycleTransition,
    TerminalLifecycleState,
    TerminalLifecycleStateMachine,
)


class _TerminalLifecycleProperties(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.machine = TerminalLifecycleStateMachine()

    @rule(
        target_state=st.sampled_from(tuple(TerminalLifecycleState)),
        reason=st.text(alphabet=ascii_letters, min_size=1, max_size=24),
    )
    def attempt_transition(
        self, target_state: TerminalLifecycleState, reason: str
    ) -> None:
        previous_state = self.machine.state
        previous_history = self.machine.history
        try:
            observed = self.machine.transition(target_state, reason)
        except InvalidLifecycleTransition:
            assert self.machine.state is previous_state
            assert self.machine.history == previous_history
        else:
            assert observed is target_state

    @invariant()
    def history_is_contiguous_bounded_and_utc(self) -> None:
        history = self.machine.history
        assert len(history) <= 256
        assert all(item.reason.strip() for item in history)
        assert all(
            item.observed_at.utcoffset() == timedelta(0) for item in history
        )
        assert all(
            previous.current is current.previous
            for previous, current in pairwise(history)
        )
        if history:
            assert self.machine.state is history[-1].current
        else:
            assert self.machine.state is TerminalLifecycleState.SELECTED


class TestTerminalLifecycleProperties(unittest.TestCase):
    def test_generated_transition_sequences_preserve_invariants(self) -> None:
        run_state_machine_as_test(
            _TerminalLifecycleProperties,
            settings=settings(
                max_examples=50,
                stateful_step_count=50,
                deadline=None,
            ),
        )
