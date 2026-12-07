"""Tests for replay pages, the debug view and full downloads."""

import io
import json
import zipfile
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from core.services import permissions
from games.services import replay
from games.services.bundle_io import BUNDLE_MEMBER
from games.services.bundles import export_match, import_match
from tests.factories import (make_guild, make_player, play_first,
                             started_match)


def url(name, match):
    return reverse(f'board:{name}', args=[match.pk])


class ReplayPageTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.match = play_first(self.match, self.players[0])
        self.client.force_login(self.players[0])

    def test_the_replay_page_is_read_only(self):
        response = self.client.get(url('match_replay', self.match))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Replay')
        self.assertContains(response, 'bgb-breadcrumb')
        self.assertNotContains(response, 'Your actions')

    def test_a_position_can_be_selected(self):
        response = self.client.get(url('match_replay', self.match),
                                   {'position': 0})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '?position=0')

    def test_an_unknown_position_reports_expired_history(self):
        response = self.client.get(url('match_replay', self.match),
                                   {'position': 999})

        self.assertEqual(response.status_code, 410)
        self.assertContains(response, 'no longer retained', status_code=410)

    def test_the_live_page_links_to_the_replay(self):
        page = self.client.get(url('match', self.match))

        self.assertContains(page, 'Replay this match')
        self.assertContains(page, 'btn-outline-primary')
        self.assertContains(page, 'bgb-breadcrumb')

    def test_a_public_match_allows_a_visitor_to_replay(self):
        self.match.guild.public_display = True
        self.match.guild.save(update_fields=['public_display'])
        self.client.logout()

        response = self.client.get(url('match_replay', self.match))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Download full replay')

    def test_a_private_match_redirects_a_visitor_to_login(self):
        self.client.logout()

        response = self.client.get(url('match_replay', self.match))

        self.assertRedirects(
            response,
            f'{reverse("core:login")}?next={url("match_replay", self.match)}')

    def test_the_replay_fragment_keeps_other_hands_private(self):
        seat = self.match.seats.get(position=0)
        seat.private_state = {
            **seat.private_state,
            'hand': [{'id': 'sentinel', 'label': 'ZEBRA', 'value': 1},
                     *seat.private_state['hand']],
        }
        seat.save(update_fields=['private_state'])

        response = self.client.get(url('match_replay_state', self.match),
                                   {'position': self.match.position})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'ZEBRA')


class DebugTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.match = play_first(self.match, self.players[0])
        self.match.hidden_state = {**self.match.hidden_state,
                                   'sentinel': 'ZEBRA'}
        self.match.save(update_fields=['hidden_state'])
        self.admin = make_player('admin')
        self.admin.is_superuser = True
        self.admin.is_staff = True
        self.admin.save(update_fields=['is_superuser', 'is_staff'])

    @override_settings(DEBUG=False)
    def test_debug_is_available_without_debug(self):
        self.client.force_login(self.admin)

        self.assertEqual(self.client.get(
            url('match_debug', self.match)).status_code, 200)

    @override_settings(DEBUG=False)
    def test_debug_hides_exception_text_without_debug(self):
        self.client.force_login(self.admin)
        with mock.patch.object(
                replay, 'context_for_historical',
                side_effect=KeyError('vertices')):
            response = self.client.get(url('match_debug', self.match))

        self.assertContains(response, 'could not render this state')
        self.assertNotContains(response, 'KeyError')
        self.assertNotContains(response, 'vertices')

    @override_settings(DEBUG=True)
    def test_debug_shows_exception_text_with_debug(self):
        self.client.force_login(self.admin)
        with mock.patch.object(
                replay, 'context_for_historical',
                side_effect=KeyError('vertices')):
            response = self.client.get(url('match_debug', self.match))

        self.assertContains(response, 'KeyError')
        self.assertContains(response, 'vertices')

    @override_settings(DEBUG=True)
    def test_debug_rejects_a_non_superuser(self):
        self.client.force_login(self.players[0])

        self.assertEqual(self.client.get(
            url('match_debug', self.match)).status_code, 404)

    @override_settings(DEBUG=True)
    def test_debug_shows_hidden_and_private_state(self):
        self.client.force_login(self.admin)

        response = self.client.get(url('match_debug', self.match))
        event = self.client.get(url('match_debug', self.match),
                                {'seq': 1})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'ZEBRA')
        self.assertContains(response, 'bgb-breadcrumb')
        self.assertContains(response, 'Your matches')
        self.assertEqual(event.status_code, 200)


class ExportTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.match = play_first(self.match, self.players[0])
        self.admin = make_player('admin')
        self.admin.is_superuser = True
        self.admin.is_staff = True
        self.admin.save(update_fields=['is_superuser', 'is_staff'])

    def test_a_host_who_is_not_a_manager_cannot_download(self):
        self.client.force_login(self.players[0])

        response = self.client.get(url('match_export', self.match))

        self.assertEqual(response.status_code, 403)

    def test_a_manager_can_download_the_full_bundle(self):
        permissions.grant_manager(self.match.guild, self.players[0])
        self.client.force_login(self.players[0])

        response = self.client.get(url('match_export', self.match))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/zip')
        self.assertTrue(
            response['Content-Disposition'].endswith(
                f'bgb-match-{self.match.pk}-{self.match.slug}.zip"'))
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            payload = json.loads(archive.read(BUNDLE_MEMBER))

        self.assertEqual(payload['match']['hidden_state'],
                         self.match.hidden_state)
        self.assertIn('private_state', payload['seats'][0])

    def test_plain_json_export_is_still_available(self):
        permissions.grant_manager(self.match.guild, self.players[0])
        self.client.force_login(self.players[0])

        response = self.client.get(url('match_export', self.match),
                                   {'format': 'json'})
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/json')
        self.assertEqual(payload['match']['hidden_state'],
                         self.match.hidden_state)

    def test_an_unknown_export_format_is_refused(self):
        permissions.grant_manager(self.match.guild, self.players[0])
        self.client.force_login(self.players[0])

        response = self.client.get(url('match_export', self.match),
                                   {'format': 'wat'})

        self.assertEqual(response.status_code, 400)

    @override_settings(DEBUG=True)
    def test_an_imported_replay_is_superuser_only(self):
        imported = import_match(export_match(self.match),
                                guild=make_guild(), owner=self.admin)
        self.client.force_login(self.admin)
        allowed = self.client.get(url('match_export', imported))
        self.client.force_login(self.players[0])
        refused = self.client.get(url('match_export', imported))

        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(refused.status_code, 403)

    def test_an_imported_replay_page_is_superuser_only(self):
        imported = import_match(export_match(self.match),
                                guild=make_guild(), owner=self.admin)
        self.client.force_login(self.admin)
        allowed = self.client.get(url('match_replay', imported))
        self.client.force_login(self.players[0])
        refused = self.client.get(url('match_replay', imported))

        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(refused.status_code, 404)

    @override_settings(DEBUG=True)
    def test_imported_rows_are_not_normal_match_pages(self):
        imported = import_match(export_match(self.match),
                                guild=make_guild(), owner=self.admin)
        self.client.force_login(self.admin)

        response = self.client.get(url('match', imported))

        self.assertRedirects(response,
                             url('match_replay', imported))

    @override_settings(DEBUG=True)
    def test_an_imported_replay_refuses_web_writes(self):
        imported = import_match(export_match(self.match),
                                guild=make_guild(), owner=self.admin)
        self.client.force_login(self.admin)

        response = self.client.post(url('match_act', imported), {
            'action_id': 'pass',
            'version': imported.version,
        })

        self.assertEqual(response.status_code, 404)
