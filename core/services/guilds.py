"""Guild settings shared by the web page and the Discord manager cog."""

from django.contrib.sessions.backends.base import SessionBase
from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext_lazy as _

from .. import discord_api
from ..models import Guild, Player
from . import permissions


def guild_for_settings(session: SessionBase, player: Player,
                       discord_guild_id: int) -> Guild:
    """Return a managed guild, creating its row from the Discord session."""
    entry = discord_api.session_guild(session, discord_guild_id)
    guild = Guild.objects.filter(discord_id=discord_guild_id).first()
    if guild is None:
        if entry is None:
            raise Guild.DoesNotExist
        guild = Guild.objects.create(
            discord_id=discord_guild_id,
            name=str(entry.get('name') or discord_guild_id))
    elif entry is not None and entry.get('name') != guild.name:
        guild.name = str(entry['name'])
        guild.save(update_fields=['name'])
    if entry is not None and discord_api.manages_guild(entry):
        permissions.grant_manager(guild, player)
    if not permissions.is_guild_manager(guild, player):
        raise PermissionDenied(
            _('Only a manager of this server can change its settings.'))
    return guild


def require_manager(guild: Guild, player: Player) -> None:
    """Refuse a player who cannot manage a guild."""
    if not permissions.is_guild_manager(guild, player):
        raise PermissionDenied(
            _('Only a manager of this server can change its settings.'))


def set_default_channel(guild: Guild, channel_id: int,
                        player: Player) -> Guild:
    """Store the channel used by new matches."""
    require_manager(guild, player)
    guild.default_channel_id = channel_id
    guild.save(update_fields=['default_channel_id'])
    return guild


def clear_default_channel(guild: Guild, player: Player) -> Guild:
    """Send new matches back to the channel their host uses."""
    require_manager(guild, player)
    guild.default_channel_id = None
    guild.save(update_fields=['default_channel_id'])
    return guild


def set_default_ping_role(guild: Guild, role_id: int,
                          player: Player) -> Guild:
    """Store the role pinged when a match opens."""
    require_manager(guild, player)
    guild.default_ping_role_id = role_id
    guild.save(update_fields=['default_ping_role_id'])
    return guild


def clear_default_ping_role(guild: Guild, player: Player) -> Guild:
    """Stop pinging a role when a match opens."""
    require_manager(guild, player)
    guild.default_ping_role_id = None
    guild.save(update_fields=['default_ping_role_id'])
    return guild


def set_thread_enabled(guild: Guild, enabled: bool,
                       player: Player) -> Guild:
    """Store whether new matches get a game thread."""
    require_manager(guild, player)
    guild.thread_enabled = enabled
    guild.save(update_fields=['thread_enabled'])
    return guild


def set_public_display(guild: Guild, enabled: bool,
                       player: Player) -> Guild:
    """Store whether new matches are served to visitors not logged in."""
    require_manager(guild, player)
    guild.public_display = enabled
    guild.save(update_fields=['public_display'])
    return guild
