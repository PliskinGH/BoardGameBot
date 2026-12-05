"""Deliver the Discord posts the write path queued."""

import asyncio
import logging

import discord
from discord.ext import commands

from games.models import Match, MatchStatus, OutboxMessage
from games.services import guild_games, matches, outbox, undo
from games.services.contexts import definition_for
from games.services.log import BOARD_LIMIT, entries as log_entries
from games.services.projections import render_model, summary

from . import db, discord_api, embeds, views

logger = logging.getLogger(__name__)

POLL_SECONDS = 1.0


def _match(match_id: int) -> Match | None:
    """Return the match of a post, with what rendering it needs."""
    return (Match.objects.select_related('guild', 'active_seat__player')
            .filter(pk=match_id).first())


def _board_embed(match: Match) -> discord.Embed:
    """Render the public board of a match from its current state."""
    return embeds.board_embed(
        match, render_model(match, None), definition_for(match).name,
        pending=views.pending_choice(match),
        log=log_entries(match, limit=BOARD_LIMIT),
        web_url=views.web_url(match))


def _recap_embed(match: Match) -> discord.Embed:
    """Render the final scores of a finished match."""
    return embeds.recap_embed(
        match, summary(match, None), definition_for(match).name,
        views.web_url(match))


def _error_embed(match: Match) -> discord.Embed:
    """Render a public notice without touching the game definition."""
    return embeds.game_error_embed(match, views.web_url(match))


def _store_error_post(match: Match, message_id: int) -> None:
    """Remember the current unresolved error post only."""
    match.error_message_id = message_id
    match.save(update_fields=['error_message_id'])


def _close_error_post(match: Match) -> None:
    """Close the current error episode without touching its Discord post."""
    if match.error_message_id is None:
        return
    match.error_message_id = None
    match.save(update_fields=['error_message_id'])


async def _post_error(bot: commands.Bot, match: Match, channel_id: int,
                      embed: discord.Embed) -> int:
    """Send or update the standalone error post."""
    if match.error_message_id:
        try:
            await discord_api.edit_embed(
                bot, channel_id, match.error_message_id, embed)
        except discord.NotFound:
            pass
        else:
            return match.error_message_id
    message_id = await discord_api.send_embed(bot, channel_id, embed)
    await db.run_db(_store_error_post, match, message_id)
    return message_id


def _store_board(match: Match, message_id: int,
                 needed: set[int]) -> None:
    """Remember the board and the channel join post it came from."""
    fields = ['board_message_id', 'last_needed_seats']
    if match.status == MatchStatus.SETUP and match.message_id != message_id:
        match.message_id = message_id
        fields.append('message_id')
    match.board_message_id = message_id
    match.last_needed_seats = sorted(needed)
    match.save(update_fields=fields)


def _remember_needed(match: Match, needed: set[int]) -> None:
    """Remember the seats that needed to act after an edit."""
    match.last_needed_seats = sorted(needed)
    match.save(update_fields=['last_needed_seats'])


def _store_join(match: Match, message_id: int) -> None:
    """Remember a replacement for the channel join post."""
    match.message_id = message_id
    match.save(update_fields=['message_id'])


def _spectator_id(match: Match) -> int | None:
    """Return the channel post that is separate from the live board."""
    if (match.status == MatchStatus.SETUP or match.thread_missing
            or not match.thread_id or not match.message_id
            or match.message_id == match.board_message_id):
        return None
    return match.message_id


async def _refresh_spectator(bot: commands.Bot, match: Match,
                             embed: discord.Embed) -> int | None:
    """Refresh the channel post as a public, non-interactive board."""
    message_id = _spectator_id(match)
    if message_id is None:
        return None
    try:
        await discord_api.edit_embed(
            bot, match.channel_id, message_id, embed, clear_view=True)
    except discord.NotFound:
        message_id = await discord_api.send_embed(
            bot, match.channel_id, embed)
        await db.run_db(_store_join, match, message_id)
    return message_id


async def _refresh_board_spectator(bot: commands.Bot, match: Match,
                                   embed: discord.Embed) -> None:
    """Keep the channel post current, using the recap once finished."""
    if _spectator_id(match) is None:
        return
    if match.status == MatchStatus.FINISHED:
        embed = await db.run_db(_recap_embed, match)
    await _refresh_spectator(bot, match, embed)


async def _ensure_thread(bot: commands.Bot, match: Match) -> None:
    """Create the setup thread under the channel join post when enabled."""
    message_id = match.message_id or match.board_message_id
    if match.status != MatchStatus.SETUP or match.thread_id or not message_id:
        return
    settings = await db.run_db(guild_games.game_settings, match.guild,
                               match.slug)
    if not settings.thread_enabled:
        return
    try:
        thread = await discord_api.create_thread_from_message(
            bot, match.channel_id, message_id,
            embeds.clip(match.name or definition_for(match).name, 100))
    except (discord.Forbidden, discord.HTTPException):
        logger.exception('Could not create a thread for match %s', match.pk)
        return
    try:
        await db.run_db(matches.attach_thread, match.pk, thread.id)
    except Exception:
        logger.exception('Could not attach thread %s to match %s',
                         thread.id, match.pk)
        try:
            await thread.delete()
        except discord.HTTPException:
            logger.exception('Could not remove unused thread %s', thread.id)


def _set_thread_missing(match: Match, missing: bool) -> None:
    """Remember that a thread is gone or has come back."""
    if match.thread_missing == missing:
        return
    match.thread_missing = missing
    match.save(update_fields=['thread_missing'])


async def _delivery_channel(bot: commands.Bot, match: Match) -> int:
    """Return the live thread, or the parent channel when it is gone."""
    if match.status == MatchStatus.SETUP or not match.thread_id:
        return match.channel_id
    thread = await discord_api.thread_channel(bot, match.thread_id)
    if thread is None:
        await db.run_db(_set_thread_missing, match, True)
        return match.channel_id
    await db.run_db(_set_thread_missing, match, False)
    return thread.id


async def deliver(bot: commands.Bot, message: OutboxMessage) -> None:
    """Send or edit the message one outbox row describes."""
    match = await db.run_db(_match, message.match_id)
    if match is None:
        raise ValueError('The match of this post is gone.')
    if message.kind == outbox.MATCH_STARTED:
        join_id = match.message_id
        if not match.thread_id:
            raise ValueError('The thread of this match is missing.')
        if join_id:
            await discord_api.clear_view(bot, match.channel_id, join_id)
            message.message_ids = [join_id]
        return
    channel_id = await _delivery_channel(bot, match)
    if message.kind == outbox.BOARD_UPDATE:
        try:
            embed = await db.run_db(_board_embed, match)
        except Exception:
            logger.exception('Could not render match %s for Discord', match.pk)
            error = await db.run_db(_error_embed, match)
            message.message_ids = [
                await _post_error(bot, match, channel_id, error)]
            return
        await db.run_db(_close_error_post, match)
        redo = await db.run_db(undo.next_redo_position, match) is not None
        view = views.board_view(match, can_redo=redo)
        needed = await db.run_db(views.needed_seats, match)
        previous = set(match.last_needed_seats or [])
        new = needed - previous
        creation = (await db.run_db(views.creation_mentions, match)
                    if match.board_message_id is None else '')
        started_in_thread = (
            not match.turn_pings
            and match.status == MatchStatus.ACTIVE
            and match.thread_id is not None
            and not match.thread_missing
            and match.board_message_id == match.message_id)
        start = (await db.run_db(views.start_mentions, match)
                 if started_in_thread else '')
        turn = (await db.run_db(views.turn_mentions, match, new)
                if new else '')
        content = ' '.join(part for part in (creation, start, turn) if part)
        if new:
            if match.board_message_id:
                try:
                    await discord_api.delete_message(
                        bot, channel_id, match.board_message_id)
                except discord.NotFound:
                    pass
            message_id = await discord_api.send_embed(
                bot, channel_id, embed, view, content=content or None)
            await db.run_db(_store_board, match, message_id, needed)
            await _ensure_thread(bot, match)
            await _refresh_board_spectator(bot, match, embed)
            message.message_ids = [message_id]
            return
        if match.board_message_id:
            try:
                await discord_api.edit_embed(
                    bot, channel_id, match.board_message_id, embed, view)
            except discord.NotFound:
                pass
            else:
                await db.run_db(_remember_needed, match, needed)
                await _refresh_board_spectator(bot, match, embed)
                message.message_ids = [match.board_message_id]
                return
        message_id = await discord_api.send_embed(
            bot, channel_id, embed, view, content=content or None)
        await db.run_db(_store_board, match, message_id, needed)
        await _ensure_thread(bot, match)
        await _refresh_board_spectator(bot, match, embed)
        message.message_ids = [message_id]
        return
    if message.kind == outbox.MATCH_OVER:
        try:
            embed = await db.run_db(_recap_embed, match)
        except Exception:
            logger.exception('Could not render match %s for Discord', match.pk)
            error = await db.run_db(_error_embed, match)
            message.message_ids = [
                await _post_error(bot, match, channel_id, error)]
            return
        await db.run_db(_close_error_post, match)
        await _refresh_spectator(bot, match, embed)
        message_id = await discord_api.send_embed(
            bot, channel_id, embed)
        message.message_ids = [message_id]
        return
    raise ValueError(f'Unknown outbox kind {message.kind!r}.')


async def run_once(bot: commands.Bot,
                   limit: int = outbox.OUTBOX_BATCH) -> int:
    """Deliver one batch of queued posts and return how many were handled."""
    messages = await db.run_db(outbox.claim_batch, limit=limit)
    for message in messages:
        try:
            await deliver(bot, message)
        except Exception as error:  # noqa: BLE001 - every failure is recorded
            logger.warning('Could not deliver outbox %s: %s', message.pk,
                           error)
            await db.run_db(outbox.mark_failed, message, str(error))
        else:
            await db.run_db(outbox.mark_sent, message, message.message_ids)
    return len(messages)


async def worker_loop(bot: commands.Bot) -> None:
    """Deliver the outbox while the bot stays connected."""
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            await run_once(bot)
        except Exception:  # noqa: BLE001 - the loop must survive a bad tick
            logger.exception('The outbox worker failed')
        await asyncio.sleep(POLL_SECONDS)
