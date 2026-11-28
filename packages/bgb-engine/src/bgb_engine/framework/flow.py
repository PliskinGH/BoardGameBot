"""Phase and turn flow shared by data-driven games."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..base import (LogEntry, OutboxItem, PendingSpec, SeatRef, Transition)
from ..primitives.phases import PhaseMachine
from ..primitives.turn import TurnOrder
from .constants import MATCH_OVER_OUTBOX, OVER_KEY, SCORES_KEY


@dataclass(frozen=True)
class FlowController:
    """Ordered phases and seat rotation."""

    phases: PhaseMachine
    initial_phase: str

    def first(self) -> str:
        return self.phases.first

    def next_phase(self, phase: str) -> str | None:
        return self.phases.next(phase)

    def next_seat(self, seats: tuple[SeatRef, ...], position: int) -> int:
        return TurnOrder(tuple(seat.position for seat in seats)).after(position)

    def finish(self, state: dict[str, Any], scores: list[dict[str, Any]],
               log: tuple[LogEntry, ...] = (),
               hidden: dict[str, Any] | None = None,
               private: dict[int, dict[str, Any]] | None = None,
               reveals: bool | None = None) -> Transition:
        """Return the terminal transition with a ``match_over`` outbox item."""
        state[OVER_KEY] = True
        return Transition(
            state=state, hidden=hidden or {}, private=private or {},
            active=None, phase=self.phases.last, over=True, log=log,
            reveals=reveals,
            outbox=(OutboxItem(kind=MATCH_OVER_OUTBOX,
                               payload={SCORES_KEY: scores}),))

    def transition(self, state: dict[str, Any], *, phase: str | None = None,
                   active: int | None = None,
                   log: tuple[LogEntry, ...] = (),
                   pending: tuple[PendingSpec, ...] = (),
                   hidden: dict[str, Any] | None = None,
                   private: dict[int, dict[str, Any]] | None = None,
                   over: bool = False,
                   outbox: tuple[OutboxItem, ...] = (),
                   reveals: bool | None = None) -> Transition:
        return Transition(
            state=state, hidden=hidden or {}, private=private or {},
            pending=pending, log=log, outbox=outbox, active=active,
            phase=phase, over=over, reveals=reveals)