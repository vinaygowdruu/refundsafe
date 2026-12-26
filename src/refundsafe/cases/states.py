"""The states of a case, and the only moves it may make (design, section 3)."""

from collections.abc import Collection
from enum import StrEnum


class State(StrEnum):
    OPEN = "OPEN"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    READY = "READY"
    REVERSING = "REVERSING"
    REVERSED = "REVERSED"
    COMPENSATING = "COMPENSATING"
    MANUAL_REVIEW = "MANUAL_REVIEW"
    CLOSED = "CLOSED"
    REJECTED = "REJECTED"
    PAID_ANOTHER_WAY = "PAID_ANOTHER_WAY"


MOVES: dict[State, frozenset[State]] = {
    State.OPEN: frozenset(
        {State.READY, State.AWAITING_APPROVAL, State.REJECTED, State.MANUAL_REVIEW}
    ),
    State.AWAITING_APPROVAL: frozenset({State.READY, State.MANUAL_REVIEW}),
    State.READY: frozenset({State.REVERSING}),
    State.REVERSING: frozenset({State.REVERSED, State.MANUAL_REVIEW}),
    State.REVERSED: frozenset({State.CLOSED, State.COMPENSATING}),
    State.COMPENSATING: frozenset({State.CLOSED, State.MANUAL_REVIEW}),
    State.MANUAL_REVIEW: frozenset(
        {
            State.READY,
            State.AWAITING_APPROVAL,
            State.REVERSING,
            State.COMPENSATING,
            State.REJECTED,
            State.PAID_ANOTHER_WAY,
        }
    ),
    State.CLOSED: frozenset(),
    State.REJECTED: frozenset(),
    State.PAID_ANOTHER_WAY: frozenset(),
}


class MoveRefused(RuntimeError):
    """The design does not allow this move."""


def check_move(old: State, new: State, sent: Collection[str]) -> None:
    """Refuse a move that is not in the design. `sent` lists the movements already sent."""
    if new not in MOVES[old]:
        raise MoveRefused(f"A case cannot move from {old} to {new}")
    if old is not State.MANUAL_REVIEW:
        return
    if new in (State.READY, State.AWAITING_APPROVAL, State.REJECTED) and sent:
        raise MoveRefused(f"Money was already sent, so the case cannot move to {new}")
    if new is State.PAID_ANOTHER_WAY and not sent:
        raise MoveRefused("The bank was never asked, so the case cannot be paid another way")
    if new is State.REVERSING and set(sent) != {"REVERSAL"}:
        raise MoveRefused("Only a case whose last movement is a reversal can check it again")
    if new is State.COMPENSATING and "COMPENSATION" not in sent:
        raise MoveRefused("No compensation was sent, so there is nothing to check")
