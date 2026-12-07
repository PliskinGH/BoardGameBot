"""Tests for the superuser-only imported-replay library."""

from django.test import TestCase, override_settings
from django.urls import reverse

from games.models import Match
from games.services.bundles import export_match, import_match
from tests.factories import (make_guild, make_player, play_first,
                             started_match)


def replay_list_url():
    return reverse('board:replay_list')


def replay_url(match):
    return reverse('board:match_replay', args=[match.pk])


class ReplayListTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.match = play_first(self.match, self.players[0])
        self.admin = make_player('replay-admin')
        self.admin.is_superuser = True
        self.admin.is_staff = True
        self.admin.save(update_fields=['is_superuser', 'is_staff'])
        self.imported = import_match(
            export_match(self.match), guild=make_guild(), owner=self.admin)

    @override_settings(DEBUG=False)
    def test_a_superuser_can_open_without_debug(self):
        self.client.force_login(self.admin)

        self.assertEqual(self.client.get(replay_list_url()).status_code, 200)

    @override_settings(DEBUG=True)
    def test_a_superuser_is_required(self):
        self.client.force_login(self.players[0])

        self.assertEqual(self.client.get(replay_list_url()).status_code, 404)

    @override_settings(DEBUG=True)
    def test_the_list_shows_imported_replays(self):
        self.client.force_login(self.admin)

        response = self.client.get(replay_list_url())

        imported_title = response.context['rows'][0]['match_title']
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, imported_title)
        self.assertContains(response, replay_url(self.imported))
        self.assertContains(response, reverse('board:match_import'))
        self.assertContains(response, 'bgb-breadcrumb')
        self.assertNotContains(response, replay_url(self.match))

    @override_settings(DEBUG=True)
    def test_the_empty_state_links_to_import(self):
        Match.objects.filter(is_replay=True).delete()
        self.client.force_login(self.admin)

        response = self.client.get(replay_list_url())

        self.assertContains(response, 'No imported replays yet.')
        self.assertContains(response, reverse('board:match_import'))

    @override_settings(DEBUG=True)
    def test_the_list_is_paginated(self):
        guild = make_guild()
        for index in range(25):
            Match.objects.create(
                guild=guild, host=self.admin, channel_id=0,
                slug='card-sample-game', name=f'Replay {index}',
                seed=index, is_replay=True)
        self.client.force_login(self.admin)

        first = self.client.get(replay_list_url())
        second = self.client.get(replay_list_url(), {'page': 2})

        self.assertEqual(first.context['page_obj'].number, 1)
        self.assertEqual(second.context['page_obj'].number, 2)

    @override_settings(DEBUG=False)
    def test_the_matches_page_links_to_the_library(self):
        self.client.force_login(self.admin)
        admin_page = self.client.get(reverse('core:matches'))
        self.client.force_login(self.players[0])
        player_page = self.client.get(reverse('core:matches'))

        self.assertContains(admin_page, replay_list_url())
        self.assertNotContains(player_page, replay_list_url())

    @override_settings(DEBUG=True)
    def test_the_replay_page_links_back_to_the_library(self):
        self.client.force_login(self.admin)

        response = self.client.get(replay_url(self.imported))

        self.assertContains(response, replay_list_url())
