"""Slash commands for server managers."""

import logging
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands
from django.utils.translation import gettext_lazy as _

from core.services import guilds as guild_settings
from core.services import permissions

from .. import db, discord_api, replies

logger = logging.getLogger(__name__)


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
    @app_commands.describe(channel='The channel to use.')
    async def channel_set(self, interaction: discord.Interaction,
                          channel: discord.TextChannel | None = None) -> None:
        """Store the default channel of the server."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        target = channel or interaction.channel
        if target is None or not discord_api.is_text_channel(target):
            await replies.reply(interaction, content=str(
                _('Choose a text channel.')))
            return
        await db.run_db(guild_settings.set_default_channel, guild, target.id,
                        caller)
        await replies.reply(interaction, content=str(
            _('New matches are played in <#%(channel)s>.')
            % {'channel': target.id}))

    @channel.command(name='clear',
                     description='Use the channel the host creates matches in.')
    @app_commands.guild_only()
    async def channel_clear(self, interaction: discord.Interaction) -> None:
        """Clear the default channel of the server."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        await db.run_db(guild_settings.clear_default_channel, guild, caller)
        await replies.reply(interaction, content=str(
            _('New matches follow the host channel.')))

    @channel.command(name='show',
                     description='Show where new matches are played.')
    @app_commands.guild_only()
    async def channel_show(self, interaction: discord.Interaction) -> None:
        """Show the default channel of the server."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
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
    @app_commands.describe(role='The role to ping.')
    async def ping_set(self, interaction: discord.Interaction,
                       role: discord.Role) -> None:
        """Store the default ping role."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        await db.run_db(guild_settings.set_default_ping_role, guild, role.id,
                        caller)
        await replies.reply(interaction, content=str(
            _('New matches ping %(role)s.') % {'role': role.mention}))

    @ping.command(name='clear', description='Stop pinging a role by default.')
    @app_commands.guild_only()
    async def ping_clear(self, interaction: discord.Interaction) -> None:
        """Clear the default ping role."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        await db.run_db(guild_settings.clear_default_ping_role, guild, caller)
        await replies.reply(interaction, content=str(
            _('New matches ping nobody.')))

    @ping.command(name='show', description='Show the role new matches ping.')
    @app_commands.guild_only()
    async def ping_show(self, interaction: discord.Interaction) -> None:
        """Show the default ping role."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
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
    async def thread_on(self, interaction: discord.Interaction) -> None:
        """Enable threads for new matches."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        await db.run_db(guild_settings.set_thread_enabled, guild, True, caller)
        await replies.reply(interaction, content=str(
            _('New matches now use a game thread.')))

    @thread.command(name='off',
                    description='Do not create threads for new matches.')
    @app_commands.guild_only()
    async def thread_off(self, interaction: discord.Interaction) -> None:
        """Disable threads for new matches."""
        await interaction.response.defer(ephemeral=True)
        guild, caller = await self._caller(interaction)
        if guild is None:
            return
        await db.run_db(guild_settings.set_thread_enabled, guild, False,
                        caller)
        await replies.reply(interaction, content=str(
            _('New matches now stay in their channel.')))

    @thread.command(name='show', description='Show the thread default.')
    @app_commands.guild_only()
    async def thread_show(self, interaction: discord.Interaction) -> None:
        """Show whether new matches use threads."""
        await interaction.response.defer(ephemeral=True)
        guild, _caller = await self._caller(interaction)
        if guild is None:
            return
        content = (_('New matches use a game thread.')
                   if guild.thread_enabled
                   else _('New matches stay in their channel.'))
        await replies.reply(interaction, content=str(content))

    async def cog_app_command_error(
            self, interaction: discord.Interaction,
            error: app_commands.AppCommandError) -> None:
        """Answer a manager command that raised something unexpected."""
        logger.exception('A /manager command failed', exc_info=error)
        await replies.reply(interaction, content=str(_('That did not work.')))


async def setup(bot: commands.Bot) -> None:
    """Add the manager commands to the client."""
    await bot.add_cog(ManagerCog(bot))


