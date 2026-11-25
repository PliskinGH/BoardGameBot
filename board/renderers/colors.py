"""Resolve game colour hints to safe CSS values."""

import re

from bgb_engine.base import RenderModel

DEFAULT = {
    'blue': 'var(--bgb-seat-blue)',
    'beige': 'var(--bgb-seat-beige)',
    'orange': 'var(--bgb-seat-orange)',
    'green': 'var(--bgb-seat-green)',
    'red': 'var(--bgb-seat-red)',
    'teal': 'var(--bgb-seat-teal)',
    'purple': 'var(--bgb-seat-purple)',
    'gold': 'var(--bgb-seat-gold)',
    'gray': 'var(--bgb-seat-gray)',
}

DARK_INK = frozenset({'gold', 'orange'})

FALLBACK = (
    DEFAULT['blue'], DEFAULT['beige'], DEFAULT['green'],
    DEFAULT['red'], DEFAULT['purple'], DEFAULT['teal'],
)

HEX = re.compile(r'^#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$')


def resolve(value: str, position: int) -> str:
    """Return the CSS value for a seat colour hint."""
    key = (value or '').strip()
    if key in DEFAULT:
        return DEFAULT[key]
    if HEX.fullmatch(key):
        return key
    return FALLBACK[position % len(FALLBACK)]


def seat_colors(model: RenderModel) -> dict[int, str]:
    """Return the resolved colour for every seat."""
    return {seat.position: resolve(seat.color, seat.position)
            for seat in model.seats}


def color_for(colors: dict[int, str], owner: int | None) -> str:
    """Return the resolved colour for an owner, or empty without one."""
    if owner is None:
        return ''
    return colors.get(owner) or FALLBACK[owner % len(FALLBACK)]


def token_color(value: str, owner: int | None,
                colors: dict[int, str]) -> str:
    """Return a token's explicit colour, or its owner's colour."""
    if value:
        return resolve(value, owner or 0)
    return color_for(colors, owner)


def token_ink(value: str) -> str:
    """Return readable text ink for a token colour hint."""
    return '#212529' if (value or '').strip().lower() in DARK_INK else '#fff'


def seat_inks(model: RenderModel) -> dict[int, str]:
    """Return the token text ink for every seat."""
    return {seat.position: token_ink(seat.color) for seat in model.seats}
