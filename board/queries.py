"""Read the rows a match page renders, without touching the write path."""

from typing import Any

from django.http import HttpRequest
from django.shortcuts import get_object_or_404
from django.urls import reverse

from core.models import Player
from bgb_engine.base import Param, RenderModel
from games.models import Action, Match, MatchStatus
from games.services.contexts import definition_for
from games.services.errors import UnknownGame
from games.services.guild_games import game_settings
from games.services.log import WEB_LIMIT
from games.services.matches import match_title
from games.services.permissions import may_manage
from games.services.projections import render_model, summary, viewer_position

from .renderers import graph, grid, log, seats, standings, zones

REWIND_STEP_LIMIT = 20


def current_player(request: HttpRequest) -> Player | None:
    """Return the player behind the request, or None for a visitor."""
    user = request.user
    return user if isinstance(user, Player) else None


def match_for_display(discord_guild_id: int, pk: int) -> Match:
    """Return the match, refusing another server's match or an unknown one."""
    return get_object_or_404(
        Match.objects.select_related('guild', 'active_seat__player')
                     .prefetch_related('seats__player'),
        pk=pk, guild__discord_id=discord_guild_id)


def game_name(match: Match) -> str:
    """Return the display name of the match's game, or its slug."""
    try:
        return definition_for(match).name
    except UnknownGame:
        return match.slug


def public_display(match: Match) -> bool:
    """Return whether the match's server makes it visible to visitors."""
    return game_settings(match.guild, match.slug).public_display


def state_context(match: Match, player: Player | None,
                  state_url: str) -> dict[str, Any]:
    """Return what the page and its polling fragment both render."""
    model = render_model(match, player)
    name = game_name(match)
    finished = match.status == MatchStatus.FINISHED
    position = viewer_position(match, player)
    can_play = position is not None and match.status == MatchStatus.ACTIVE
    manager = may_manage(match, player) if player is not None else False
    return {
        'match': match,
        'game_name': name,
        'match_title': match_title(match, name),
        'model': model,
        'version': match.version,
        'state_url': state_url,
        'is_setup': match.status == MatchStatus.SETUP,
        'is_finished': finished,
        'viewer_position': position,
        'can_play': can_play,
        'may_manage': manager,
        'turn_pings': match.turn_pings,
        'pings_url': reverse('board:match_pings',
                             args=[match.guild.discord_id, match.pk]),
        'can_toggle_pings': manager and not finished,
        'action_forms': action_forms(model),
        'rewind_steps': rewind_steps(match) if can_play else [],
        'setup_seats': seats.setup_rows(match),
        'seats': seats.rows(model),
        'graph': graph.rows(model),
        'grid': grid.rows(model),
        'zones': zones.rows(model),
        'standings': (standings.rows(summary(match, player))
                      if finished else []),
        'log': log.entries(match, limit=WEB_LIMIT),
    }


def action_forms(model: RenderModel) -> list[dict[str, Any]]:
    """Return the viewer's legal actions with their argument choices."""
    return [
        {'option': option,
         'params': [{'param': param, 'choices': param_choices(model, param)}
                    for param in option.params]}
        for option in model.actions
    ]


def param_choices(model: RenderModel, param: Param) -> list[tuple[Any, str]]:
    """Return the value/label pairs one argument may offer this viewer."""
    hand = next((zone for zone in model.zones if zone.private), None)
    cards = {card.id: card.label for card in hand.cards} if hand else {}
    seat_labels = {seat.position: seat.label for seat in model.seats}
    choices: list[tuple[Any, str]] = []
    for index, value in enumerate(param.options):
        if index < len(param.labels):
            label = param.labels[index]
        else:
            label = str(value)
            if param.kind == 'card':
                label = cards.get(str(value), label)
            elif param.kind == 'seat' and isinstance(value, int):
                label = seat_labels.get(value, label)
        choices.append((value, label))
    return choices


def rewind_steps(match: Match) -> list[tuple[int, str]]:
    """Return the positions behind the live one a rewind may target."""
    steps: list[tuple[int, str]] = []
    seen: set[int] = set()
    position = match.position
    while position > 0 and len(steps) < REWIND_STEP_LIMIT:
        action = (Action.objects.select_related('snapshot')
                  .filter(match=match, seq=position).first())
        if action is None or not hasattr(action, 'snapshot'):
            break
        previous = action.snapshot.data.get('position')
        if previous is None or previous in seen:
            break
        seen.add(previous)
        steps.append((previous, f'#{previous} {_step_label(action)}'))
        position = previous
    return steps


def _step_label(action: Action) -> str:
    """Describe the action a rewind step would undo."""
    stored = action.result.get('log', [])
    if stored:
        return str(stored[0].get('text', ''))
    return f'{action.type} #{action.seq}'
