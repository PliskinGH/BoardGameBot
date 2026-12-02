"""Ranking and majority helpers over one integer value per position."""

from __future__ import annotations

from collections.abc import Mapping


def ranked(values: Mapping[int, int]) -> list[int]:
    """Return positions ordered by value descending, then position ascending."""
    return sorted(values, key=lambda position: (-values[position], position))


def leaders(values: Mapping[int, int]) -> tuple[int, ...]:
    """Return every position tied for the highest value."""
    if not values:
        return ()
    best = max(values.values())
    return tuple(position for position in sorted(values)
                 if values[position] == best)


def is_strict_leader(values: Mapping[int, int], position: int) -> bool:
    """Return whether ``position`` is strictly ahead of every other position."""
    if position not in values:
        return False
    return all(values[position] > value
               for other, value in values.items() if other != position)