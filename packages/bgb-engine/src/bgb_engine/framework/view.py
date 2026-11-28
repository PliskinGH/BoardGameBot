"""Helpers to assemble the seat, counter and pending parts of a view."""

from __future__ import annotations

from collections.abc import Callable

from ..base import Context, CounterView, PendingView, SeatView


class ViewBuilder:
    """Small helpers games call while building a ``RenderModel``."""

    @staticmethod
    def seat_views(ctx: Context, *,
                   label: Callable[[Context, int], str],
                   counters: Callable[[Context, int], dict[str, int]],
                   color: Callable[[Context, int], str] | None = None
                   ) -> tuple[SeatView, ...]:
        return tuple(
            SeatView(
                position=seat.position,
                label=label(ctx, seat.position),
                is_active=seat.position == ctx.active,
                counters=counters(ctx, seat.position),
                color=color(ctx, seat.position) if color else '')
            for seat in ctx.seats)

    @staticmethod
    def counter_views(values: dict[str, dict[int, int]]) -> tuple[CounterView, ...]:
        return tuple(CounterView(key=key, label=key, values=row)
                     for key, row in values.items())

    @staticmethod
    def pending_view(ctx: Context, position: int | None) -> PendingView | None:
        if position is None:
            return None
        for choice in ctx.pending:
            if choice.seat == position:
                return PendingView(kind=choice.kind, label=choice.label,
                                   options=choice.options)
        return None

    @staticmethod
    def status(text: str) -> str:
        return text