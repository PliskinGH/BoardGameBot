"""Helpers to assemble the seat, counter and pending parts of a view."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from ..base import (CellView, Context, CounterView, GridView, PendingView,
                    SeatView, TokenView)
from ..primitives.track import Track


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

    @staticmethod
    def track_view(track: Track, labels: Sequence[str] | None = None,
                   kind: str = 'track') -> GridView:
        """Render a track as a single row of cells, marking the cursor."""
        cells = []
        for index, token in enumerate(track.slots):
            label = (labels[index] if labels is not None and index < len(labels)
                     else str(index + 1))
            cell_kind = f'{kind}-cursor' if index == track.cursor else kind
            tokens: tuple[TokenView, ...] = (
                (TokenView(node=str(index), label=token),)
                if token is not None else ())
            cells.append(CellView(column=index, row=0, label=label,
                                  kind=cell_kind, tokens=tokens))
        return GridView(columns=len(track.slots), rows=1, cells=tuple(cells))