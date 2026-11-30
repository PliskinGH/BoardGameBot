"""Tests for per-server game availability and default overrides."""

from django.test import TestCase

from games.models import GuildGame
from games.services import guild_games
from games.services.errors import GameUnavailable, UnknownGame
from tests.factories import make_guild


class GuildGameTests(TestCase):
    def setUp(self):
        self.guild = make_guild()

    def test_no_game_is_available_by_default(self):
        self.assertEqual(guild_games.available_slugs(self.guild), [])

    def test_enabling_a_game_makes_it_available(self):
        guild_games.set_enabled(self.guild, 'card-sample-game', True)

        self.assertEqual(guild_games.available_slugs(self.guild),
                         ['card-sample-game'])

    def test_disabling_a_game_removes_it(self):
        guild_games.set_enabled(self.guild, 'card-sample-game', True)
        guild_games.set_enabled(self.guild, 'card-sample-game', False)

        self.assertEqual(guild_games.available_slugs(self.guild), [])

    def test_configuring_settings_does_not_enable_a_game(self):
        guild_games.set_channel(self.guild, 'card-sample-game', 200)

        row = GuildGame.objects.get(guild=self.guild,
                                    slug='card-sample-game')
        self.assertFalse(row.enabled)
        self.assertEqual(row.default_channel_id, 200)
        self.assertEqual(guild_games.available_slugs(self.guild), [])

    def test_effective_settings_fall_back_to_the_guild(self):
        self.guild.default_channel_id = 100
        self.guild.default_ping_role_id = 200
        self.guild.thread_enabled = False
        self.guild.public_display = True
        self.guild.save()

        settings = guild_games.game_settings(self.guild,
                                             'card-sample-game')

        self.assertEqual(settings.channel_id, 100)
        self.assertEqual(settings.ping_role_id, 200)
        self.assertFalse(settings.thread_enabled)
        self.assertTrue(settings.public_display)

    def test_overrides_win_over_the_guild(self):
        self.guild.default_channel_id = 100
        self.guild.thread_enabled = False
        self.guild.public_display = False
        self.guild.save()
        guild_games.set_channel(self.guild, 'card-sample-game', 300)
        guild_games.set_ping(self.guild, 'card-sample-game', 400)
        guild_games.set_thread(self.guild, 'card-sample-game', True)
        guild_games.set_public_display(self.guild, 'card-sample-game', True)

        settings = guild_games.game_settings(self.guild,
                                             'card-sample-game')

        self.assertEqual(settings.channel_id, 300)
        self.assertEqual(settings.ping_role_id, 400)
        self.assertTrue(settings.thread_enabled)
        self.assertTrue(settings.public_display)

    def test_set_selection_stores_the_enabled_games(self):
        guild_games.set_selection(self.guild, ['card-sample-game'])

        self.assertEqual(guild_games.available_slugs(self.guild),
                         ['card-sample-game'])
        self.assertTrue(GuildGame.objects.get(
            guild=self.guild, slug='card-sample-game').enabled)

    def test_reset_deletes_every_row(self):
        guild_games.set_enabled(self.guild, 'card-sample-game', True)
        guild_games.set_channel(self.guild, 'grid-sample-game', 300)

        guild_games.reset(self.guild)

        self.assertFalse(GuildGame.objects.filter(guild=self.guild).exists())
        self.assertEqual(guild_games.available_slugs(self.guild), [])

    def test_require_available_refuses_unknown_and_disabled_games(self):
        with self.assertRaises(UnknownGame):
            guild_games.require_available(self.guild, 'nope')
        with self.assertRaises(GameUnavailable):
            guild_games.require_available(self.guild, 'card-sample-game')

        guild_games.set_enabled(self.guild, 'card-sample-game', True)

        guild_games.require_available(self.guild, 'card-sample-game')