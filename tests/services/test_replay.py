"""Tests for reading retained match history."""

from django.test import TestCase

from games.models import ActionSnapshot
from games.services import replay, undo
from games.services.errors import ReplayUnavailable
from tests.factories import play_first, started_match


def take_turns(match, count):
    for _ in range(count):
        match = play_first(match, match.active_seat.player)
    return match


class ReplayStateTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.match = take_turns(self.match, 2)

    def test_the_chain_lists_the_live_positions(self):
        self.assertEqual([step.position for step in replay.current_chain(
            self.match)], [0, 1, 2])
        self.assertTrue(replay.history_complete(self.match))

    def test_state_at_a_position_uses_the_next_snapshot(self):
        snapshot = ActionSnapshot.objects.get(
            action__match=self.match, action__seq=2)

        historical = replay.state_at(self.match, 1)

        self.assertEqual(historical.state, snapshot.data['state'])
        self.assertEqual(historical.hidden_state,
                         snapshot.data['hidden_state'])
        self.assertEqual(historical.private[0],
                         snapshot.data['private']['0'])

    def test_state_at_zero_uses_the_first_snapshot(self):
        snapshot = ActionSnapshot.objects.get(
            action__match=self.match, action__seq=1)

        historical = replay.state_at(self.match, 0)

        self.assertEqual(historical.state, snapshot.data['state'])
        self.assertEqual(historical.position, 0)

    def test_the_current_position_uses_the_live_row(self):
        historical = replay.state_at(self.match, self.match.position)

        self.assertEqual(historical.state, self.match.state)
        self.assertEqual(historical.hidden_state, self.match.hidden_state)

    def test_a_missing_snapshot_reports_an_unavailable_position(self):
        ActionSnapshot.objects.filter(
            action__match=self.match, action__seq=1).delete()

        self.assertEqual(replay.oldest_position(self.match), 1)
        with self.assertRaises(ReplayUnavailable):
            replay.state_at(self.match, 0)

    def test_undo_and_redo_stay_in_the_full_event_log(self):
        self.match = undo.undo_last_action(
            self.match.pk, self.players[0], force=True)

        self.assertEqual([step.position for step in replay.current_chain(
            self.match)], [0, 1])
        self.assertEqual([event.seq for event in replay.full_events(self.match)],
                         [1, 2, 3])
        self.assertEqual(len(replay.log_at(self.match, 1)), 1)

    def test_state_after_an_event_uses_the_following_snapshot(self):
        match = take_turns(self.match, 1)
        following = ActionSnapshot.objects.get(
            action__match=match, action__seq=3)
        after = replay.state_after_event(match, 2)

        self.assertEqual(after.position, 2)
        self.assertEqual(after.state, following.data['state'])

    def test_rendering_a_position_keeps_other_hands_private(self):
        seat = self.match.seats.get(position=0)
        seat.private_state = {
            **seat.private_state,
            'hand': [{'id': 'sentinel', 'label': 'ZEBRA', 'value': 1},
                     *seat.private_state['hand']],
        }
        seat.save(update_fields=['private_state'])

        own = replay.render_model_at(self.match, self.match.position, 0)
        other = replay.render_model_at(self.match, self.match.position, 1)
        spectator = replay.render_model_at(self.match, self.match.position,
                                           None)

        own_hand = next(zone for zone in own.zones if zone.kind == 'hand')
        other_hand = next(zone for zone in other.zones if zone.kind == 'hand')
        self.assertIn('ZEBRA', [card.label for card in own_hand.cards])
        self.assertNotIn('ZEBRA', [card.label for card in other_hand.cards])
        self.assertFalse(any(zone.kind == 'hand' for zone in spectator.zones))
