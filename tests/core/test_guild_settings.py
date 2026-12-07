"""Tests for the guild settings page."""

from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from core import discord_api
from core.models import Guild, Player
from core.services import permissions
from games.models import GuildGame
from tests.support import NoNetworkMixin


@override_settings(DISCORD_CLIENT_ID='cid')
class GuildSettingsTests(NoNetworkMixin, TestCase):
    def setUp(self):
        self.player = Player.objects.create_user(
            username='manager', discord_user_id=42)
        self.client.force_login(self.player)
        session = self.client.session
        session[discord_api.GUILDS_SESSION_KEY] = [
            {'id': 7, 'name': 'Seven',
             'permissions': discord_api.MANAGE_GUILD}]
        session.save()
        self.guild = Guild.objects.create(discord_id=7, name='Seven')

    def test_a_manager_can_open_the_settings_page(self):
        with mock.patch.object(
                discord_api, 'fetch_bot_channels',
                return_value=[{'id': 200, 'label': '#games'}]), \
                mock.patch.object(
                    discord_api, 'fetch_bot_roles',
                    return_value=[{'id': 300, 'label': '@players'}]):
            response = self.client.get(
                reverse('core:guild_settings', args=[7]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Server settings')
        self.assertContains(response, 'bgb-breadcrumb')
        self.assertContains(response, 'Where new matches are played')
        self.assertContains(response, 'No channel is configured.')
        self.assertContains(response, 'No ping role is configured.')

    def test_configured_defaults_are_shown(self):
        self.guild.default_channel_id = 200
        self.guild.default_ping_role_id = 300
        self.guild.save(update_fields=[
            'default_channel_id', 'default_ping_role_id'])
        with mock.patch.object(
                discord_api, 'fetch_bot_channels',
                return_value=[{'id': 200, 'label': '#games'}]), \
                mock.patch.object(
                    discord_api, 'fetch_bot_roles',
                    return_value=[{'id': 300, 'label': '@players'}]):
            response = self.client.get(
                reverse('core:guild_settings', args=[7]))

        self.assertContains(response, 'Default channel: #games')
        self.assertContains(response, 'Default ping: @players')

    def test_a_plain_member_cannot_open_the_settings_page(self):
        session = self.client.session
        session[discord_api.GUILDS_SESSION_KEY] = [
            {'id': 7, 'name': 'Seven', 'permissions': 0}]
        session.save()

        response = self.client.get(reverse('core:guild_settings', args=[7]))

        self.assertEqual(response.status_code, 403)

    def test_a_session_manager_creates_a_missing_guild_row(self):
        guild = Guild.objects.get(discord_id=7)
        guild.delete()

        with mock.patch.object(
                discord_api, 'fetch_bot_channels', return_value=[]), \
                mock.patch.object(discord_api, 'fetch_bot_roles',
                                  return_value=[]):
            response = self.client.get(
                reverse('core:guild_settings', args=[7]))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(Guild.objects.filter(discord_id=7).exists())
        self.assertTrue(permissions.is_guild_manager(
            Guild.objects.get(discord_id=7), self.player))

    def test_a_channel_can_be_set_and_cleared(self):
        with mock.patch.object(
                discord_api, 'fetch_bot_channels',
                return_value=[{'id': 200, 'label': '#games'}]):
            response = self.client.post(
                reverse('core:guild_setting_channel', args=[7]),
                {'channel_id': '200'})

        self.assertRedirects(
            response, reverse('core:guild_settings', args=[7]),
            fetch_redirect_response=False)
        self.guild.refresh_from_db()
        self.assertEqual(self.guild.default_channel_id, 200)

        self.client.post(reverse('core:guild_setting_channel', args=[7]),
                         {'action': 'clear'})
        self.guild.refresh_from_db()
        self.assertIsNone(self.guild.default_channel_id)

    def test_a_ping_role_can_be_set_and_cleared(self):
        with mock.patch.object(
                discord_api, 'fetch_bot_roles',
                return_value=[{'id': 300, 'label': '@players'}]):
            self.client.post(reverse('core:guild_setting_ping', args=[7]),
                             {'role_id': '300'})

        self.guild.refresh_from_db()
        self.assertEqual(self.guild.default_ping_role_id, 300)

        self.client.post(reverse('core:guild_setting_ping', args=[7]),
                         {'action': 'clear'})
        self.guild.refresh_from_db()
        self.assertIsNone(self.guild.default_ping_role_id)

    def test_blank_pickers_clear_the_defaults(self):
        self.guild.default_channel_id = 200
        self.guild.default_ping_role_id = 300
        self.guild.save(update_fields=[
            'default_channel_id', 'default_ping_role_id'])

        with mock.patch.object(
                discord_api, 'fetch_bot_channels',
                return_value=[{'id': 200, 'label': '#games'}]), \
                mock.patch.object(
                    discord_api, 'fetch_bot_roles',
                    return_value=[{'id': 300, 'label': '@players'}]):
            self.client.post(
                reverse('core:guild_setting_channel', args=[7]),
                {'channel_id': ''})
            self.client.post(reverse('core:guild_setting_ping', args=[7]),
                             {'role_id': ''})

        self.guild.refresh_from_db()
        self.assertIsNone(self.guild.default_channel_id)
        self.assertIsNone(self.guild.default_ping_role_id)

    def test_threads_can_be_disabled_and_enabled(self):
        self.client.post(reverse('core:guild_setting_thread', args=[7]), {})

        self.guild.refresh_from_db()
        self.assertFalse(self.guild.thread_enabled)

        self.client.post(reverse('core:guild_setting_thread', args=[7]),
                         {'enabled': 'on'})

        self.guild.refresh_from_db()
        self.assertTrue(self.guild.thread_enabled)

    def test_a_missing_bot_shows_the_invite(self):
        with mock.patch.object(
                discord_api, 'fetch_bot_channels',
                side_effect=discord_api.BotNotInServer('/channels')):
            response = self.client.get(
                reverse('core:guild_settings', args=[7]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'no longer in this server')
        self.assertContains(response, 'Invite the bot')

    def test_the_games_are_disabled_by_default(self):
        with mock.patch.object(
                discord_api, 'fetch_bot_channels', return_value=[]), \
                mock.patch.object(discord_api, 'fetch_bot_roles',
                                  return_value=[]):
            response = self.client.get(
                reverse('core:guild_settings', args=[7]))

        self.assertContains(response, 'No game is available')
        self.assertContains(response, 'Disabled')

    def test_a_game_can_be_enabled_from_the_settings_page(self):
        response = self.client.post(
            reverse('core:guild_setting_games', args=[7]),
            {'games': ['card-sample-game']})

        self.assertRedirects(
            response, reverse('core:guild_settings', args=[7]),
            fetch_redirect_response=False)
        self.assertTrue(GuildGame.objects.get(
            guild=self.guild, slug='card-sample-game').enabled)

    def test_the_guild_public_display_can_be_set(self):
        self.client.post(
            reverse('core:guild_setting_public', args=[7]),
            {'enabled': 'on'})

        self.guild.refresh_from_db()
        self.assertTrue(self.guild.public_display)

    def test_a_game_settings_page_can_set_a_channel(self):
        with mock.patch.object(
                discord_api, 'fetch_bot_channels',
                return_value=[{'id': 200, 'label': '#games'}]), \
                mock.patch.object(discord_api, 'fetch_bot_roles',
                                  return_value=[]):
            response = self.client.get(
                reverse('core:guild_game_settings',
                        args=[7, 'card-sample-game']))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Card Sample Game')

        with mock.patch.object(
                discord_api, 'fetch_bot_channels',
                return_value=[{'id': 200, 'label': '#games'}]):
            self.client.post(
                reverse('core:guild_game_setting_channel',
                        args=[7, 'card-sample-game']),
                {'channel_id': '200'})

        row = GuildGame.objects.get(guild=self.guild,
                                    slug='card-sample-game')
        self.assertEqual(row.default_channel_id, 200)

    def test_a_game_public_override_can_be_set(self):
        self.client.post(
            reverse('core:guild_game_setting_public',
                    args=[7, 'card-sample-game']),
            {'enabled': 'on'})

        row = GuildGame.objects.get(guild=self.guild,
                                    slug='card-sample-game')
        self.assertTrue(row.public_display)
