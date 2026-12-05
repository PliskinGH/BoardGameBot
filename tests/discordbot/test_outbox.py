"""Tests for claiming and delivering the outbox."""

import asyncio
from datetime import timedelta
from unittest import mock

import discord
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from bgb_engine.base import OutboxItem
from discordbot import outbox_worker
from games.models import GuildGame, OutboxMessage, OutboxStatus
from games.services import matches, outbox
from tests.discordbot.fakes import (FakeBot, FakeChannel, FakeMessage,
                                    FakeThread, bot_match, setup_match)
from tests.support import NoDiscordMixin


class ClaimTests(NoDiscordMixin, TestCase):
    def setUp(self):
        self.match, _host, _guest = setup_match()
        OutboxMessage.objects.filter(match=self.match).delete()

    def test_a_free_row_is_claimed(self):
        row = outbox.enqueue(self.match)[0]

        [claimed] = outbox.claim_batch()

        self.assertEqual(claimed.pk, row.pk)
        self.assertIsNotNone(claimed.claimed_at)

    def test_a_fresh_claim_is_left_alone(self):
        outbox.enqueue(self.match)
        outbox.claim_batch()

        self.assertEqual(outbox.claim_batch(), [])

    def test_a_stale_claim_is_taken_over(self):
        outbox.enqueue(self.match)
        [claimed] = outbox.claim_batch()
        OutboxMessage.objects.filter(pk=claimed.pk).update(
            claimed_at=timezone.now() - timedelta(
                seconds=outbox.OUTBOX_CLAIM_TIMEOUT_SECONDS + 1))

        [again] = outbox.claim_batch()

        self.assertEqual(again.pk, claimed.pk)

    def test_superseded_rows_are_never_claimed(self):
        outbox.enqueue(self.match)
        outbox.supersede(self.match)

        self.assertEqual(outbox.claim_batch(), [])

    def test_older_board_refreshes_collapse_into_the_newest(self):
        first, second, third = (outbox.enqueue(self.match)[0]
                                for _ in range(3))

        claimed = outbox.claim_batch()

        self.assertEqual([row.pk for row in claimed], [third.pk])
        self.assertEqual(
            OutboxMessage.objects.filter(
                pk__in=[first.pk, second.pk],
                status=OutboxStatus.SUPERSEDED).count(), 2)

    def test_a_failed_row_is_claimed_when_due(self):
        row = outbox.enqueue(self.match)[0]
        OutboxMessage.objects.filter(pk=row.pk).update(
            status=OutboxStatus.FAILED,
            next_attempt_at=timezone.now() - timedelta(seconds=1))

        [claimed] = outbox.claim_batch()

        self.assertEqual(claimed.pk, row.pk)

    def test_a_failed_row_is_not_claimed_before_its_time(self):
        row = outbox.enqueue(self.match)[0]
        OutboxMessage.objects.filter(pk=row.pk).update(
            status=OutboxStatus.FAILED,
            next_attempt_at=timezone.now() + timedelta(minutes=5))

        self.assertEqual(outbox.claim_batch(), [])


class MarkTests(NoDiscordMixin, TestCase):
    def setUp(self):
        self.match, _host, _guest = setup_match()
        OutboxMessage.objects.filter(match=self.match).delete()

    def test_a_failure_schedules_a_retry(self):
        row = outbox.enqueue(self.match)[0]

        outbox.mark_failed(row, 'boom')
        row.refresh_from_db()

        self.assertEqual(row.status, OutboxStatus.FAILED)
        self.assertEqual(row.attempts, 1)
        self.assertIsNotNone(row.next_attempt_at)
        self.assertEqual(row.error, 'boom')

    def test_the_last_failure_gives_the_post_up(self):
        row = outbox.enqueue(self.match)[0]
        OutboxMessage.objects.filter(pk=row.pk).update(
            attempts=outbox.OUTBOX_MAX_ATTEMPTS - 1)
        row.refresh_from_db()

        outbox.mark_failed(row, 'boom')
        row.refresh_from_db()

        self.assertEqual(row.attempts, outbox.OUTBOX_MAX_ATTEMPTS)
        self.assertIsNone(row.next_attempt_at)

    def test_sent_keeps_the_message_ids(self):
        row = outbox.enqueue(self.match)[0]

        outbox.mark_sent(row, [77])
        row.refresh_from_db()

        self.assertEqual(row.status, OutboxStatus.SENT)
        self.assertEqual(row.message_ids, [77])


class _Response:
    status = 404
    reason = 'Not Found'


@override_settings(WEB_BASE_URL='https://example.test')
class DeliveryTests(NoDiscordMixin, TransactionTestCase):
    def setUp(self):
        self.match, self.players = bot_match()
        OutboxMessage.objects.filter(match=self.match).delete()
        self.bot = mock.Mock()

    def _run(self, send, edit, delete=None):
        with mock.patch.object(outbox_worker.discord_api, 'send_embed',
                               send), \
                mock.patch.object(outbox_worker.discord_api, 'edit_embed',
                                  edit), \
                mock.patch.object(outbox_worker.discord_api, 'delete_message',
                                  delete or mock.AsyncMock()):
            return asyncio.run(outbox_worker.run_once(self.bot))

    def test_the_board_is_posted_once_then_edited(self):
        send = mock.AsyncMock(return_value=900)
        edit = mock.AsyncMock()
        delete = mock.AsyncMock()
        outbox.enqueue(self.match)

        self.assertEqual(self._run(send, edit, delete), 1)

        self.match.refresh_from_db()
        self.assertEqual(self.match.board_message_id, 900)
        self.assertEqual(self.match.last_needed_seats,
                         [self.match.active_seat.position])
        send.assert_awaited_once()
        edit.assert_not_awaited()
        delete.assert_not_awaited()

        outbox.enqueue(self.match)
        self.assertEqual(self._run(send, edit, delete), 1)

        self.assertEqual(send.await_count, 1)
        edit.assert_awaited_once()
        self.assertEqual(edit.await_args.args[2], 900)

    def test_starting_a_match_pings_the_first_active_seat(self):
        self.match, host, guest = setup_match()
        matches.join_match(self.match.pk, guest)
        self.bot = FakeBot(FakeChannel(100))
        send = mock.AsyncMock(return_value=900)
        edit = mock.AsyncMock()
        delete = mock.AsyncMock()
        self._run(send, edit, delete)
        send.reset_mock()

        matches.start_match(self.match.pk, host)
        self._run(send, edit, delete)

        self.assertIn('<@42>', send.await_args.kwargs['content'])

    def test_a_new_active_seat_replaces_and_pings(self):
        send = mock.AsyncMock(return_value=901)
        edit = mock.AsyncMock()
        delete = mock.AsyncMock()
        self.match.board_message_id = 900
        self.match.last_needed_seats = [0]
        self.match.save(update_fields=['board_message_id', 'last_needed_seats'])
        self.match.active_seat = self.match.seats.get(position=1)
        self.match.save(update_fields=['active_seat'])
        outbox.enqueue(self.match)

        self.assertEqual(self._run(send, edit, delete), 1)

        self.match.refresh_from_db()
        self.assertEqual(self.match.board_message_id, 901)
        self.assertEqual(self.match.last_needed_seats, [1])
        delete.assert_awaited_once_with(self.bot, self.match.channel_id, 900)
        send.assert_awaited_once()
        self.assertIn('<@43>', send.await_args.kwargs['content'])
        edit.assert_not_awaited()

    def test_turn_pings_off_replaces_without_a_mention(self):
        send = mock.AsyncMock(return_value=903)
        edit = mock.AsyncMock()
        delete = mock.AsyncMock()
        self.match.turn_pings = False
        self.match.board_message_id = 900
        self.match.last_needed_seats = [0]
        self.match.save(update_fields=['turn_pings', 'board_message_id',
                                       'last_needed_seats'])
        self.match.active_seat = self.match.seats.get(position=1)
        self.match.save(update_fields=['active_seat'])
        outbox.enqueue(self.match)

        self.assertEqual(self._run(send, edit, delete), 1)

        self.match.refresh_from_db()
        self.assertEqual(self.match.board_message_id, 903)
        self.assertEqual(self.match.last_needed_seats, [1])
        send.assert_awaited_once()
        self.assertIsNone(send.await_args.kwargs.get('content'))
        delete.assert_awaited_once()
        edit.assert_not_awaited()

    def test_shrinking_the_needed_set_edits_without_a_ping(self):
        send = mock.AsyncMock(return_value=904)
        edit = mock.AsyncMock()
        delete = mock.AsyncMock()
        self.match.board_message_id = 900
        self.match.last_needed_seats = [0, 1]
        self.match.save(update_fields=['board_message_id', 'last_needed_seats'])
        outbox.enqueue(self.match)

        self.assertEqual(self._run(send, edit, delete), 1)

        self.match.refresh_from_db()
        self.assertEqual(self.match.last_needed_seats, [0])
        edit.assert_awaited_once()
        send.assert_not_awaited()
        delete.assert_not_awaited()

    def test_a_deleted_board_is_posted_again_without_a_ping(self):
        send = mock.AsyncMock(return_value=902)
        edit = mock.AsyncMock(
            side_effect=discord.NotFound(_Response(), 'gone'))
        delete = mock.AsyncMock()
        self.match.board_message_id = 900
        self.match.last_needed_seats = [self.match.active_seat.position]
        self.match.save(update_fields=['board_message_id', 'last_needed_seats'])
        outbox.enqueue(self.match)

        self.assertEqual(self._run(send, edit, delete), 1)

        self.match.refresh_from_db()
        self.assertEqual(self.match.board_message_id, 902)
        send.assert_awaited_once()
        self.assertIsNone(send.await_args.kwargs.get('content'))
        delete.assert_not_awaited()

    def test_a_refused_post_is_recorded_for_a_retry(self):
        send = mock.AsyncMock(side_effect=RuntimeError('no channel'))
        edit = mock.AsyncMock()
        row = outbox.enqueue(self.match)[0]

        self._run(send, edit)

        row.refresh_from_db()
        self.assertEqual(row.status, OutboxStatus.FAILED)
        self.assertEqual(row.attempts, 1)
        self.assertIn('no channel', row.error)

    def test_a_render_error_posts_a_standalone_public_error(self):
        send = mock.AsyncMock(return_value=700)
        edit = mock.AsyncMock()
        delete = mock.AsyncMock()
        row = outbox.enqueue(self.match)[0]

        with mock.patch.object(outbox_worker, 'render_model',
                               side_effect=KeyError('vertices')):
            with self.assertLogs('discordbot.outbox_worker', level='ERROR'):
                self.assertEqual(self._run(send, edit, delete), 1)

        self.match.refresh_from_db()
        row.refresh_from_db()
        self.assertEqual(row.status, OutboxStatus.SENT)
        self.assertEqual(self.match.error_message_id, 700)
        self.assertIsNone(self.match.board_message_id)
        send.assert_awaited_once()
        description = send.await_args.args[2].description
        self.assertIn('There is an internal error with the game.', description)
        self.assertIn('Please file a bug report.', description)
        self.assertNotIn('vertices', description)
        self.assertIsNone(send.await_args.kwargs.get('view'))
        edit.assert_not_awaited()
        delete.assert_not_awaited()

    def test_a_second_error_edits_only_the_error_post(self):
        self.match.board_message_id = 900
        self.match.message_id = 800
        self.match.error_message_id = 700
        self.match.last_needed_seats = [0]
        self.match.save(update_fields=['board_message_id', 'message_id',
                                       'error_message_id',
                                       'last_needed_seats'])
        send = mock.AsyncMock(return_value=701)
        edit = mock.AsyncMock()
        row = outbox.enqueue(self.match)[0]

        with mock.patch.object(outbox_worker, 'render_model',
                               side_effect=KeyError('vertices')):
            with self.assertLogs('discordbot.outbox_worker', level='ERROR'):
                self._run(send, edit)

        row.refresh_from_db()
        self.assertEqual(row.status, OutboxStatus.SENT)
        edit.assert_awaited_once()
        self.assertEqual(edit.await_args.args[2], 700)
        send.assert_not_awaited()
        self.match.refresh_from_db()
        self.assertEqual(self.match.board_message_id, 900)
        self.assertEqual(self.match.message_id, 800)
        self.assertEqual(self.match.error_message_id, 700)

    def test_a_successful_render_keeps_the_error_post_and_clears_the_id(self):
        send = mock.AsyncMock(side_effect=[700, 901])
        edit = mock.AsyncMock()
        delete = mock.AsyncMock()
        outbox.enqueue(self.match)

        with mock.patch.object(outbox_worker, 'render_model',
                               side_effect=KeyError('vertices')):
            with self.assertLogs('discordbot.outbox_worker', level='ERROR'):
                self._run(send, edit, delete)

        outbox.enqueue(self.match)
        self._run(send, edit, delete)

        self.match.refresh_from_db()
        self.assertIsNone(self.match.error_message_id)
        self.assertEqual(self.match.board_message_id, 901)
        self.assertEqual(send.await_count, 2)
        edit.assert_not_awaited()
        delete.assert_not_awaited()

    def test_a_new_error_after_success_gets_a_new_post(self):
        send = mock.AsyncMock(side_effect=[700, 901, 702])
        edit = mock.AsyncMock()
        delete = mock.AsyncMock()
        outbox.enqueue(self.match)

        with mock.patch.object(outbox_worker, 'render_model',
                               side_effect=KeyError('vertices')):
            with self.assertLogs('discordbot.outbox_worker', level='ERROR'):
                self._run(send, edit, delete)

        outbox.enqueue(self.match)
        self._run(send, edit, delete)

        outbox.enqueue(self.match)
        with mock.patch.object(outbox_worker, 'render_model',
                               side_effect=KeyError('vertices')):
            with self.assertLogs('discordbot.outbox_worker', level='ERROR'):
                self._run(send, edit, delete)

        self.match.refresh_from_db()
        self.assertEqual(self.match.error_message_id, 702)
        self.assertEqual(send.await_count, 3)
        edit.assert_not_awaited()

    def test_a_failed_error_post_still_retries(self):
        send = mock.AsyncMock(side_effect=RuntimeError('no channel'))
        edit = mock.AsyncMock()
        row = outbox.enqueue(self.match)[0]

        with mock.patch.object(outbox_worker, 'render_model',
                               side_effect=KeyError('vertices')):
            with self.assertLogs('discordbot.outbox_worker', level='ERROR'):
                self._run(send, edit)

        row.refresh_from_db()
        self.assertEqual(row.status, OutboxStatus.FAILED)
        self.assertEqual(row.attempts, 1)

    def test_a_finished_match_posts_a_recap(self):
        send = mock.AsyncMock(return_value=903)
        edit = mock.AsyncMock()
        outbox.enqueue(self.match)
        self._run(send, edit)
        OutboxMessage.objects.filter(match=self.match).delete()
        send.reset_mock()
        edit.reset_mock()

        matches.close_match(self.match.pk, self.players[0])
        self.assertEqual(self._run(send, edit), 2)

        self.assertEqual(send.await_count, 1)
        embed = send.await_args.args[2]
        self.assertIn('Game over.', embed.description)

    def test_the_first_board_pings_the_creation_role_once(self):
        send = mock.AsyncMock(return_value=905)
        edit = mock.AsyncMock()
        self.match.ping_role_id = 55
        self.match.save(update_fields=['ping_role_id'])
        outbox.enqueue(self.match)

        self._run(send, edit)

        self.assertIn('<@&55>', send.await_args.kwargs['content'])
        self.match.refresh_from_db()
        self.assertEqual(self.match.board_message_id, 905)

        self.match.active_seat = self.match.seats.get(position=1)
        self.match.last_needed_seats = [0]
        self.match.save(update_fields=['active_seat', 'last_needed_seats'])
        outbox.enqueue(self.match)
        send.reset_mock()

        self._run(send, edit, mock.AsyncMock())

        self.assertNotIn('<@&55>', send.await_args.kwargs['content'])

    def test_the_join_board_creates_the_setup_thread(self):
        send = mock.AsyncMock(return_value=900)
        edit = mock.AsyncMock()
        self.match, _host, _guest = setup_match()
        OutboxMessage.objects.filter(match=self.match).delete()
        self.match.guild.thread_enabled = True
        self.match.guild.save(update_fields=['thread_enabled'])
        self.bot = FakeBot(FakeChannel(100))
        outbox.enqueue(self.match)

        self._run(send, edit)

        self.match.refresh_from_db()
        self.assertEqual(self.match.message_id, 900)
        self.assertEqual(self.match.thread_id, 1600)
        self.assertEqual(self.match.post_channel_id, 100)

    def test_a_game_override_creates_the_setup_thread(self):
        send = mock.AsyncMock(return_value=900)
        edit = mock.AsyncMock()
        self.match, _host, _guest = setup_match()
        OutboxMessage.objects.filter(match=self.match).delete()
        GuildGame.objects.create(guild=self.match.guild,
                                 slug=self.match.slug, enabled=True,
                                 thread_enabled=True)
        self.bot = FakeBot(FakeChannel(100))
        outbox.enqueue(self.match)

        self._run(send, edit)

        self.match.refresh_from_db()
        self.assertEqual(self.match.thread_id, 1600)

    def test_a_live_thread_receives_the_board(self):
        send = mock.AsyncMock(return_value=906)
        edit = mock.AsyncMock()
        self.match.thread_id = 700
        self.match.save(update_fields=['thread_id'])
        thread = FakeThread(700, parent_id=100)
        self.bot = FakeBot(thread)
        outbox.enqueue(self.match)

        self._run(send, edit)

        self.assertEqual(send.await_args.args[1], 700)
        self.assertEqual(thread.messages, [])

    def test_starting_keeps_the_join_post_and_moves_controls_to_the_thread(self):
        self.match, host, guest = setup_match()
        matches.join_match(self.match.pk, guest)
        OutboxMessage.objects.filter(match=self.match).delete()
        self.match.thread_id = 700
        self.match.message_id = 900
        self.match.board_message_id = 900
        self.match.save(update_fields=[
            'thread_id', 'message_id', 'board_message_id',
        ])
        channel = FakeChannel(100)
        message = FakeMessage(900, parent_id=100)
        channel.by_id[900] = message
        self.bot = FakeBot(channel)
        self.bot.channels[700] = FakeThread(700, parent_id=100)
        send = mock.AsyncMock(return_value=901)
        edit = mock.AsyncMock()
        delete = mock.AsyncMock()

        matches.start_match(self.match.pk, host)
        self._run(send, edit, delete)

        self.assertEqual(message.edits, [{'view': None}])
        self.assertEqual(send.await_args.args[1], 700)
        self.assertIsNotNone(send.await_args.args[3])
        self.assertIn('<@42>', send.await_args.kwargs['content'])
        self.assertEqual(edit.await_args.args[1], 100)
        self.assertTrue(edit.await_args.kwargs['clear_view'])
        delete.assert_awaited_once_with(self.bot, 700, 900)

    def test_a_live_thread_start_pings_everyone_once(self):
        self.match, host, guest = setup_match()
        matches.join_match(self.match.pk, guest)
        OutboxMessage.objects.filter(match=self.match).delete()
        self.match.thread_id = 700
        self.match.message_id = 900
        self.match.board_message_id = 900
        self.match.turn_pings = False
        self.match.save(update_fields=[
            'thread_id', 'message_id', 'board_message_id', 'turn_pings',
        ])
        self.bot = FakeBot(FakeChannel(100))
        self.bot.channels[700] = FakeThread(700, parent_id=100)
        send = mock.AsyncMock(return_value=901)
        edit = mock.AsyncMock()
        delete = mock.AsyncMock()

        matches.start_match(self.match.pk, host)
        self._run(send, edit, delete)

        content = send.await_args.kwargs['content']
        self.assertIn('<@42>', content)
        self.assertIn('<@43>', content)
        self.assertIn('The match has started in this thread.', content)
        self.match.refresh_from_db()
        self.assertEqual(self.match.board_message_id, 901)
        self.assertNotEqual(self.match.board_message_id, self.match.message_id)

        self.match.active_seat = self.match.seats.get(position=1)
        self.match.last_needed_seats = [0]
        self.match.save(update_fields=['active_seat', 'last_needed_seats'])
        send.reset_mock()
        edit.reset_mock()
        delete.reset_mock()
        outbox.enqueue(self.match)

        self._run(send, edit, delete)

        self.assertIsNone(send.await_args.kwargs.get('content'))

    def test_a_started_match_clears_only_the_join_controls(self):
        self.match.thread_id = 700
        self.match.message_id = 900
        self.match.save(update_fields=['thread_id', 'message_id'])
        channel = FakeChannel(100)
        message = FakeMessage(900, parent_id=100)
        channel.by_id[900] = message
        self.bot = FakeBot(channel)
        outbox.enqueue(self.match, [
            OutboxItem(kind=outbox.MATCH_STARTED, payload={}),
        ], update_board=False)

        self._run(mock.AsyncMock(), mock.AsyncMock())

        self.assertEqual(message.edits, [{'view': None}])

    def test_a_thread_board_update_refreshes_the_channel_post(self):
        self.match.thread_id = 700
        self.match.message_id = 900
        self.match.board_message_id = 906
        self.match.last_needed_seats = [self.match.active_seat.position]
        self.match.save(update_fields=[
            'thread_id', 'message_id', 'board_message_id', 'last_needed_seats',
        ])
        channel = FakeChannel(100)
        thread = FakeThread(700, parent_id=100)
        self.bot = FakeBot(channel)
        self.bot.channels[700] = thread
        send = mock.AsyncMock()
        edit = mock.AsyncMock()
        outbox.enqueue(self.match)

        self._run(send, edit)

        self.assertEqual(edit.await_count, 2)
        board_call = edit.await_args_list[0]
        join_call = edit.await_args_list[1]
        self.assertEqual(board_call.args[1], 700)
        self.assertEqual(board_call.args[2], 906)
        self.assertIsNotNone(board_call.args[4])
        self.assertEqual(join_call.args[1], 100)
        self.assertEqual(join_call.args[2], 900)
        self.assertTrue(join_call.kwargs['clear_view'])
        send.assert_not_awaited()

    def test_a_deleted_channel_post_is_reposted_without_controls(self):
        self.match.thread_id = 700
        self.match.message_id = 900
        self.match.board_message_id = 906
        self.match.last_needed_seats = [self.match.active_seat.position]
        self.match.save(update_fields=[
            'thread_id', 'message_id', 'board_message_id', 'last_needed_seats',
        ])
        channel = FakeChannel(100)
        self.bot = FakeBot(channel)
        self.bot.channels[700] = FakeThread(700, parent_id=100)
        send = mock.AsyncMock(return_value=910)
        edit = mock.AsyncMock()

        async def edit_or_miss(*args, **kwargs):
            if args[1] == 100:
                raise discord.NotFound(_Response(), 'gone')

        edit.side_effect = edit_or_miss
        outbox.enqueue(self.match)

        self._run(send, edit)

        self.match.refresh_from_db()
        self.assertEqual(self.match.message_id, 910)
        self.assertEqual(send.await_args.args[1], 100)
        self.assertNotIn('view', send.await_args.kwargs)

    def test_a_finished_thread_match_recaps_in_the_channel_post(self):
        self.match.thread_id = 700
        self.match.message_id = 900
        self.match.board_message_id = 906
        self.match.last_needed_seats = [self.match.active_seat.position]
        self.match.save(update_fields=[
            'thread_id', 'message_id', 'board_message_id', 'last_needed_seats',
        ])
        channel = FakeChannel(100)
        self.bot = FakeBot(channel)
        self.bot.channels[700] = FakeThread(700, parent_id=100)
        send = mock.AsyncMock(return_value=911)
        edit = mock.AsyncMock()

        matches.close_match(self.match.pk, self.players[0])
        self._run(send, edit)

        channel_calls = [call for call in edit.await_args_list
                         if call.args[1] == 100]
        self.assertTrue(channel_calls)
        self.assertIn('Game over.', channel_calls[-1].args[3].description)
        self.assertTrue(channel_calls[-1].kwargs['clear_view'])
        self.assertEqual(send.await_args.args[1], 700)

    def test_a_deleted_thread_falls_back_without_clearing_it(self):
        send = mock.AsyncMock(return_value=907)
        edit = mock.AsyncMock()
        self.match.thread_id = 700
        self.match.save(update_fields=['thread_id'])
        self.bot = FakeBot(FakeChannel(100))
        outbox.enqueue(self.match)

        self._run(send, edit)

        self.assertEqual(send.await_args.args[1], 100)
        self.match.refresh_from_db()
        self.assertEqual(self.match.thread_id, 700)
        self.assertTrue(self.match.thread_missing)

    def test_an_archived_thread_is_reopened_before_posting(self):
        send = mock.AsyncMock(return_value=908)
        edit = mock.AsyncMock()
        self.match.thread_id = 700
        self.match.save(update_fields=['thread_id'])
        thread = FakeThread(700, parent_id=100)
        thread.archived = True
        self.bot = FakeBot(thread)
        outbox.enqueue(self.match)

        self._run(send, edit)

        self.assertEqual(send.await_args.args[1], 700)
        self.assertFalse(thread.archived)

