"""Reaction windows and dispatch for data-driven games."""

from __future__ import annotations

from typing import Any

from ..base import Context
from ..primitives.handlers import HandlerRegistry
from .constants import (HAND_KEY, HANDLER_KEY, KIND_KEY, REACTION_KEY,
                        REACTIONS_KEY)
from .protocols import ReactionHandler, ReactionOutcome, ReactionWindow


class ReactionEngine:
    """Find and run the reactions a card offers for an event."""

    def __init__(self, handlers: HandlerRegistry[ReactionHandler]) -> None:
        self._handlers = handlers

    def reactions(self, card: dict[str, Any]) -> tuple[dict[str, Any], ...]:
        """Return a card's reactions, normalising the single ``reaction`` form."""
        reactions = tuple(card.get(REACTIONS_KEY) or ())
        if not reactions and card.get(REACTION_KEY):
            reactions = (card[REACTION_KEY],)
        normalized: list[dict[str, Any]] = []
        for reaction in reactions:
            item = dict(reaction)
            if not item.get(HANDLER_KEY):
                item[HANDLER_KEY] = item.get(KIND_KEY, '')
            normalized.append(item)
        return tuple(normalized)

    def handler(self, reaction: dict[str, Any]) -> ReactionHandler:
        return self._handlers.get(str(reaction.get(HANDLER_KEY)))

    def window(self, event: str, game: Any, ctx: Context, seat: int,
               card: dict[str, Any], reaction: dict[str, Any],
               state: dict[str, Any], hidden: dict[str, Any],
               private: dict[int, dict[str, Any]],
               payload: dict[str, Any] | None = None) -> ReactionWindow:
        return ReactionWindow(
            event=event, game=game, ctx=ctx, seat=seat, card=card,
            reaction=reaction, state=state, hidden=hidden, private=private,
            payload=payload or {})

    def is_legal(self, window: ReactionWindow) -> bool:
        return self.handler(window.reaction).legal(window)

    def handle(self, window: ReactionWindow) -> ReactionOutcome | None:
        return self.handler(window.reaction).handle(window)

    def candidates(self, game: Any, ctx: Context, seat: int, event: str,
                   state: dict[str, Any], hidden: dict[str, Any],
                   private: dict[int, dict[str, Any]],
                   payload: dict[str, Any] | None = None
                   ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """Return every card and reaction in ``seat``'s hand legal for ``event``."""
        found: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for card in private.get(seat, {}).get(HAND_KEY, []):
            for reaction in self.reactions(card):
                window = self.window(event, game, ctx, seat, card, reaction,
                                     state, hidden, private, payload)
                if self.is_legal(window):
                    found.append((card, reaction))
        return found