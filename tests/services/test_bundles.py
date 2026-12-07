"""Tests for full match bundles."""

import copy

from django.test import TestCase

from games.models import Action, ActionSnapshot, Match, OutboxMessage
from games.services.bundles import (BundleError, export_match, import_match,
                                    validate_bundle)
from tests.factories import make_guild, make_player, play_first, started_match


class BundleTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.match = play_first(self.match, self.players[0])
        self.guild = make_guild()
        self.owner = make_player('owner')
        self.bundle = export_match(self.match)

    def test_export_contains_the_secret_state_and_history(self):
        self.assertEqual(self.bundle['match']['seed'], self.match.seed)
        self.assertEqual(self.bundle['match']['hidden_state'],
                         self.match.hidden_state)
        self.assertEqual(len(self.bundle['actions']), 1)
        self.assertIn('snapshot', self.bundle['actions'][0])
        self.assertTrue(self.bundle['history']['complete'])

    def test_import_creates_a_read_only_replay(self):
        imported = import_match(self.bundle, guild=self.guild,
                                owner=self.owner)

        self.assertTrue(imported.is_replay)
        self.assertFalse(imported.is_sandbox)
        self.assertEqual(imported.channel_id, 0)
        self.assertEqual(imported.version, self.match.version)
        self.assertEqual(imported.position, self.match.position)
        self.assertEqual(imported.host, self.owner)
        self.assertEqual(imported.state, self.match.state)
        self.assertEqual(imported.seats.get(position=0).private_state,
                         self.match.seats.get(position=0).private_state)
        self.assertEqual(imported.actions.count(), 1)
        self.assertEqual(imported.actions.get(seq=1).snapshot.data,
                         self.match.actions.get(seq=1).snapshot.data)
        self.assertFalse(OutboxMessage.objects.filter(
            match=imported).exists())
        self.assertFalse(Match.objects.filter(
            Match.at_channel(0), pk=imported.pk).exists())

    def test_import_does_not_create_players_by_default(self):
        imported = import_match(self.bundle, guild=self.guild)

        self.assertFalse(imported.seats.filter(
            player__isnull=False).exists())
        self.assertFalse(Match.objects.filter(
            slug=self.match.slug, is_replay=True,
            guild=self.guild).exclude(pk=imported.pk).exists())

    def test_link_players_links_matching_accounts(self):
        imported = import_match(self.bundle, guild=self.guild,
                                link_players=True)

        self.assertEqual(imported.seats.get(position=0).player,
                         self.players[0])

    def test_import_refuses_a_rules_version_mismatch(self):
        bundle = copy.deepcopy(self.bundle)
        bundle['game']['rules_version'] = 999

        with self.assertRaises(BundleError):
            import_match(bundle, guild=self.guild)
        imported = import_match(bundle, guild=self.guild,
                                allow_version_mismatch=True)
        self.assertEqual(imported.rules_version, self.match.rules_version)

    def test_invalid_sequences_are_refused(self):
        bundle = copy.deepcopy(self.bundle)
        bundle['actions'][0]['seq'] = 2

        with self.assertRaises(BundleError):
            validate_bundle(bundle)

    def test_a_round_trip_keeps_the_log_and_snapshots(self):
        imported = import_match(self.bundle, guild=self.guild)
        again = export_match(imported)

        self.assertEqual([row['seq'] for row in again['actions']],
                         [row['seq'] for row in self.bundle['actions']])
        self.assertEqual(again['actions'][0]['snapshot'],
                         self.bundle['actions'][0]['snapshot'])
        self.assertEqual(Action.objects.filter(match=imported).count(),
                         1)
        self.assertEqual(ActionSnapshot.objects.filter(
            action__match=imported).count(), 1)

    def test_the_export_and_import_commands_round_trip_zip(self):
        import tempfile
        import zipfile
        from io import StringIO
        from pathlib import Path

        from django.core.management import call_command

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'match.zip'
            call_command('export_match', self.match.pk, str(path),
                         stdout=StringIO())
            self.assertTrue(zipfile.is_zipfile(path))
            call_command('import_match', str(path),
                         '--guild', str(self.guild.discord_id),
                         '--owner', self.owner.username,
                         stdout=StringIO())

        imported = Match.objects.filter(guild=self.guild, is_replay=True).get()
        self.assertEqual(imported.actions.count(), 1)

    def test_the_commands_still_accept_plain_json(self):
        import tempfile
        from io import StringIO
        from pathlib import Path

        from django.core.management import call_command

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'match.json'
            call_command('export_match', self.match.pk, str(path),
                         stdout=StringIO())
            call_command('import_match', str(path),
                         '--guild', str(self.guild.discord_id),
                         stdout=StringIO())

        self.assertTrue(Match.objects.filter(
            guild=self.guild, is_replay=True).exists())
