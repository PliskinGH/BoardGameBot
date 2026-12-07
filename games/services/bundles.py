"""Move a whole match between hosts as a self-contained JSON bundle."""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.models import Guild, Player
from games.models import (Action, ActionSnapshot, Match, MatchStatus,
                          PendingChoice, Seat, UndoPolicy)

from . import replay
from .contexts import definition_for, definition_for_slug
from .errors import UnknownGame


BUNDLE_SCHEMA = 1
BUNDLE_KIND = 'bgb.match'
REPLAY_GUILD_ID = 0
REPLAY_GUILD_NAME = 'Replays'


class BundleError(ValueError):
    """A bundle is malformed or cannot be imported here."""


def replay_guild() -> Guild:
    """Return the local guild that holds imported replays."""
    guild, _created = Guild.objects.get_or_create(
        discord_id=REPLAY_GUILD_ID,
        defaults={'name': REPLAY_GUILD_NAME, 'public_display': False})
    return guild


def _iso(value: Any) -> str | None:
    return value.isoformat() if value else None


def _player(seat: Seat) -> dict[str, Any] | None:
    if seat.player is None:
        return None
    return {
        'discord_user_id': seat.player.discord_user_id,
        'discord_name': seat.player.discord_name,
        'username': seat.player.username,
    }


def export_match(match: Match) -> dict[str, Any]:
    """Return a full-information bundle for ``match``."""
    try:
        definition = definition_for(match)
        game_name = definition.name
        installed = definition.version
    except UnknownGame:
        game_name = match.slug
        installed = None
    seats = list(match.seats.select_related('player').order_by('position'))
    actions = list(match.actions.select_related('snapshot', 'actor')
                   .order_by('seq'))
    pending = list(match.pending_choices.select_related('seat')
                   .order_by('pk'))
    return {
        'schema': BUNDLE_SCHEMA,
        'kind': BUNDLE_KIND,
        'exported_at': timezone.now().isoformat(),
        'game': {
            'slug': match.slug,
            'name': game_name,
            'rules_version': match.rules_version,
            'installed_version': installed,
        },
        'match': {
            'name': match.name,
            'options': match.options,
            'seed': match.seed,
            'state': match.state,
            'hidden_state': match.hidden_state,
            'version': match.version,
            'position': match.position,
            'rules_version': match.rules_version,
            'undo_policy': match.undo_policy,
            'status': str(match.status),
            'phase': match.phase,
            'active_position': (match.active_seat.position
                                if match.active_seat else None),
            'created_at': _iso(match.created_at),
            'finished_at': _iso(match.finished_at),
            'guild_name': match.guild.name,
        },
        'seats': [{
            'position': seat.position,
            'display_name': seat.display_name,
            'role': seat.role,
            'eliminated': seat.eliminated,
            'private_state': seat.private_state,
            'player': _player(seat),
        } for seat in seats],
        'actions': [{
            'seq': action.seq,
            'actor_position': (action.actor.seats.filter(match=match)
                               .values_list('position', flat=True).first()
                               if action.actor else None),
            'type': action.type,
            'payload': action.payload,
            'result': action.result,
            'random': action.random,
            'revealed': action.revealed,
            'created_at': _iso(action.created_at),
            'snapshot': (action.snapshot.data
                         if hasattr(action, 'snapshot') else None),
        } for action in actions],
        'pending_choices': [{
            'seat_position': choice.seat.position,
            'kind': choice.kind,
            'label': choice.label,
            'options': choice.options,
            'context': choice.context,
            'response': choice.response,
            'deadline': _iso(choice.deadline),
            'resolved_at': _iso(choice.resolved_at),
        } for choice in pending],
        'history': {
            'oldest_position': replay.oldest_position(match),
            'complete': replay.history_complete(match),
        },
    }


def validate_bundle(data: Any) -> dict[str, Any]:
    """Validate a bundle's shape and return it; raise ``BundleError``."""
    if not isinstance(data, dict):
        raise BundleError('The bundle root must be an object.')
    if data.get('schema') != BUNDLE_SCHEMA or data.get('kind') != BUNDLE_KIND:
        raise BundleError('This is not a supported BoardGameBot bundle.')
    match = data.get('match')
    if not isinstance(match, dict):
        raise BundleError('The bundle has no match data.')
    slug = (data.get('game') or {}).get('slug')
    if not isinstance(slug, str) or not slug:
        raise BundleError('The bundle has no game slug.')
    seats = data.get('seats')
    actions = data.get('actions')
    if not isinstance(seats, list) or not seats:
        raise BundleError('The bundle has no seats.')
    if not isinstance(actions, list):
        raise BundleError('The bundle has no action list.')
    positions = set()
    for seat in seats:
        if not isinstance(seat, dict) or not isinstance(
                seat.get('position'), int):
            raise BundleError('Every seat needs an integer position.')
        if seat['position'] in positions:
            raise BundleError('Seat positions must be unique.')
        positions.add(seat['position'])
    version = match.get('version')
    position = match.get('position')
    if not isinstance(version, int) or not isinstance(position, int):
        raise BundleError('The match version and position must be integers.')
    if version < 0 or position < 0 or position > version:
        raise BundleError('The match version and position are inconsistent.')
    active = match.get('active_position')
    if active is not None and active not in positions:
        raise BundleError('The active seat is not in the seat list.')
    sequences = set()
    for action in actions:
        if not isinstance(action, dict) or not isinstance(
                action.get('seq'), int):
            raise BundleError('Every action needs an integer sequence.')
        if action['seq'] in sequences:
            raise BundleError('Action sequences must be unique.')
        if action['seq'] < 1 or action['seq'] > version:
            raise BundleError('An action sequence is outside the match log.')
        sequences.add(action['seq'])
        snapshot = action.get('snapshot')
        if snapshot is not None and not isinstance(snapshot, dict):
            raise BundleError('An action snapshot must be an object.')
    return data


def _find_player(identity: Any) -> Player | None:
    if not isinstance(identity, dict):
        return None
    discord_id = identity.get('discord_user_id')
    if isinstance(discord_id, int):
        player = Player.objects.filter(discord_user_id=discord_id).first()
        if player is not None:
            return player
    name = identity.get('discord_name')
    if isinstance(name, str) and name:
        player = Player.objects.filter(discord_name=name).first()
        if player is not None:
            return player
    username = identity.get('username')
    if isinstance(username, str) and username:
        return Player.objects.filter(username=username).first()
    return None


def _set_created(instance: Any, value: Any) -> None:
    when = parse_datetime(value) if isinstance(value, str) else None
    if when is None:
        return
    type(instance).objects.filter(pk=instance.pk).update(created_at=when)


@transaction.atomic
def import_match(data: Any, *, guild: Guild, owner: Player | None = None,
                 link_players: bool = False,
                 allow_version_mismatch: bool = False) -> Match:
    """Create a read-only replay match from a validated bundle."""
    bundle = validate_bundle(data)
    game = bundle['game']
    slug = str(game['slug'])
    definition = definition_for_slug(slug)
    if (not allow_version_mismatch
            and game.get('rules_version') != definition.version):
        raise BundleError(
            f'The bundle uses {slug} rules v{game.get("rules_version")}, '
            f'but this host has v{definition.version}.')

    payload = bundle['match']
    try:
        status = MatchStatus(str(payload.get('status', MatchStatus.SETUP)))
    except ValueError as error:
        raise BundleError('The bundle has an unknown match status.') from error
    try:
        undo_policy = UndoPolicy(str(payload.get('undo_policy',
                                                 UndoPolicy.SAFE)))
    except ValueError as error:
        raise BundleError('The bundle has an unknown undo policy.') from error

    match = Match.objects.create(
        guild=guild, host=owner, channel_id=0,
        message_id=None, thread_id=None, ping_role_id=None,
        thread_missing=False, board_message_id=None, error_message_id=None,
        slug=slug, name=str(payload.get('name', '')),
        is_replay=True, is_sandbox=False,
        options=dict(payload.get('options') or {}),
        state=dict(payload.get('state') or {}),
        hidden_state=dict(payload.get('hidden_state') or {}),
        version=int(payload['version']), position=int(payload['position']),
        rules_version=int(payload.get('rules_version', definition.version)),
        undo_policy=undo_policy, status=status,
        phase=str(payload.get('phase', '')),
        last_needed_seats=[], seed=int(payload.get('seed') or 0),
        turn_pings=False,
        finished_at=parse_datetime(str(payload['finished_at']))
        if payload.get('finished_at') else None,
    )
    _set_created(match, payload.get('created_at'))

    seat_by_position: dict[int, Seat] = {}
    for row in bundle['seats']:
        player = _find_player(row.get('player')) if link_players else None
        seat = Seat.objects.create(
            match=match, position=int(row['position']), player=player,
            display_name=str(row.get('display_name', '')),
            role=str(row.get('role', '')),
            private_state=dict(row.get('private_state') or {}),
            eliminated=bool(row.get('eliminated', False)))
        seat_by_position[seat.position] = seat
    active = payload.get('active_position')
    if isinstance(active, int) and active in seat_by_position:
        match.active_seat = seat_by_position[active]
        match.save(update_fields=['active_seat'])

    for row in bundle['actions']:
        actor_position = row.get('actor_position')
        actor = (seat_by_position[actor_position].player
                 if isinstance(actor_position, int)
                 and actor_position in seat_by_position else None)
        action = Action.objects.create(
            match=match, seq=int(row['seq']), actor=actor,
            type=str(row.get('type', '')),
            payload=dict(row.get('payload') or {}),
            result=dict(row.get('result') or {}),
            random=bool(row.get('random', False)),
            revealed=bool(row.get('revealed', False)))
        _set_created(action, row.get('created_at'))
        snapshot = row.get('snapshot')
        if isinstance(snapshot, dict):
            ActionSnapshot.objects.create(action=action, data=snapshot)

    for row in bundle.get('pending_choices') or []:
        position = row.get('seat_position')
        pending_seat = (seat_by_position.get(position)
                        if isinstance(position, int) else None)
        if pending_seat is None:
            continue
        deadline = parse_datetime(str(row['deadline'])) \
            if row.get('deadline') else None
        resolved = parse_datetime(str(row['resolved_at'])) \
            if row.get('resolved_at') else None
        PendingChoice.objects.create(
            match=match, seat=pending_seat, kind=str(row.get('kind', '')),
            label=str(row.get('label', '')),
            options=list(row.get('options') or []),
            context=dict(row.get('context') or {}),
            deadline=deadline, response=row.get('response'),
            resolved_at=resolved)
    return match
