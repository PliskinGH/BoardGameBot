"""Slash commands for server managers."""

import logging
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands
from django.utils.translation import gettext_lazy as _

from core.services import guilds as guild_settings
from core.services import permissions
from games import registry
from games.services import guild_games
from games.services.errors import ServiceError
from games.services.messages import refusal_text

from .. import choices, db, discord_api, replies

logger = logging.getLogger(__name__)


async def game_autocomplete(
        interaction: discord.Interaction,
        current: str) -> list[app_commands.Choice[str]]:
    """Offer every installed game, enabled or not."""
    return choices.registered_game_choices(current)


class ManagerCog(commands.Cog):
    """Manage match permissions and server defaults."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    manager = app_commands.Group(
        name='manager',
        description='Manage matches and defaults in this server.')

    async def _caller(self, interaction: discord.Interaction
                      ) -> tuple[Any, Any]:
        """Return the guild row and caller when the caller is a manager."""
        guild = await db.guild_for(interaction)
        caller = await db.player_for(interaction.user)
        allowed = await db.run_db(permissions.is_guild_manager, guild, caller)
        if not allowed:
            await replies.reply(interaction, content=str(
                _('Only a manager of this server can do that.')))
            return None, None
        return guild, caller

    async def _game_slug(self, interaction: discord.Interaction,
                         game: str | None) -> tuple[str | None, bool]:
        """Return the named game's slug, or (None, False) on a refusal."""
        if game is None:
            return None, True
        try:
            definition = await db.run_db(choices.resolve_registered_game, game)
        except ServiceError as error:
            await replies.reply(interaction, content=refusal_text(error))
            return None, False
        return definition.slug, True

    @manager.command(name='add',
                     description='Let a player manage this server’s matches.')
    @app_commands.guild_only()
    @app_commands.describe(member='The player to allow.')
    async def add(self, interaction: discord.Interaction,
                  member: discord.Member) -> None:
        """Give a player the server's match permission."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
            return
        target = await db.player_for(member)
        await db.run_db(permissions.grant_manager, guild, target)
        await replies.reply(interaction, content=str(
            _('%(name)s may now manage matches here.')
            % {'name': target.display_name}))

    @manager.command(name='remove',
                     description='Stop a player managing this server’s matches.')
    @app_commands.guild_only()
    @app_commands.describe(member='The player to stop.')
    async def remove(self, interaction: discord.Interaction,
                     member: discord.Member) -> None:
        """Withdraw a player's server match permission."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
            return
        target = await db.player_for(member)
        if target.is_superuser:
            await replies.reply(interaction, content=str(
                _('Superusers manage every server.')))
            return
        member_permissions = getattr(member, 'guild_permissions', None)
        if member_permissions is not None and member_permissions.manage_guild:
            await replies.reply(interaction, content=str(
                _('That player manages this server in Discord, so they keep '
                  'the permission.')))
            return
        removed = await db.run_db(permissions.revoke_manager, guild, target)
        message = (_('%(name)s may no longer manage matches here.')
                   if removed else
                   _('%(name)s does not manage matches here.'))
        await replies.reply(interaction, content=str(
            message % {'name': target.display_name}))

    channel = app_commands.Group(name='channel',
                                 description='Where new matches are played.',
                                 parent=manager)

    @channel.command(name='set',
                     description='Use this channel for new matches.')
    @app_commands.guild_only()
    @app_commands.describe(channel='The channel to use.',
                           game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def channel_set(self, interaction: discord.Interaction,
                          channel: discord.TextChannel | None = None,
                          game: str | None = None) -> None:
        """Store the default channel of the server or one game."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        target = channel or interaction.channel
        if target is None or not discord_api.is_text_channel(target):
            await replies.reply(interaction, content=str(
                _('Choose a text channel.')))
            return
        if slug is not None:
            await db.run_db(guild_games.set_channel, guild, slug, target.id)
            await replies.reply(interaction, content=str(
                _('New matches of %(game)s are played in <#%(channel)s>.')
                % {'game': slug, 'channel': target.id}))
            return
        await db.run_db(guild_settings.set_default_channel, guild, target.id,
                        caller)
        await replies.reply(interaction, content=str(
            _('New matches are played in <#%(channel)s>.')
            % {'channel': target.id}))

    @channel.command(name='clear',
                     description='Use the channel the host creates matches in.')
    @app_commands.guild_only()
    @app_commands.describe(game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def channel_clear(self, interaction: discord.Interaction,
                            game: str | None = None) -> None:
        """Clear the default channel of the server or one game."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            await db.run_db(guild_games.set_channel, guild, slug, None)
            await replies.reply(interaction, content=str(
                _('New matches of %(game)s follow the host channel.')
                % {'game': slug}))
            return
        await db.run_db(guild_settings.clear_default_channel, guild, caller)
        await replies.reply(interaction, content=str(
            _('New matches follow the host channel.')))

    @channel.command(name='show',
                     description='Show where new matches are played.')
    @app_commands.guild_only()
    @app_commands.describe(game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def channel_show(self, interaction: discord.Interaction,
                           game: str | None = None) -> None:
        """Show the default channel of the server or one game."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            channel_id = (await db.run_db(
                guild_games.game_settings, guild, slug)).channel_id
            if channel_id is None:
                content = str(_('New matches of %(game)s follow the host '
                                'channel.') % {'game': slug})
            else:
                content = str(_('New matches of %(game)s are played in '
                                '<#%(channel)s>.')
                              % {'game': slug, 'channel': channel_id})
            await replies.reply(interaction, content=content)
            return
        if guild.default_channel_id is None:
            content = str(_('No default channel: matches follow the host '
                            'channel.'))
        else:
            content = str(_('New matches are played in <#%(channel)s>.') % {
                'channel': guild.default_channel_id})
        await replies.reply(interaction, content=content)

    ping = app_commands.Group(
        name='ping',
        description='The role pinged when a match opens.',
        parent=manager)

    @ping.command(name='set', description='Ping this role when a match opens.')
    @app_commands.guild_only()
    @app_commands.describe(role='The role to ping.',
                           game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def ping_set(self, interaction: discord.Interaction,
                       role: discord.Role,
                       game: str | None = None) -> None:
        """Store the default ping role of the server or one game."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            await db.run_db(guild_games.set_ping, guild, slug, role.id)
            await replies.reply(interaction, content=str(
                _('New matches of %(game)s ping %(role)s.')
                % {'game': slug, 'role': role.mention}))
            return
        await db.run_db(guild_settings.set_default_ping_role, guild, role.id,
                        caller)
        await replies.reply(interaction, content=str(
            _('New matches ping %(role)s.') % {'role': role.mention}))

    @ping.command(name='clear', description='Stop pinging a role by default.')
    @app_commands.guild_only()
    @app_commands.describe(game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def ping_clear(self, interaction: discord.Interaction,
                         game: str | None = None) -> None:
        """Clear the default ping role of the server or one game."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            await db.run_db(guild_games.set_ping, guild, slug, None)
            await replies.reply(interaction, content=str(
                _('New matches of %(game)s ping nobody.') % {'game': slug}))
            return
        await db.run_db(guild_settings.clear_default_ping_role, guild, caller)
        await replies.reply(interaction, content=str(
            _('New matches ping nobody.')))

    @ping.command(name='show', description='Show the role new matches ping.')
    @app_commands.guild_only()
    @app_commands.describe(game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def ping_show(self, interaction: discord.Interaction,
                        game: str | None = None) -> None:
        """Show the default ping role of the server or one game."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            role_id = (await db.run_db(
                guild_games.game_settings, guild, slug)).ping_role_id
            if role_id is None:
                content = str(_('New matches of %(game)s ping nobody.')
                              % {'game': slug})
            else:
                content = str(_('New matches of %(game)s ping <@&%(role)s>.')
                              % {'game': slug, 'role': role_id})
            await replies.reply(interaction, content=content)
            return
        if guild.default_ping_role_id is None:
            content = str(_('New matches ping nobody.'))
        else:
            content = str(_('New matches ping <@&%(role)s>.') % {
                'role': guild.default_ping_role_id})
        await replies.reply(interaction, content=content)

    thread = app_commands.Group(
        name='thread',
        description='Whether new matches use a game thread.',
        parent=manager)

    @thread.command(name='on',
                    description='Create game threads for new matches.')
    @app_commands.guild_only()
    @app_commands.describe(game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def thread_on(self, interaction: discord.Interaction,
                        game: str | None = None) -> None:
        """Enable threads for new matches of the server or one game."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            await db.run_db(guild_games.set_thread, guild, slug, True)
            await replies.reply(interaction, content=str(
                _('New matches of %(game)s now use a game thread.')
                % {'game': slug}))
            return
        await db.run_db(guild_settings.set_thread_enabled, guild, True, caller)
        await replies.reply(interaction, content=str(
            _('New matches now use a game thread.')))

    @thread.command(name='off',
                    description='Do not create threads for new matches.')
    @app_commands.guild_only()
    @app_commands.describe(game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def thread_off(self, interaction: discord.Interaction,
                         game: str | None = None) -> None:
        """Disable threads for new matches of the server or one game."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            await db.run_db(guild_games.set_thread, guild, slug, False)
            await replies.reply(interaction, content=str(
                _('New matches of %(game)s now stay in their channel.')
                % {'game': slug}))
            return
        await db.run_db(guild_settings.set_thread_enabled, guild, False,
                        caller)
        await replies.reply(interaction, content=str(
            _('New matches now stay in their channel.')))

    @thread.command(name='show', description='Show the thread default.')
    @app_commands.guild_only()
    @app_commands.describe(game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def thread_show(self, interaction: discord.Interaction,
                          game: str | None = None) -> None:
        """Show whether new matches of the server or one game use threads."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            enabled = (await db.run_db(
                guild_games.game_settings, guild, slug)).thread_enabled
            content = (_('New matches of %(game)s use a game thread.')
                       if enabled else
                       _('New matches of %(game)s stay in their channel.'))
            await replies.reply(interaction, content=str(
                content % {'game': slug}))
            return
        content = (_('New matches use a game thread.')
                   if guild.thread_enabled
                   else _('New matches stay in their channel.'))
        await replies.reply(interaction, content=str(content))

    public = app_commands.Group(
        name='public',
        description='Whether new matches are shown to visitors.',
        parent=manager)

    @public.command(name='on',
                    description='Serve new matches to visitors not logged in.')
    @app_commands.guild_only()
    @app_commands.describe(game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def public_on(self, interaction: discord.Interaction,
                        game: str | None = None) -> None:
        """Make new matches of the server or one game public."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            await db.run_db(guild_games.set_public_display, guild, slug, True)
            await replies.reply(interaction, content=str(
                _('New matches of %(game)s are shown to visitors.')
                % {'game': slug}))
            return
        await db.run_db(guild_settings.set_public_display, guild, True, caller)
        await replies.reply(interaction, content=str(
            _('New matches are shown to visitors.')))

    @public.command(name='off',
                    description='Keep new matches private to the server.')
    @app_commands.guild_only()
    @app_commands.describe(game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def public_off(self, interaction: discord.Interaction,
                         game: str | None = None) -> None:
        """Keep new matches of the server or one game private."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            await db.run_db(guild_games.set_public_display, guild, slug, False)
            await replies.reply(interaction, content=str(
                _('New matches of %(game)s are private to the server.')
                % {'game': slug}))
            return
        await db.run_db(guild_settings.set_public_display, guild, False,
                        caller)
        await replies.reply(interaction, content=str(
            _('New matches are private to the server.')))

    @public.command(name='show',
                    description='Show whether new matches are public.')
    @app_commands.guild_only()
    @app_commands.describe(game='Limit this to one game; omit for the server.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def public_show(self, interaction: discord.Interaction,
                          game: str | None = None) -> None:
        """Show whether new matches of the server or one game are public."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            enabled = (await db.run_db(
                guild_games.game_settings, guild, slug)).public_display
            content = (_('New matches of %(game)s are shown to visitors.')
                       if enabled else
                       _('New matches of %(game)s are private to the server.'))
            await replies.reply(interaction, content=str(
                content % {'game': slug}))
            return
        content = (_('New matches are shown to visitors.')
                   if guild.public_display
                   else _('New matches are private to the server.'))
        await replies.reply(interaction, content=str(content))

    games = app_commands.Group(
        name='games',
        description='Choose which games this server may play.',
        parent=manager)

    @games.command(name='list',
                   description='Show the installed games and their state.')
    @app_commands.guild_only()
    async def games_list(self, interaction: discord.Interaction) -> None:
        """List every installed game and whether this server enabled it."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
            return
        available = set(await db.run_db(guild_games.available_slugs, guild))
        lines = [f'{slug}: ' + (_('available') if slug in available
                                else _('disabled'))
                 for slug in registry.available()]
        await replies.reply(interaction, content='\n'.join(lines) or str(
            _('No games are installed.')))

    @games.command(name='enable',
                   description='Make an installed game available here.')
    @app_commands.guild_only()
    @app_commands.describe(game='The game to enable.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def games_enable(self, interaction: discord.Interaction,
                           game: str) -> None:
        """Enable one installed game in this server."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok or slug is None:
            return
        await db.run_db(guild_games.set_enabled, guild, slug, True)
        await replies.reply(interaction, content=str(
            _('%(game)s is now available here.') % {'game': slug}))

    @games.command(name='disable',
                   description='Stop offering an installed game here.')
    @app_commands.guild_only()
    @app_commands.describe(game='The game to disable.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def games_disable(self, interaction: discord.Interaction,
                            game: str) -> None:
        """Disable one installed game in this server."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok or slug is None:
            return
        await db.run_db(guild_games.set_enabled, guild, slug, False)
        await replies.reply(interaction, content=str(
            _('%(game)s is no longer available here.') % {'game': slug}))

    @games.command(name='reset',
                   description='Restore the default game selection.')
    @app_commands.guild_only()
    @app_commands.describe(game='Reset one game; omit to reset every game.')
    @app_commands.autocomplete(game=game_autocomplete)
    async def games_reset(self, interaction: discord.Interaction,
                          game: str | None = None) -> None:
        """Delete the override rows, restoring the default selection."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
            return
        slug, ok = await self._game_slug(interaction, game)
        if not ok:
            return
        if slug is not None:
            await db.run_db(guild_games.clear_override, guild, slug)
            await replies.reply(interaction, content=str(
                _('%(game)s is back to the default.') % {'game': slug}))
            return
        await db.run_db(guild_games.reset, guild)
        await replies.reply(interaction, content=str(
            _('The game selection is back to the default.')))

    async def cog_app_command_error(
            self, interaction: discord.Interaction,
            error: app_commands.AppCommandError) -> None:
        """Answer a manager command that raised something unexpected."""
        logger.exception('A /manager command failed', exc_info=error)
        await replies.reply(interaction, content=str(_('That did not work.')))


async def setup(bot: commands.Bot) -> None:
    """Add the manager commands to the client."""
    await bot.add_cog(ManagerCog(bot))