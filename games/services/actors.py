"""Choose which seat a player acts or views through."""

from collections.abc import Iterable

from core.models import Player
from games.models import Match, Seat


def actor_seat(match: Match, player: Player,
               seats: Iterable[Seat] | None = None) -> Seat | None:
    """Return the owned seat that is pending, active, or first in order."""
    rows = (list(seats) if seats is not None
            else list(match.seats.filter(player=player).order_by('position')))
    owned = [seat for seat in rows if seat.player_id == player.pk]
    if not owned:
        return None
    pending = set(
        match.pending_choices.filter(resolved_at__isnull=True)
        .values_list('seat_id', flat=True))
    for seat in owned:
        if seat.pk in pending:
            return seat
    if match.active_seat_id is not None:
        for seat in owned:
            if seat.pk == match.active_seat_id:
                return seat
    return owned[0]
