"""An ordered track of slots with a cursor, without any game rules."""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Track:
    """Ordered slots holding optional tokens, plus a cursor and wrap count.

    ``total`` counts completed wraps so a continuous track (for example a
    score track that loops) can keep an unbounded value.
    """

    slots: tuple[str | None, ...] = ()
    cursor: int = 0
    total: int = 0

    def __post_init__(self) -> None:
        if self.cursor < 0:
            raise ValueError('A track cursor cannot be negative.')
        if self.slots and self.cursor >= len(self.slots):
            raise ValueError('A track cursor is outside the slots.')

    @property
    def position(self) -> int:
        """Return the cursor index."""
        return self.cursor

    @property
    def token(self) -> str | None:
        """Return the token at the cursor, if any."""
        if not self.slots:
            return None
        return self.slots[self.cursor]

    def at(self, index: int) -> str | None:
        """Return the token at ``index``, or ``None`` when out of range."""
        if 0 <= index < len(self.slots):
            return self.slots[index]
        return None

    def place(self, index: int, token: str | None) -> 'Track':
        """Return a copy with ``token`` placed at ``index``."""
        if not 0 <= index < len(self.slots):
            raise ValueError(f'No slot {index} on this track.')
        slots = list(self.slots)
        slots[index] = token
        return replace(self, slots=tuple(slots))

    def advance(self, steps: int = 1, *, wrap: bool = True) -> 'Track':
        """Return a copy with the cursor moved by ``steps``."""
        if not self.slots:
            return replace(self, cursor=0)
        cursor = self.cursor + steps
        total = self.total
        if wrap:
            total += cursor // len(self.slots)
            cursor %= len(self.slots)
        else:
            cursor = max(0, min(cursor, len(self.slots) - 1))
        return replace(self, cursor=cursor, total=total)

    def flip(self, first: str, second: str) -> 'Track':
        """Return a copy with the cursor token toggled between two values."""
        token = self.token
        if token == first:
            return self.place(self.cursor, second)
        if token == second:
            return self.place(self.cursor, first)
        return self

    def clear(self) -> 'Track':
        """Return a copy with every slot emptied."""
        return replace(self, slots=tuple(None for _ in self.slots))

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-serialisable form."""
        return {'slots': list(self.slots), 'cursor': self.cursor,
                'total': self.total}

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> 'Track':
        """Rebuild a track from :meth:`as_dict` output."""
        slots = data.get('slots', [])
        cursor = data.get('cursor', 0)
        total = data.get('total', 0)
        if not isinstance(slots, list) or not isinstance(cursor, int) \
                or not isinstance(total, int):
            raise ValueError('A track needs a slot list and integer cursor.')
        return cls(slots=tuple(str(item) if item is not None else None
                               for item in slots),
                   cursor=cursor, total=total)