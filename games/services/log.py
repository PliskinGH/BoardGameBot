"""Turn the stored action log into the lines a front end shows."""

from collections.abc import Iterable
from typing import Any

from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

from bgb_engine.framework.constants import CARD_ACTION_PREFIX
from games.models import Action, Match

DEFAULT_LIMIT = 20
BOARD_LIMIT = 5
WEB_LIMIT = DEFAULT_LIMIT


def entries(match: Match, limit: int = DEFAULT_LIMIT) -> list[dict[str, Any]]:
    """Return the log lines of the latest actions, oldest first."""
    actions = list(match.actions.select_related('actor')
                   .order_by('-seq')[:limit])
    return entries_for_actions(reversed(actions))


def entries_for_actions(actions: Iterable[Action]) -> list[dict[str, Any]]:
    """Return the log lines of ``actions`` in the order given."""
    lines: list[dict[str, Any]] = []
    for action in actions:
        stored = action.result.get('log', [])
        actor = action.actor.display_name if action.actor else ''
        for entry in stored:
            lines.append({'seq': action.seq, 'text': entry.get('text', ''),
                          'kind': entry.get('kind', 'info'), 'actor': actor})
        if not stored:
            lines.append({'seq': action.seq, 'text': _fallback(action),
                          'kind': 'info', 'actor': actor})
    return lines


def _fallback(action: Action) -> str | Promise:
    """Describe an action the engine wrote no log line for."""
    if action.type == 'undo':
        if 'redo' in action.payload:
            return _('Undid the redo of step %(seq)s.') % {
                'seq': action.payload.get('redo', '?')}
        return _('Undid step %(seq)s.') % {
            'seq': action.payload.get('undoes', '?')}
    if action.type == 'redo':
        return _('Redid step %(seq)s.') % {
            'seq': action.payload.get('action', '?')}
    if action.type == 'close_match':
        return _('Closed the match.')
    if action.type == 'rules_upgrade':
        return _('Upgraded the rules from v%(from)s to v%(to)s.') % {
            'from': action.payload.get('from', '?'),
            'to': action.payload.get('to', '?'),
        }
    if action.type.startswith(CARD_ACTION_PREFIX):
        card_id, _separator, ability_id = (
            action.type[len(CARD_ACTION_PREFIX):].partition(':'))
        card = card_id.split('#', 1)[0].replace('-', ' ').replace('_', ' ').title()
        ability = ability_id.replace('_', ' ').capitalize()
        return _('%(card)s: %(action)s') % {'card': card, 'action': ability}
    return _('%(action)s') % {
        'action': action.type.replace('_', ' ').capitalize()}
