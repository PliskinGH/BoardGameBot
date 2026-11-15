"""Who may start, close, fill, upgrade or force-undo a match."""

from core.models import Player
from core.services.permissions import is_guild_manager
from games.models import Match

from .errors import NotAdmin, NotHost


def is_host(match: Match, player: Player) -> bool:
    """Return True when the player opened the table."""
    return match.host_id is not None and match.host_id == player.pk


def is_admin(match: Match, player: Player) -> bool:
    """Return True for a server manager or a Django superuser."""
    return (player.is_active
            and (player.is_superuser
                 or is_guild_manager(match.guild, player)))


def may_manage(match: Match, player: Player) -> bool:
    """Return True for the host of the match or a manager of its server."""
    if not player.is_active:
        return False
    return is_host(match, player) or is_guild_manager(match.guild, player)


def require_host(match: Match, player: Player) -> None:
    """Refuse an actor who neither hosts this match nor manages its server."""
    if not may_manage(match, player):
        raise NotHost('Only the host of this match can do that.')


def require_admin(match: Match, player: Player) -> None:
    """Refuse an actor who is neither a server manager nor a superuser."""
    if not is_admin(match, player):
        raise NotAdmin('Only a server manager can do that.')
