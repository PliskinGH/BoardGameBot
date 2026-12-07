"""Tests for real-time match notifications and WebSocket access."""

import asyncio
import json
from unittest import mock

from asgiref.testing import ApplicationCommunicator
from channels.layers import get_channel_layer
from django.test import SimpleTestCase, TestCase, override_settings

from board.consumers import MatchConsumer, _can_connect
from games.services import notifier
from tests.factories import make_guild, make_player, started_match


class MatchConsumerAccessTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.visitor = make_player('visitor')

    def test_private_match_refuses_anonymous_connection(self):
        allowed = _can_connect(
            self.match.pk,
            mock.MagicMock(is_authenticated=False),
        )
        self.assertFalse(allowed)

    def test_public_match_accepts_anonymous_connection(self):
        self.match.guild.public_display = True
        self.match.guild.save(update_fields=['public_display'])

        allowed = _can_connect(
            self.match.pk,
            mock.MagicMock(is_authenticated=False),
        )
        self.assertTrue(allowed)

    def test_authenticated_player_can_connect_to_private_match(self):
        allowed = _can_connect(
            self.match.pk,
            mock.MagicMock(is_authenticated=True),
        )
        self.assertTrue(allowed)

    def test_unknown_match_refuses_connection(self):
        allowed = _can_connect(
            999999,
            mock.MagicMock(is_authenticated=True),
        )
        self.assertFalse(allowed)

    def test_replay_rows_refuse_connection(self):
        self.match.is_replay = True
        self.match.save(update_fields=['is_replay'])

        allowed = _can_connect(
            self.match.pk,
            mock.MagicMock(is_authenticated=True, is_superuser=True),
        )

        self.assertFalse(allowed)

    @override_settings(DEBUG=False)
    def test_sandbox_rows_admit_only_a_superuser(self):
        self.match.is_sandbox = True
        self.match.save(update_fields=['is_sandbox'])

        allowed = _can_connect(
            self.match.pk,
            mock.MagicMock(is_authenticated=True, is_superuser=True),
        )
        refused = _can_connect(
            self.match.pk,
            mock.MagicMock(is_authenticated=True, is_superuser=False),
        )

        self.assertTrue(allowed)
        self.assertFalse(refused)


@override_settings(CHANNEL_LAYERS={
    'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'},
})
class MatchConsumerSocketTests(SimpleTestCase):
    @mock.patch('board.consumers._can_connect_async',
                new_callable=mock.AsyncMock)
    async def test_a_group_message_reaches_the_socket(self, can_connect):
        can_connect.return_value = True
        communicator = ApplicationCommunicator(
            MatchConsumer.as_asgi(),
            {
                'type': 'websocket',
                'path': '/ws/matches/2/',
                'headers': [],
                'query_string': b'',
                'subprotocols': [],
                'url_route': {
                    'args': (),
                    'kwargs': {'pk': 2},
                },
                'user': mock.MagicMock(is_authenticated=True),
            },
        )

        await communicator.send_input({'type': 'websocket.connect'})
        self.assertEqual(
            (await communicator.receive_output())['type'],
            'websocket.accept',
        )

        await get_channel_layer().group_send(
            notifier.match_group(2),
            {'type': 'match.changed', 'version': 7},
        )
        event = await communicator.receive_output()
        self.assertEqual(event['type'], 'websocket.send')
        self.assertEqual(
            json.loads(event['text']),
            {'type': 'match.changed', 'version': 7},
        )

        await communicator.send_input({
            'type': 'websocket.disconnect',
            'code': 1000,
        })
        await communicator.wait()


class MatchConsumerHeartbeatTests(SimpleTestCase):
    def setUp(self):
        self.consumer = MatchConsumer()
        self.consumer.group_name = 'match_1'
        self.consumer.channel_name = 'test-channel'
        self.consumer.channel_layer = mock.Mock()
        self.consumer.channel_layer.group_add = mock.AsyncMock()
        self.consumer.close = mock.AsyncMock()

    async def test_a_failed_group_refresh_closes_the_socket(self):
        self.consumer.channel_layer.group_add.side_effect = RuntimeError(
            'redis down')

        with (
            mock.patch('board.consumers.GROUP_REFRESH_SECONDS', 0),
            mock.patch('board.consumers.logger'),
        ):
            await self.consumer._keep_group()

        self.consumer.close.assert_awaited_once()

    async def test_a_hung_group_refresh_closes_the_socket(self):
        async def hang(*args, **kwargs):
            await asyncio.sleep(60)

        self.consumer.channel_layer.group_add.side_effect = hang

        with (
            mock.patch('board.consumers.GROUP_REFRESH_SECONDS', 0),
            mock.patch('board.consumers.GROUP_REFRESH_TIMEOUT', 0.01),
            mock.patch('board.consumers.logger'),
        ):
            await self.consumer._keep_group()

        self.consumer.close.assert_awaited_once()

    async def test_disconnect_cancels_the_heartbeat(self):
        heartbeat = asyncio.create_task(asyncio.sleep(60))
        self.consumer._heartbeat = heartbeat
        self.consumer.channel_layer.group_discard = mock.AsyncMock()

        await self.consumer.disconnect(1000)

        self.assertTrue(heartbeat.cancelled())
        self.consumer.channel_layer.group_discard.assert_awaited_once()


class MatchNotifierTests(TestCase):
    def test_match_group_name_is_valid_for_channels(self):
        layer = get_channel_layer()
        self.assertIsNotNone(layer)
        self.assertTrue(layer.require_valid_group_name(
            notifier.match_group(42)))

    @mock.patch('games.services.notifier.async_to_sync')
    @mock.patch('games.services.notifier.get_channel_layer')
    def test_game_changed_sends_version_to_match_group(
            self, get_channel_layer, async_to_sync):
        layer = mock.MagicMock()
        get_channel_layer.return_value = layer
        sender = mock.MagicMock()
        async_to_sync.return_value = sender

        notifier.game_changed(42, 7)

        async_to_sync.assert_called_once_with(layer.group_send)
        sender.assert_called_once_with(
            'match_42',
            {'type': 'match.changed', 'version': 7},
        )

    @mock.patch('games.services.notifier.get_channel_layer',
                return_value=None)
    def test_game_changed_is_safe_without_a_channel_layer(
            self, get_channel_layer):
        notifier.game_changed(42, 7)
