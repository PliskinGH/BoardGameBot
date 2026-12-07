"""Tests for the snapshot retention command."""

from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from games.models import ActionSnapshot, Match
from games.services import matches, undo
from games.services.errors import NothingToUndo
from tests.factories import play_first, started_match


def play(match, turns):
    """Play ``turns`` actions and return the match."""
    for _ in range(turns):
        match = play_first(match, match.active_seat.player)
    return match


def finish_old(match, player):
    """Finish a match and move its finished time beyond the cutoff."""
    matches.close_match(match.pk, player)
    match.refresh_from_db()
    Match.objects.filter(pk=match.pk).update(
        finished_at=timezone.now() - timedelta(days=8))
    match.refresh_from_db()
    return match


class PruneTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()

    def test_active_matches_are_untouched_by_default(self):
        self.match = play(self.match, 3)
        before = ActionSnapshot.objects.filter(
            action__match=self.match).count()

        call_command('prune_snapshots', stdout=StringIO())

        self.assertEqual(ActionSnapshot.objects.filter(
            action__match=self.match).count(), before)

    def test_a_new_finished_match_is_untouched(self):
        self.match = play(self.match, 3)
        matches.close_match(self.match.pk, self.players[0])
        before = ActionSnapshot.objects.filter(
            action__match=self.match).count()

        call_command('prune_snapshots', stdout=StringIO())

        self.assertEqual(ActionSnapshot.objects.filter(
            action__match=self.match).count(), before)

    def test_an_old_finished_match_loses_all_snapshots_by_default(self):
        self.match = play(self.match, 3)
        self.match = finish_old(self.match, self.players[0])

        call_command('prune_snapshots', stdout=StringIO())

        self.assertFalse(ActionSnapshot.objects.filter(
            action__match=self.match).exists())

    def test_keep_retains_the_newest_snapshots(self):
        self.match = play(self.match, 3)
        self.match = finish_old(self.match, self.players[0])

        call_command('prune_snapshots', '--keep', '2', stdout=StringIO())

        self.assertEqual(ActionSnapshot.objects.filter(
            action__match=self.match).count(), 2)

    def test_include_active_prunes_active_matches(self):
        self.match = play(self.match, 3)

        call_command('prune_snapshots', '--keep', '1', '--include-active',
                     stdout=StringIO())

        self.assertEqual(ActionSnapshot.objects.filter(
            action__match=self.match).count(), 1)

    def test_a_dry_run_deletes_nothing(self):
        self.match = play(self.match, 3)
        self.match = finish_old(self.match, self.players[0])
        before = ActionSnapshot.objects.count()

        call_command('prune_snapshots', '--dry-run', stdout=StringIO())

        self.assertEqual(ActionSnapshot.objects.count(), before)

    def test_undone_after_pruning_is_refused(self):
        self.match = play(self.match, 3)
        self.match = finish_old(self.match, self.players[0])
        call_command('prune_snapshots', stdout=StringIO())
        self.match.refresh_from_db()

        with self.assertRaises(NothingToUndo):
            undo.undo_last_action(self.match.pk, self.players[0], force=True)

    def test_negative_keep_is_refused(self):
        with self.assertRaises(CommandError):
            call_command('prune_snapshots', '--keep', '-1', stdout=StringIO())

    def test_negative_finished_before_is_refused(self):
        with self.assertRaises(CommandError):
            call_command('prune_snapshots', '--finished-before', '-1',
                         stdout=StringIO())
