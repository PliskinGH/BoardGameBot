"""Prompt-first dispatch for pending choices."""

from __future__ import annotations

from typing import Any

from ..base import Action, ActionOption, Context, PendingRef, Transition
from ..primitives.handlers import HandlerRegistry
from ..primitives.pending import for_seat
from .protocols import PromptHandler


class PromptManager:
    """Resolve the pending choice waiting for a seat."""

    def __init__(self, handlers: HandlerRegistry[PromptHandler]) -> None:
        self._handlers = handlers

    def for_seat(self, ctx: Context, seat: int) -> PendingRef | None:
        return for_seat(ctx.pending, seat)

    def options(self, game: Any, ctx: Context, seat: int,
                prompt: PendingRef) -> tuple[ActionOption, ...]:
        return self._handlers.get(prompt.kind).options(game, ctx, seat, prompt)

    def apply(self, game: Any, ctx: Context, action: Action,
              prompt: PendingRef, state: dict[str, Any],
              hidden: dict[str, Any],
              private: dict[int, dict[str, Any]]) -> Transition:
        return self._handlers.get(prompt.kind).apply(
            game, ctx, action, prompt, state, hidden, private)