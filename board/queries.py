"""Read the rows a match page renders, without touching the write path."""

import logging
from typing import Any

from django.conf import settings
from django.http import HttpRequest
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from core.models import Player
from bgb_engine.base import Param, RenderModel
from games.constants import MAX_REWIND
from games.models import Action, ActionSnapshot, Match, MatchStatus
from games.services import undo
from games.services.errors import UnknownGame
from games.services.guild_games import game_settings
from games.services.log import WEB_LIMIT
from games.services.matches import game_name, match_title
from games.services.messages import GAME_RENDER_ERROR_TEXT
from games.services.permissions import may_manage
from games.services.projections import render_model, summary, viewer_position

from .renderers import graph, grid, log, seats, standings, zones

logger = logging.getLogger(__name__)


def current_player(request: HttpRequest) -> Player | None:
    """Return the player behind the request, or None for a visitor."""
    user = request.user
    return user if isinstance(user, Player) else None


def match_for_display(pk: int) -> Match:
    """Return the match, or raise a 404 when it is unknown."""
    return get_object_or_404(
        Match.objects.select_related('guild', 'active_seat__player')
                     .prefetch_related('seats__player'),
        pk=pk)


def public_display(match: Match) -> bool:
    """Return whether the match's server makes it visible to visitors."""
    return game_settings(match.guild, match.slug).public_display


def state_context(match: Match, player: Player | None,
                  state_url: str) -> dict[str, Any]:
    """Return what the page and its polling fragment both render."""
    try:
        return _state_context(match, player, state_url)
    except UnknownGame:
        raise
    except Exception as error:
        logger.exception('Match %s (%s) could not render',
                         match.pk, match.slug)
        return _error_state_context(match, state_url, error)


def _state_context(match: Match, player: Player | None,
                   state_url: str) -> dict[str, Any]:
    model = render_model(match, player)
    name = game_name(match)
    finished = match.status == MatchStatus.FINISHED
    position = viewer_position(match, player)
    can_play = position is not None and match.status == MatchStatus.ACTIVE
    manager = may_manage(match, player) if player is not None else False
    future_positions = undo.redo_positions(match) if can_play else []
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
        'can_redo': bool(future_positions),
        'may_manage': manager,
        'turn_pings': match.turn_pings,
        'pings_url': reverse('board:match_pings', args=[match.pk]),
        'can_toggle_pings': manager and not finished,
        'action_forms': action_forms(model),
        'history_steps': (history_steps(match, future_positions)
                          if can_play else []),
        'setup_seats': seats.setup_rows(match),
        'seats': seats.rows(model),
        'graph': graph.rows(model),
        'grid': grid.rows(model),
        'zones': zones.rows(model),
        'standings': (standings.rows(summary(match, player))
                      if finished else []),
        'log': log.entries(match, limit=WEB_LIMIT),
    }


def _error_state_context(match: Match, state_url: str,
                         error: Exception) -> dict[str, Any]:
    """Return the host-owned rows the page needs while a game cannot render."""
    try:
        name = game_name(match)
    except Exception:
        name = match.slug
    finished = match.status == MatchStatus.FINISHED
    detail = f'{type(error).__name__}: {error}' if settings.DEBUG else ''
    return {
        'match': match,
        'game_name': name,
        'match_title': match_title(match, name),
        'model': None,
        'version': match.version,
        'state_url': state_url,
        'is_setup': match.status == MatchStatus.SETUP,
        'is_finished': finished,
        'viewer_position': None,
        'can_play': False,
        'can_redo': False,
        'may_manage': False,
        'turn_pings': match.turn_pings,
        'pings_url': reverse('board:match_pings', args=[match.pk]),
        'can_toggle_pings': False,
        'action_forms': [],
        'history_steps': [],
        'setup_seats': [],
        'seats': [],
        'graph': None,
        'grid': None,
        'zones': [],
        'standings': [],
        'log': log.entries(match, limit=WEB_LIMIT),
        'game_error': GAME_RENDER_ERROR_TEXT,
        'game_error_detail': detail,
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


def history_steps(match: Match,
                  future_positions: list[int] | None = None
                  ) -> list[dict[str, Any]]:
    """Return every position the history picker may target, oldest first."""
    previous = dict(
        ActionSnapshot.objects.filter(action__match=match)
        .values_list('action__seq', 'data__position'))
    positions = [match.position]
    position = match.position
    while position > 0 and len(positions) <= MAX_REWIND:
        prior = previous.get(position)
        if not isinstance(prior, int) or prior in positions:
            break
        positions.append(prior)
        position = prior
    past = list(reversed(positions))
    if future_positions is None:
        future_positions = undo.redo_positions(match)
    future = [step for step in future_positions
              if step > match.position][:MAX_REWIND]
    chain = past + future

    actions = {action.seq: action
               for action in Action.objects.filter(match=match,
                                                   seq__in=chain)}
    rows: list[dict[str, Any]] = []
    for target in chain:
        action = actions.get(target)
        if target == 0 or action is None:
            label = str(_('Setup'))
        else:
            label = _step_label(action)
        rows.append({
            'position': target,
            'label': f'#{target} {label}',
            'current': target == match.position,
            'future': target > match.position,
        })
    return rows


def _step_label(action: Action) -> str:
    """Describe the state after an action."""
    stored = action.result.get('log', [])
    if stored:
        return str(stored[0].get('text', ''))
    return f'{action.type} #{action.seq}'
