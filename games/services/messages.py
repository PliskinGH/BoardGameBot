"""Words a player is shown when a service refuses an operation."""

from django.conf import settings
from django.utils.translation import gettext_lazy as _

from bgb_engine.base import IllegalAction
from games.services.errors import (AlreadySeated, GameUnavailable,
                                   MatchClosed, MatchFull, NoMatch, NotAdmin,
                                   NotASeat, NotHost, NothingToRedo,
                                   NothingToUndo, NotYourAction,
                                   ReplayReadOnly, ReplayUnavailable,
                                   RulesUpgradeUnavailable,
                                   SandboxRulesMismatch, SandboxUnavailable,
                                   SeatsOpen, StaleMatch, StaleRules,
                                   ThreadOccupied, UndoForbidden, UnknownGame)

GAME_RENDER_ERROR_TEXT = _('There is an internal error with the game. '
                           'Please file a bug report.')


def game_error_text(error: Exception) -> str:
    """Return the public game-error text, with details in DEBUG only."""
    text = str(GAME_RENDER_ERROR_TEXT)
    if settings.DEBUG:
        return f'{text} ({type(error).__name__}: {error})'
    return text


def refusal_text(error: Exception) -> str:
    """Return the sentence a player is shown for a refused operation."""
    if isinstance(error, NoMatch):
        return str(error)
    if isinstance(error, UnknownGame):
        return str(_('That game is not installed.'))
    if isinstance(error, GameUnavailable):
        return str(_('That game is not available in this server.'))
    if isinstance(error, MatchClosed):
        return str(_('This match is not open for that.'))
    if isinstance(error, MatchFull):
        return str(_('Every seat is taken.'))
    if isinstance(error, AlreadySeated):
        return str(_('You already hold a seat.'))
    if isinstance(error, SeatsOpen):
        return str(_('Every seat must be taken before the match starts.'))
    if isinstance(error, ThreadOccupied):
        return str(_('That thread already hosts a game.'))
    if isinstance(error, NotASeat):
        return str(_('You hold no seat in this match.'))
    if isinstance(error, NotHost):
        return str(_('Only the host of this match, or a manager of this '
                     'server, can do that.'))
    if isinstance(error, NotAdmin):
        return str(_('Only a server manager can do that.'))
    if isinstance(error, NothingToUndo):
        return str(_('There is nothing to undo.'))
    if isinstance(error, NothingToRedo):
        return str(_('There is nothing to redo.'))
    if isinstance(error, NotYourAction):
        return str(_('That was not your action.'))
    if isinstance(error, StaleMatch):
        return str(_('The table moved on; try again.'))
    if isinstance(error, StaleRules):
        return str(_('This match runs older rules than the bot.'))
    if isinstance(error, UndoForbidden):
        return {
            'revealed': str(_('That action revealed information, so only a '
                              'host or a manager can undo it.')),
            'random': str(_('That action used randomness, so only a host or '
                            'a manager can undo it.')),
            'upgrade': str(_('A rules upgrade cannot be undone.')),
        }.get(error.reason, str(_('That action cannot be undone.')))
    if isinstance(error, RulesUpgradeUnavailable):
        return str(_('This match cannot be moved to the installed rules.'))
    if isinstance(error, ReplayReadOnly):
        return str(_('This is a read-only replay.'))
    if isinstance(error, SandboxUnavailable):
        return str(_('This sandbox action is not available.'))
    if isinstance(error, SandboxRulesMismatch):
        return str(_('The replay uses rules this host does not have.'))
    if isinstance(error, ReplayUnavailable):
        return str(_('That replay position is no longer available.'))
    if isinstance(error, IllegalAction):
        return str(_('That move is not legal here.'))
    return str(error)