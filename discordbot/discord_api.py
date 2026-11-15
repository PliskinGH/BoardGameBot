"""The only place the bot talks to Discord's REST API."""

from typing import Any, cast

import discord


async def send_embed(bot: discord.Client, channel_id: int,
                     embed: discord.Embed,
                     view: discord.ui.View | None = None,
                     content: str | None = None) -> int:
    """Post an embed in a channel and return the message id."""
    channel = await _channel(bot, channel_id)
    payload: dict[str, Any] = {'embed': embed}
    if view is not None:
        payload['view'] = view
    if content:
        payload['content'] = content
    message = await channel.send(**payload)
    return message.id


async def edit_embed(bot: discord.Client, channel_id: int, message_id: int,
                     embed: discord.Embed,
                     view: discord.ui.View | None = None, *,
                     clear_view: bool = False) -> None:
    """Edit a message the bot posted, optionally removing its controls."""
    channel = await _channel(bot, channel_id)
    message = await channel.fetch_message(message_id)
    payload: dict[str, Any] = {'embed': embed}
    if clear_view or view is not None:
        payload['view'] = view
    await message.edit(**payload)


async def delete_message(bot: discord.Client, channel_id: int,
                         message_id: int) -> None:
    """Delete a message the bot posted."""
    channel = await _channel(bot, channel_id)
    message = await channel.fetch_message(message_id)
    await message.delete()


async def create_thread_from_message(
        bot: discord.Client, channel_id: int, message_id: int,
        name: str) -> discord.Thread:
    """Create a public thread under a message the bot posted."""
    channel = await _channel(bot, channel_id)
    message = await channel.fetch_message(message_id)
    return await message.create_thread(
        name=name, auto_archive_duration=10080)


async def clear_view(bot: discord.Client, channel_id: int,
                     message_id: int) -> None:
    """Remove a message's controls while keeping its content and embeds."""
    channel = await _channel(bot, channel_id)
    message = await channel.fetch_message(message_id)
    await message.edit(view=None)


async def thread_channel(bot: discord.Client,
                         thread_id: int) -> discord.Thread | None:
    """Return a live thread, unarchiving it, or None when it is gone."""
    try:
        channel = await bot.fetch_channel(thread_id)
    except discord.NotFound:
        return None
    if not is_thread(channel):
        return None
    thread = cast(discord.Thread, channel)
    if thread.archived:
        thread = await thread.edit(archived=False)
    return thread


def is_thread(channel: object) -> bool:
    """Return whether a Discord channel is a thread."""
    if isinstance(channel, discord.Thread):
        return True
    thread_types = {
        discord.ChannelType.public_thread,
        discord.ChannelType.private_thread,
        getattr(discord.ChannelType, 'news_thread', None),
    }
    thread_types.discard(None)
    return getattr(channel, 'type', None) in thread_types


def is_text_channel(channel: object) -> bool:
    """Return whether a Discord channel is a normal text channel."""
    if is_thread(channel):
        return False
    return (isinstance(channel, discord.TextChannel)
            or getattr(channel, 'type', None) == discord.ChannelType.text)


async def _channel(bot: discord.Client,
                   channel_id: int) -> discord.abc.Messageable:
    """Return the channel to post in, cached or fetched."""
    channel = bot.get_channel(channel_id)
    if channel is None:
        channel = await bot.fetch_channel(channel_id)
    if is_thread(channel):
        thread = cast(discord.Thread, channel)
        if thread.archived:
            thread = await thread.edit(archived=False)
        return thread
    return cast(discord.abc.Messageable, channel)
