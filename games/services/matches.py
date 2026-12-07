"""Create tables, seat players, and start or close a match."""

import secrets
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from core.models import Guild, Player
from bgb_engine.base import OutboxItem
from bgb_engine.framework.constants import MATCH_OVER_OUTBOX
from games.models import (Action, ActionSnapshot, Match, MatchStatus, Seat,
                          UndoPolicy)
from . import notifier
from ..constants import MATCH_NAME_MAX_LENGTH, MATCH_SEED_BITS

from .contexts import (context_for, definition_for, definition_for_slug,
                       seat_refs)
from .errors import (AlreadySeated, MatchClosed, MatchFull, NotASeat,
                     ReplayReadOnly, SandboxUnavailable, SeatsOpen,
                     ThreadOccupied, UnknownGame)
from .outbox import MATCH_STARTED, enqueue
from .permissions import require_admin, require_host
from .snapshots import capture


def _require_mutable(match: Match) -> None:
    """Refuse replay and sandbox rows for lifecycle and seating writes."""
    if match.is_replay:
        raise ReplayReadOnly('This is a read-only replay.')
    if match.is_sandbox:
        raise SandboxUnavailable(
            'A sandbox only accepts moves, undo, redo and rewind.')


@transaction.atomic
def create_match(*, guild: Guild, channel_id: int, slug: str, player: Player,
                 ping_role_id: int | None = None,
                 name: str = '', seat_name: str = '',
                 options: dict[str, Any] | None = None,
                 seats: int | None = None,
                 undo_policy: str = UndoPolicy.SAFE,
                 turn_pings: bool = True,
                 seed: int | None = None) -> Match:
    """Create a table, deal it, and seat its host at position 0."""
    definition = definition_for_slug(slug)
    if undo_policy not in UndoPolicy.values:
        raise ValueError(f'Unknown undo policy {undo_policy!r}.')
    name = name.strip()
    if len(name) > MATCH_NAME_MAX_LENGTH:
        raise ValueError(
            f'The match name must be {MATCH_NAME_MAX_LENGTH} '
            'characters or fewer.')

    count = definition.min_players if seats is None else seats
    if not definition.min_players <= count <= definition.max_players:
        raise ValueError(f'{definition.name} seats {definition.min_players} '
                         f'to {definition.max_players} players.')
    match = Match.objects.create(
        guild=guild, host=player, channel_id=channel_id,
        ping_role_id=ping_role_id, slug=slug, name=name,
        options=dict(options or {}),
        seed=(secrets.randbits(MATCH_SEED_BITS)
              if seed is None else seed),
        undo_policy=undo_policy, turn_pings=turn_pings,
        status=MatchStatus.SETUP,
        rules_version=definition.version,
        phase=definition.initial_phase())
    Seat.objects.bulk_create([
        Seat(match=match, position=index,
             player=player if index == 0 else None,
             display_name=seat_name.strip() if index == 0 else '')
        for index in range(count)])
    rows = list(match.seats.select_related('player').order_by('position'))
    setup = definition.setup(match.options, seat_refs(rows), match.seed)
    match.state = setup.state
    match.hidden_state = setup.hidden
    for row in rows:
        row.private_state = setup.private[row.position]
        row.save(update_fields=['private_state'])
    match.save()
    enqueue(match)
    transaction.on_commit(
        lambda: notifier.game_changed(match.pk, match.version))
    return match


@transaction.atomic
def set_turn_pings(match_id: int, actor: Player, enabled: bool) -> Match:
    """Turn the per-turn pings of a match on or off; hosts and managers only."""
    match = Match.objects.select_for_update().get(pk=match_id)
    _require_mutable(match)
    require_host(match, actor)
    if match.status == MatchStatus.FINISHED:
        raise MatchClosed('This match is not open for that.')
    match.turn_pings = bool(enabled)
    match.save(update_fields=['turn_pings'])
    return match


@transaction.atomic
def attach_thread(match_id: int, thread_id: int) -> Match:
    """Attach one Discord thread to a match, once."""
    match = Match.objects.select_for_update().get(pk=match_id)
    _require_mutable(match)
    if match.thread_id == thread_id:
        return match
    if match.thread_id is not None:
        raise ThreadOccupied()
    if Match.objects.filter(
            Q(thread_id=thread_id) | Q(channel_id=thread_id)).exclude(
                pk=match.pk).exists():
        raise ThreadOccupied()
    try:
        with transaction.atomic():
            match.thread_id = thread_id
            match.thread_missing = False
            match.save(update_fields=['thread_id', 'thread_missing'])
    except IntegrityError as error:
        raise ThreadOccupied() from error
    return match


@transaction.atomic
def remember_seat_name(match_id: int, player: Player,
                       seat_name: str) -> Seat | None:
    """Keep the server display name of a seated player current."""
    name = seat_name.strip()
    if not name:
        return None
    match = Match.objects.select_for_update().get(pk=match_id)
    _require_mutable(match)
    seats = list(match.seats.filter(player=player).order_by('position'))
    if not seats:
        return None
    changed = [seat for seat in seats if seat.display_name != name]
    for seat in changed:
        seat.display_name = name
    if changed:
        Seat.objects.bulk_update(changed, ['display_name'])
    return seats[0]


def game_name(match: Match) -> str:
    """Return the display name of the match's game, or its slug."""
    try:
        return definition_for(match).name
    except UnknownGame:
        return match.slug


def match_title(match: Match, game_name: str) -> str:
    """Return the game and the host's name for the table."""
    if match.name:
        return f'{game_name}: {match.name} (#{match.pk})'
    return f'{game_name} #{match.pk}'




@transaction.atomic
def join_match(match_id: int, player: Player, *,
               seat_name: str = '') -> Seat:
    """Give ``player`` the first free seat."""
    match = Match.objects.select_for_update().get(pk=match_id)
    _require_mutable(match)
    if match.status != MatchStatus.SETUP:
        raise MatchClosed('This match has already started.')
    if match.seats.filter(player=player).exists():
        raise AlreadySeated('You already hold a seat.')
    seat = match.seats.filter(player__isnull=True).order_by('position').first()
    if seat is None:
        raise MatchFull('Every seat is taken.')
    seat.player = player
    seat.display_name = seat_name.strip()
    seat.save(update_fields=['player', 'display_name'])
    enqueue(match)
    transaction.on_commit(
        lambda: notifier.game_changed(match.pk, match.version))
    return seat


@transaction.atomic
def fill_match(match_id: int, actor: Player, *,
               seat_name: str = '') -> list[Seat]:
    """Fill every free seat with the caller; server managers only."""
    match = Match.objects.select_for_update().get(pk=match_id)
    _require_mutable(match)
    require_admin(match, actor)
    if match.status != MatchStatus.SETUP:
        raise MatchClosed('This match has already started.')
    seats = list(
        match.seats.filter(player__isnull=True).order_by('position'))
    if not seats:
        raise MatchFull('Every seat is taken.')
    name = seat_name.strip()
    for seat in seats:
        seat.player = actor
        seat.display_name = name
    Seat.objects.bulk_update(seats, ['player', 'display_name'])
    enqueue(match)
    transaction.on_commit(
        lambda: notifier.game_changed(match.pk, match.version))
    return seats


@transaction.atomic
def leave_match(match_id: int, player: Player) -> Seat:
    """Free the seat ``player`` holds, before the match starts."""
    match = Match.objects.select_for_update().get(pk=match_id)
    _require_mutable(match)
    if match.status != MatchStatus.SETUP:
        raise MatchClosed('This match has already started.')
    seat = match.seats.filter(player=player).first()
    if seat is None:
        raise NotASeat('You hold no seat in this match.')
    seat.player = None
    seat.display_name = ''
    seat.save(update_fields=['player', 'display_name'])
    enqueue(match)
    transaction.on_commit(
        lambda: notifier.game_changed(match.pk, match.version))
    return seat


@transaction.atomic
def start_match(match_id: int, actor: Player, *,
                seat_name: str = '') -> Match:
    """Open the match once every seat is taken."""
    match = Match.objects.select_for_update().get(pk=match_id)
    _require_mutable(match)
    require_host(match, actor)
    if match.status != MatchStatus.SETUP:
        raise MatchClosed('This match has already started.')
    rows = list(match.seats.order_by('position'))
    if not rows or any(seat.player_id is None for seat in rows):
        raise SeatsOpen('Every seat must be taken before the match starts.')
    if seat_name:
        host_seat = next((seat for seat in rows
                          if seat.player_id == actor.pk), None)
        if host_seat is not None:
            host_seat.display_name = seat_name.strip()
            host_seat.save(update_fields=['display_name'])
    match.status = MatchStatus.ACTIVE
    match.active_seat = rows[0]
    match.save(update_fields=['status', 'active_seat'])
    if match.thread_id:
        enqueue(match, [OutboxItem(kind=MATCH_STARTED, payload={})])
    else:
        enqueue(match)
    transaction.on_commit(
        lambda: notifier.game_changed(match.pk, match.version))
    return match


@transaction.atomic
def close_match(match_id: int, actor: Player) -> Match:
    """Close a match early, as a logged and undoable action."""
    match = Match.objects.select_for_update().get(pk=match_id)
    _require_mutable(match)
    require_host(match, actor)
    if match.status == MatchStatus.FINISHED:
        return match
    seats = list(match.seats.select_related('player').order_by('position'))
    before = capture(match, seats)
    match.status = MatchStatus.FINISHED
    match.finished_at = timezone.now()
    match.active_seat = None
    match.version += 1
    match.position = match.version
    match.save()
    record = Action.objects.create(
        match=match, seq=match.version, actor=actor, type='close_match',
        payload={}, result={})
    ActionSnapshot.objects.create(action=record, data=before)
    scores = definition_for(match).scores(context_for(match, seats))
    enqueue(match, [OutboxItem(kind=MATCH_OVER_OUTBOX,
                              payload={'scores': scores})])
    version = match.version
    transaction.on_commit(lambda: notifier.game_changed(match.pk, version))
    return match
