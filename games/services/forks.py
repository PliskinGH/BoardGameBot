"""Fork a historical position into a local, writable debug sandbox."""

import copy

from django.db import transaction

from core.models import Player
from games.constants import MATCH_NAME_MAX_LENGTH
from games.models import Match, MatchStatus, Seat, UndoPolicy

from . import pending, replay
from .contexts import definition_for
from .errors import SandboxRulesMismatch, SandboxUnavailable


@transaction.atomic
def fork_match(match: Match, position: int, owner: Player, *,
               use_installed_rules: bool = False) -> Match:
    """Create a clean writable match from the state at ``position``."""
    if not owner.is_active or not owner.is_superuser:
        raise SandboxUnavailable('Only an active superuser can fork a match.')
    source = Match.objects.select_for_update().get(pk=match.pk)
    chain = replay.current_chain(source)
    if position not in [step.position for step in chain]:
        raise SandboxUnavailable(
            'That position is not on the current replay chain.')
    historical = replay.state_at(source, position)
    if historical.status != MatchStatus.ACTIVE:
        raise SandboxUnavailable(
            'Only a position with an active match can be continued.')
    context = replay.context_at(source, position)
    definition = definition_for(source)
    if definition.is_over(context):
        raise SandboxUnavailable('That position is already game over.')
    if (historical.active_position is None and not historical.pending):
        raise SandboxUnavailable('That position has no seat waiting to act.')

    rules_version = historical.rules_version
    if rules_version != definition.version:
        if not use_installed_rules:
            raise SandboxRulesMismatch(
                f'The replay uses rules v{rules_version}; this host has '
                f'v{definition.version}.')
        rules_version = definition.version

    title = source.name or f'{source.slug} #{source.pk}'
    name = f'Sandbox: {title} @ #{position}'[:MATCH_NAME_MAX_LENGTH]
    sandbox = Match.objects.create(
        guild=source.guild, host=owner, channel_id=0,
        message_id=None, thread_id=None, ping_role_id=None,
        thread_missing=False, board_message_id=None, error_message_id=None,
        slug=source.slug, name=name,
        is_replay=False, is_sandbox=True,
        forked_from=source, forked_position=position,
        options=copy.deepcopy(source.options),
        state=copy.deepcopy(historical.state),
        hidden_state=copy.deepcopy(historical.hidden_state),
        version=0, position=0, rules_version=rules_version,
        undo_policy=UndoPolicy.ALL, status=MatchStatus.ACTIVE,
        phase=historical.phase, last_needed_seats=[],
        seed=source.seed, turn_pings=False,
    )

    rows = list(source.seats.select_related('player').order_by('position'))
    seats: dict[int, Seat] = {}
    for row in rows:
        metadata = historical.seats.get(row.position, {})
        seat = Seat.objects.create(
            match=sandbox, position=row.position, player=owner,
            display_name=str(metadata.get('display_name',
                                          row.display_name)),
            role=str(metadata.get('role', row.role)),
            private_state=copy.deepcopy(
                historical.private.get(row.position, {})),
            eliminated=bool(metadata.get('eliminated', row.eliminated)))
        seats[seat.position] = seat
    active = historical.active_position
    if active is not None and active in seats:
        sandbox.active_seat = seats[active]
        sandbox.save(update_fields=['active_seat'])
    pending.restore(sandbox, seats, historical.pending)
    return sandbox
