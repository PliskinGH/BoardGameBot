"""Tests for the server home and match list pages."""

from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from core import discord_api
from core.constants import LIST_PAGE_SIZE
from core.services import permissions
from games.models import Match, Seat
from games.services import matches
from tests.factories import make_guild, make_player


class HomePageTests(TestCase):
    def setUp(self):
        self.guild = make_guild(discord_id=11, name='Alpha')
        self.player = make_player('webuser')
        self.client.force_login(self.player)
        self.bot_guilds_patch = mock.patch.object(
            discord_api, 'bot_guild_ids', return_value=None)
        self.bot_guilds = self.bot_guilds_patch.start()
        self.addCleanup(self.bot_guilds_patch.stop)

    def _session(self, guilds):
        session = self.client.session
        session[discord_api.GUILDS_SESSION_KEY] = guilds
        session.save()

    @override_settings(DISCORD_CLIENT_ID='client-id')
    def test_a_managed_server_gets_an_invite(self):
        self._session([{'id': 11, 'name': 'Alpha',
                        'permissions': discord_api.MANAGE_GUILD}])

        response = self.client.get(reverse('core:home'))

        self.assertContains(response, 'Alpha')
        self.assertContains(response, 'Settings')
        self.assertContains(response, 'Invite the bot')
        self.assertContains(response, 'guild_id=11')
        self.assertContains(response, str(discord_api.BOT_PERMISSIONS))

    def test_a_server_the_player_does_not_manage_gets_none(self):
        self._session([{'id': 12, 'name': 'Beta', 'permissions': 0}])

        response = self.client.get(reverse('core:home'))

        self.assertNotContains(response, 'guild_id=12')
        self.assertNotContains(response, 'Beta')
        self.assertContains(response, 'You manage no server')

    def test_a_server_the_bot_uses_is_marked(self):
        self._session([{'id': 11, 'name': 'Alpha',
                        'permissions': discord_api.MANAGE_GUILD}])
        self.bot_guilds.return_value = {11}

        response = self.client.get(reverse('core:home'))

        self.assertContains(response, 'Bot added')
        self.assertNotContains(response, 'Invite the bot')

    @override_settings(DISCORD_CLIENT_ID='client-id')
    def test_a_server_without_the_bot_still_gets_an_invite(self):
        self._session([{'id': 11, 'name': 'Alpha',
                        'permissions': discord_api.MANAGE_GUILD}])
        self.bot_guilds.return_value = set()

        response = self.client.get(reverse('core:home'))

        self.assertContains(response, 'Invite the bot')
        self.assertContains(response, 'guild_id=11')

    def test_the_home_page_lists_only_servers(self):
        response = self.client.get(reverse('core:home'))

        self.assertContains(response, 'Your servers')
        self.assertNotContains(response, 'Your matches')

    def test_an_old_session_is_told_to_log_in_again(self):
        self._session([])

        response = self.client.get(reverse('core:home'))

        self.assertContains(response, 'Log out and back in')

    @override_settings(DISCORD_CLIENT_ID=None)
    def test_an_unconfigured_bot_shows_no_invite(self):
        self._session([{'id': 11, 'name': 'Alpha',
                        'permissions': discord_api.MANAGE_GUILD}])

        response = self.client.get(reverse('core:home'))

        self.assertNotContains(response, 'oauth2/authorize')
        self.assertContains(response, 'Alpha')

    def test_a_guardian_manager_sees_the_server(self):
        permissions.grant_manager(self.guild, self.player)

        response = self.client.get(reverse('core:home'))

        self.assertContains(response, 'Alpha')
        self.assertContains(response, 'Bot added')
        self.assertNotContains(response, 'Log out and back in')

    def test_a_guardian_manager_does_not_see_another_server(self):
        other = make_guild(discord_id=12, name='Beta')
        permissions.grant_manager(other, self.player)

        response = self.client.get(reverse('core:home'))

        self.assertContains(response, 'Beta')
        self.assertNotContains(response, 'Alpha')

    def test_the_same_server_is_listed_once(self):
        self._session([{'id': 11, 'name': 'Alpha',
                        'permissions': discord_api.MANAGE_GUILD}])
        permissions.grant_manager(self.guild, self.player)

        content = self.client.get(reverse('core:home')).content.decode()

        self.assertEqual(content.count('Alpha'), 1)

    def test_a_superuser_sees_every_known_server(self):
        make_guild(discord_id=12, name='Beta')
        self.player.is_superuser = True
        self.player.save(update_fields=['is_superuser'])

        response = self.client.get(reverse('core:home'))

        self.assertContains(response, 'Alpha')
        self.assertContains(response, 'Beta')

    def test_the_servers_are_sorted_by_name(self):
        self._session([
            {'id': 11, 'name': 'Zulu',
             'permissions': discord_api.MANAGE_GUILD},
            {'id': 12, 'name': 'alpha',
             'permissions': discord_api.MANAGE_GUILD}])

        content = self.client.get(reverse('core:home')).content.decode()

        self.assertLess(content.index('alpha'), content.index('Zulu'))

    def test_the_servers_are_paginated(self):
        for index in range(LIST_PAGE_SIZE + 1):
            guild = make_guild(discord_id=100 + index,
                               name=f'Server {index:02d}')
            permissions.grant_manager(guild, self.player)

        first = self.client.get(reverse('core:home'))

        self.assertEqual(len(first.context['managed_guilds']), LIST_PAGE_SIZE)
        self.assertTrue(first.context['page_obj'].has_next())
        self.assertContains(first, 'Server 00')
        self.assertContains(first, 'href="?page=2"')
        self.assertNotContains(first, f'Server {LIST_PAGE_SIZE:02d}')

        second = self.client.get(reverse('core:home'), {'page': 2})

        self.assertEqual(len(second.context['managed_guilds']), 1)
        self.assertContains(second, f'Server {LIST_PAGE_SIZE:02d}')
        self.assertContains(second, 'href="?page=1"')

    def test_an_invalid_server_page_falls_back(self):
        first = self.client.get(reverse('core:home'), {'page': 'soon'})

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.context['page_obj'].number, 1)

        last = self.client.get(reverse('core:home'), {'page': '99'})

        self.assertEqual(last.status_code, 200)
        self.assertEqual(
            last.context['page_obj'].number,
            last.context['page_obj'].paginator.num_pages)

    def test_the_navbar_links_to_both_pages(self):
        response = self.client.get(reverse('core:home'))

        self.assertContains(response,
                            f'href="{reverse("core:home")}"')
        self.assertContains(response,
                            f'href="{reverse("core:matches")}"')
        self.assertContains(response, 'Servers')
        self.assertContains(response, 'Matches')


class MatchListPageTests(TestCase):
    def setUp(self):
        self.guild = make_guild(discord_id=11, name='Alpha')
        self.player = make_player('webuser')
        self.client.force_login(self.player)

    def _match(self, index):
        match = Match.objects.create(
            guild=self.guild, host=self.player, channel_id=1,
            slug='card-sample-game', name=f'Match {index:02d}', seed=index)
        Seat.objects.create(match=match, player=self.player, position=0)
        return match

    def test_the_match_list_shows_a_match_without_its_game(self):
        match = matches.create_match(
            guild=self.guild, channel_id=1, slug='card-sample-game',
            player=self.player, options={'deck_rounds': 1})
        match.slug = 'missing-game'
        match.save(update_fields=['slug'])

        response = self.client.get(reverse('core:matches'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'missing-game')

    def test_the_match_list_lists_only_matches(self):
        self._match(1)

        response = self.client.get(reverse('core:matches'))

        self.assertContains(response, 'Your matches')
        self.assertNotContains(response, 'Your servers')

    def test_a_match_row_uses_the_game_name(self):
        matches.create_match(
            guild=self.guild, channel_id=1, slug='card-sample-game',
            player=self.player, options={'deck_rounds': 1})

        response = self.client.get(reverse('core:matches'))

        self.assertContains(response, 'Card Sample Game')
        self.assertNotContains(response, 'card-sample-game #')

    def test_the_matches_are_paginated(self):
        for index in range(LIST_PAGE_SIZE + 1):
            self._match(index)

        first = self.client.get(reverse('core:matches'))

        self.assertEqual(len(first.context['matches']), LIST_PAGE_SIZE)
        self.assertTrue(first.context['page_obj'].has_next())
        self.assertContains(first, 'href="?page=2"')

        second = self.client.get(reverse('core:matches'), {'page': 2})

        self.assertEqual(len(second.context['matches']), 1)
        self.assertContains(second, 'href="?page=1"')

    def test_an_invalid_match_page_falls_back(self):
        first = self.client.get(reverse('core:matches'), {'page': 'soon'})

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.context['page_obj'].number, 1)

        last = self.client.get(reverse('core:matches'), {'page': '99'})

        self.assertEqual(last.status_code, 200)
        self.assertEqual(
            last.context['page_obj'].number,
            last.context['page_obj'].paginator.num_pages)

    def test_replay_and_sandbox_matches_are_hidden(self):
        replay = self._match(1)
        replay.is_replay = True
        replay.save(update_fields=['is_replay'])
        sandbox = self._match(2)
        sandbox.is_sandbox = True
        sandbox.save(update_fields=['is_sandbox'])

        response = self.client.get(reverse('core:matches'))

        self.assertNotContains(response, 'Match 01')
        self.assertNotContains(response, 'Match 02')
