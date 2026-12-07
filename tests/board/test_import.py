"""Tests for the superuser-only web bundle import."""

from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

import board.forms as board_forms
import board.views as board_views
from games.models import Match, OutboxMessage
from games.services.bundle_io import bundle_bytes
from games.services.bundles import export_match
from tests.factories import make_guild, make_player, play_first, started_match


def import_url():
    return reverse('board:match_import')


class ImportPageTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.match = play_first(self.match, self.players[0])
        self.bundle = export_match(self.match)
        self.admin = make_player('import-admin')
        self.admin.is_superuser = True
        self.admin.is_staff = True
        self.admin.save(update_fields=['is_superuser', 'is_staff'])

    def upload(self, fmt='zip', name='match.zip'):
        content_type = {
            'zip': 'application/zip',
            'gzip': 'application/gzip',
            'json': 'application/json',
        }[fmt]
        return SimpleUploadedFile(name, bundle_bytes(self.bundle, fmt),
                                  content_type=content_type)

    @override_settings(DEBUG=False)
    def test_a_superuser_can_open_without_debug(self):
        self.client.force_login(self.admin)

        self.assertEqual(self.client.get(import_url()).status_code, 200)

    @override_settings(DEBUG=True)
    def test_a_superuser_is_required(self):
        self.client.force_login(self.players[0])

        self.assertEqual(self.client.get(import_url()).status_code, 404)

    @override_settings(DEBUG=False)
    def test_a_superuser_sees_the_form(self):
        self.client.force_login(self.admin)

        response = self.client.get(import_url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Import replay')
        self.assertContains(response, 'Local replay guild')

    @override_settings(DEBUG=True)
    def test_a_zip_upload_creates_a_read_only_replay(self):
        self.client.force_login(self.admin)

        response = self.client.post(import_url(), {'bundle': self.upload()})

        imported = Match.objects.get(is_replay=True)
        self.assertRedirects(
            response, reverse('board:match_replay', args=[imported.pk]))
        self.assertEqual(imported.host, self.admin)
        self.assertEqual(imported.guild.discord_id, 0)
        self.assertEqual(imported.actions.count(), 1)
        self.assertFalse(OutboxMessage.objects.filter(match=imported).exists())

    @override_settings(DEBUG=True)
    def test_a_selected_guild_receives_the_replay(self):
        guild = make_guild(name='Target')
        self.client.force_login(self.admin)

        self.client.post(import_url(), {
            'bundle': self.upload(),
            'guild': str(guild.pk),
        })

        self.assertEqual(Match.objects.get(is_replay=True).guild, guild)

    @override_settings(DEBUG=True)
    def test_legacy_gzip_and_json_uploads_work(self):
        self.client.force_login(self.admin)
        for fmt, name in [('gzip', 'match.json.gz'), ('json', 'match.json')]:
            with self.subTest(fmt=fmt):
                before = Match.objects.filter(is_replay=True).count()
                response = self.client.post(
                    import_url(), {'bundle': self.upload(fmt, name)})
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    Match.objects.filter(is_replay=True).count(), before + 1)

    @override_settings(DEBUG=True)
    def test_an_invalid_upload_is_reported(self):
        self.client.force_login(self.admin)
        upload = SimpleUploadedFile('bad.zip', b'not a bundle',
                                    content_type='application/zip')

        response = self.client.post(import_url(), {'bundle': upload})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'not valid JSON')
        self.assertFalse(Match.objects.filter(is_replay=True).exists())

    @override_settings(DEBUG=True)
    def test_an_oversized_upload_is_refused(self):
        self.client.force_login(self.admin)
        with mock.patch.object(board_forms, 'MAX_BUNDLE_UPLOAD_BYTES', 10), \
                mock.patch.object(board_views, 'MAX_BUNDLE_UPLOAD_BYTES', 10):
            response = self.client.post(import_url(),
                                        {'bundle': self.upload()})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'larger than')
        self.assertFalse(Match.objects.filter(is_replay=True).exists())

    @override_settings(DEBUG=False)
    def test_the_match_list_links_import_only_for_superusers(self):
        self.client.force_login(self.admin)
        admin_page = self.client.get(reverse('core:matches'))
        self.client.force_login(self.players[0])
        player_page = self.client.get(reverse('core:matches'))

        self.assertContains(admin_page, import_url())
        self.assertNotContains(player_page, import_url())
