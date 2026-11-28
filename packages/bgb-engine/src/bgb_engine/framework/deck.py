"""A deck and hands stored in a match's hidden and private state."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

from ..primitives.rng import rng_for
from .constants import DECK_SALT, HAND_KEY, ID_KEY


@dataclass
class DeckManager:
    """Draw, discard and reshuffle one deck kept in ``hidden``."""

    hidden: dict[str, Any]
    state: dict[str, Any]
    private: dict[int, dict[str, Any]]
    deck_key: str
    discard_key: str
    seed: int
    salt: str = DECK_SALT
    count_key: str | None = None
    limit: int | None = None

    def deck(self) -> list[dict[str, Any]]:
        cards = self.hidden.get(self.deck_key)
        if cards is None:
            cards = []
            self.hidden[self.deck_key] = cards
        return cast(list[dict[str, Any]], cards)

    def count(self) -> int:
        return len(self.deck())

    def hand(self, seat: int) -> list[dict[str, Any]]:
        values = self.private.setdefault(seat, {})
        hand = values.get(HAND_KEY)
        if hand is None:
            hand = []
            values[HAND_KEY] = hand
        return cast(list[dict[str, Any]], hand)

    def reshuffle(self) -> None:
        """Move the discard pile back into the deck when the deck is empty."""
        deck = self.deck()
        if deck:
            return
        discard = self.state.get(self.discard_key)
        if not discard:
            return
        deck.extend(discard)
        self.state[self.discard_key] = []
        rng_for(self.seed + len(deck), f'{self.salt}-reshuffle').shuffle(deck)

    def take(self, seat: int, *,
             reshuffle: bool = True) -> dict[str, Any] | None:
        """Pop the next card without adding it to a hand."""
        deck = self.deck()
        if not deck and reshuffle:
            self.reshuffle()
        if not deck:
            self._sync_count()
            return None
        card = deck.pop(0)
        self._sync_count()
        return card

    def draw(self, seat: int, *, reshuffle: bool = True) -> dict[str, Any] | None:
        card = self.take(seat, reshuffle=reshuffle)
        if card is not None:
            self.hand(seat).append(card)
        return card

    def over_limit(self, seat: int) -> bool:
        if self.limit is None:
            return False
        return len(self.hand(seat)) > self.limit

    def draw_for_all(self, seats: tuple[int, ...], start: int,
                     *, reshuffle: bool = True) -> list[tuple[int, dict[str, Any]]]:
        """Draw one card for each seat, starting at ``start`` and wrapping."""
        if not seats:
            return []
        index = seats.index(start) if start in seats else 0
        ordered = seats[index:] + seats[:index]
        drawn: list[tuple[int, dict[str, Any]]] = []
        for seat in ordered:
            card = self.draw(seat, reshuffle=reshuffle)
            if card is not None:
                drawn.append((seat, card))
        return drawn

    def discard(self, seat: int, card_id: str) -> dict[str, Any] | None:
        hand = self.hand(seat)
        card = next((item for item in hand if item[ID_KEY] == card_id), None)
        if card is None:
            return None
        self.remove(seat, card_id)
        self.state.setdefault(self.discard_key, []).append(card)
        return card

    def remove(self, seat: int, card_id: str) -> dict[str, Any] | None:
        hand = self.hand(seat)
        card = next((item for item in hand if item[ID_KEY] == card_id), None)
        if card is None:
            return None
        self.private[seat][HAND_KEY] = [
            item for item in hand if item[ID_KEY] != card_id]
        return card

    def _sync_count(self) -> None:
        if self.count_key is not None:
            self.state[self.count_key] = len(self.deck())