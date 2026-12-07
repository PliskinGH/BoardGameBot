"""Tests for forking a historical position into a sandbox."""

from django.test import TestCase

from games.models import Match, OutboxMessage
from games.services import actions, matches, replay, undo
from games.services.errors import SandboxRulesMismatch, SandboxUnavailable
from games.services.forks import fork_match
from games.services.projections import render_model
from tests.factories import make_player, play_first, started_match


class ForkTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.match = play_first(self.match, self.players[0])
        self.owner = make_player('forker')
        self.owner.is_superuser = True
        self.owner.save(update_fields=['is_superuser'])

    def test_a_fork_copies_the_state_and_opens_a_new_log(self):
        source_state = replay.state_at(self.match, 1)

        sandbox = fork_match(self.match, 1, self.owner)

        self.assertTrue(sandbox.is_sandbox)
        self.assertFalse(sandbox.is_replay)
        self.assertEqual(sandbox.version, 0)
        self.assertEqual(sandbox.position, 0)
        self.assertEqual(sandbox.state, source_state.state)
        self.assertEqual(sandbox.hidden_state, source_state.hidden_state)
        self.assertEqual(sandbox.seats.get(position=0).private_state,
                         source_state.private[0])
        self.assertEqual(sandbox.seats.get(position=0).player, self.owner)
        self.assertEqual(sandbox.seats.get(position=1).player, self.owner)
        self.assertEqual(sandbox.active_seat.position,
                         source_state.active_position)
        self.assertFalse(OutboxMessage.objects.filter(match=sandbox).exists())
        self.assertFalse(Match.objects.filter(
            Match.at_channel(0), pk=sandbox.pk).exists())
        self.assertEqual(self.match.version, 1)
        self.assertEqual(self.match.position, 1)

    def test_a_sandbox_accepts_moves_and_undo_without_outbox(self):
        sandbox = fork_match(self.match, 1, self.owner)
        option = render_model(sandbox, self.owner).actions[0]
        params = {param.key: param.options[0] for param in option.params}

        sandbox = actions.apply_action(
            sandbox.pk, self.owner, option.id, params)
        self.assertEqual(sandbox.version, 1)
        self.assertFalse(OutboxMessage.objects.filter(match=sandbox).exists())

        sandbox = undo.undo_last_action(sandbox.pk, self.owner)
        self.assertEqual(sandbox.position, 0)
        self.assertFalse(OutboxMessage.objects.filter(match=sandbox).exists())

    def test_only_a_superuser_can_fork(self):
        with self.assertRaises(SandboxUnavailable):
            fork_match(self.match, 1, self.players[0])

    def test_a_finished_position_cannot_be_forked(self):
        matches.close_match(self.match.pk, self.players[0])
        self.match.refresh_from_db()

        with self.assertRaises(SandboxUnavailable):
            fork_match(self.match, self.match.position, self.owner)

    def test_a_rules_mismatch_needs_an_explicit_override(self):
        self.match.rules_version = 999
        self.match.save(update_fields=['rules_version'])

        with self.assertRaises(SandboxRulesMismatch):
            fork_match(self.match, 1, self.owner)
        sandbox = fork_match(self.match, 1, self.owner,
                             use_installed_rules=True)
        self.assertNotEqual(sandbox.rules_version, 999)

    def test_the_fork_command_creates_a_sandbox(self):
        from io import StringIO

        from django.core.management import call_command

        call_command('fork_match', self.match.pk, self.match.position,
                     '--owner', self.owner.username, stdout=StringIO())

        sandbox = self.match.sandbox_forks.get()
        self.assertTrue(sandbox.is_sandbox)
        self.assertEqual(sandbox.host, self.owner)
