"""Tests for the optional web play endpoints."""

from unittest import mock

from django.contrib.messages import get_messages
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from games.services import undo
from games.services.log import entries
from games.services.projections import render_model
from tests.factories import make_player, play_first, started_match


def act_url(match):
    return reverse('board:match_act', args=[match.pk])


def undo_url(match):
    return reverse('board:match_undo', args=[match.pk])


def redo_url(match):
    return reverse('board:match_redo', args=[match.pk])


def rewind_url(match):
    return reverse('board:match_rewind', args=[match.pk])


def pings_url(match):
    return reverse('board:match_pings', args=[match.pk])


def first_move(match, player):
    """Return the POST data of the first legal action of ``player``."""
    option = render_model(match, player).actions[0]
    data = {'action_id': option.id, 'version': str(match.version)}
    for param in option.params:
        data[param.key] = str(param.options[0])
    return data


def messages_of(response):
    return [str(message) for message in get_messages(response.wsgi_request)]


class ActTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.client.force_login(self.players[0])

    def test_a_move_is_applied_and_the_board_follows(self):
        data = first_move(self.match, self.players[0])

        response = self.client.post(act_url(self.match), data)

        self.assertEqual(response.status_code, 303)
        self.match.refresh_from_db()
        self.assertEqual(self.match.version, 1)
        expected = ' '.join(str(line['text'])
                            for line in entries(self.match, limit=1))
        self.assertIn(expected, messages_of(response))

    def test_a_stale_version_is_refused(self):
        data = first_move(self.match, self.players[0])
        data['version'] = '999'

        response = self.client.post(act_url(self.match), data)

        self.assertEqual(response.status_code, 303)
        self.match.refresh_from_db()
        self.assertEqual(self.match.version, 0)
        self.assertIn('The table moved on; try again.', messages_of(response))

    def test_an_unknown_action_is_refused(self):
        response = self.client.post(act_url(self.match),
                                    {'action_id': 'teleport',
                                     'version': str(self.match.version)})

        self.assertEqual(response.status_code, 303)
        self.match.refresh_from_db()
        self.assertEqual(self.match.version, 0)
        self.assertIn('That move is not legal here.', messages_of(response))

    def test_a_bad_param_value_is_refused(self):
        data = first_move(self.match, self.players[0])
        param_key = next(iter(data.keys() - {'action_id', 'version'}), None)
        if param_key is None:
            self.skipTest('The first action takes no argument.')
        data[param_key] = 'not-a-choice'

        response = self.client.post(act_url(self.match), data)

        self.assertEqual(response.status_code, 303)
        self.match.refresh_from_db()
        self.assertEqual(self.match.version, 0)

    def test_a_spectator_cannot_act(self):
        self.client.force_login(make_player('spectator'))

        response = self.client.post(
            act_url(self.match),
            first_move(self.match, self.players[0]))

        self.assertEqual(response.status_code, 303)
        self.assertIn('You hold no seat in this match.',
                      messages_of(response))

    def test_a_visitor_is_sent_to_login(self):
        self.client.logout()

        response = self.client.post(
            act_url(self.match),
            first_move(self.match, self.players[0]))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('core:login'), response['Location'])

    def test_a_public_visitor_still_cannot_act(self):
        self.match.guild.public_display = True
        self.match.guild.save(update_fields=['public_display'])
        self.client.logout()

        response = self.client.post(
            act_url(self.match),
            first_move(self.match, self.players[0]))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('core:login'), response['Location'])

    def test_a_post_without_csrf_is_refused(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.players[0])
        client.get(reverse('board:match', args=[self.match.pk]))
        token = client.cookies['csrftoken'].value
        data = first_move(self.match, self.players[0])

        refused = client.post(act_url(self.match), data)
        self.assertEqual(refused.status_code, 403)

        data['csrfmiddlewaretoken'] = token
        accepted = client.post(act_url(self.match), data)
        self.assertEqual(accepted.status_code, 303)


class ActRenderErrorTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.client.force_login(self.players[0])

    def test_a_render_error_is_shown_and_nothing_changes(self):
        with mock.patch('board.views.render_model',
                        side_effect=KeyError('vertices')):
            with self.assertLogs('board.views', level='ERROR'):
                response = self.client.post(act_url(self.match),
                                            {'action_id': 'play_card'})

        self.assertEqual(response.status_code, 303)
        self.match.refresh_from_db()
        self.assertEqual(self.match.version, 0)
        self.assertIn('There is an internal error with the game. '
                      'Please file a bug report.', messages_of(response))

    @override_settings(DEBUG=True)
    def test_debug_keeps_the_exception_text_in_the_message(self):
        with mock.patch('board.views.render_model',
                        side_effect=KeyError('vertices')):
            with self.assertLogs('board.views', level='ERROR'):
                response = self.client.post(act_url(self.match),
                                            {'action_id': 'play_card'})

        self.assertIn("There is an internal error with the game. "
                      "Please file a bug report. (KeyError: 'vertices')",
                      messages_of(response))

    def test_an_apply_error_is_shown_and_nothing_changes(self):
        data = first_move(self.match, self.players[0])
        with mock.patch('board.views.actions.apply_action',
                        side_effect=KeyError('vertices')):
            with self.assertLogs('board.views', level='ERROR'):
                response = self.client.post(act_url(self.match), data)

        self.assertEqual(response.status_code, 303)
        self.match.refresh_from_db()
        self.assertEqual(self.match.version, 0)
        self.assertIn('There is an internal error with the game. '
                      'Please file a bug report.', messages_of(response))


class UndoTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.host, self.other = self.players
        self.client.force_login(self.host)

    def test_the_host_can_force_an_undo_with_a_reason(self):
        match = play_first(self.match, self.host)

        response = self.client.post(
            undo_url(match),
            {'force': 'on', 'reason': 'misclick'})

        self.assertEqual(response.status_code, 303)
        match.refresh_from_db()
        self.assertEqual(match.position, 0)
        self.assertIn('Undone. The board follows.', messages_of(response))

    def test_another_players_action_cannot_be_undone(self):
        match = play_first(self.match, self.host)
        self.client.force_login(self.other)

        response = self.client.post(undo_url(match), {})

        self.assertEqual(response.status_code, 303)
        self.assertIn('That was not your action.', messages_of(response))

    def test_a_non_host_cannot_force(self):
        match = play_first(self.match, self.host)
        self.client.force_login(self.other)

        response = self.client.post(undo_url(match), {'force': 'on'})

        self.assertEqual(response.status_code, 303)
        self.assertIn('Only the host of this match, or a manager of this '
                      'server, can do that.', messages_of(response))


class RedoTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.host, self.other = self.players
        self.client.force_login(self.host)

    def test_the_host_can_redo_an_undo(self):
        match = play_first(self.match, self.host)
        match = undo.undo_last_action(match.pk, self.host, force=True)

        response = self.client.post(redo_url(match), {})

        self.assertEqual(response.status_code, 303)
        match.refresh_from_db()
        self.assertEqual(match.position, 1)
        self.assertIn('Redone. The board follows.', messages_of(response))

    def test_an_undo_after_a_redo_targets_the_redo(self):
        match = play_first(self.match, self.host)
        match = undo.undo_last_action(match.pk, self.host, force=True)
        match = undo.redo_last_action(match.pk, self.host)

        response = self.client.post(undo_url(match), {})

        self.assertEqual(response.status_code, 303)
        match.refresh_from_db()
        self.assertEqual(match.position, 0)
        self.assertEqual(match.actions.order_by('-seq').first().type, 'undo')

    def test_selecting_a_future_position_redoes(self):
        match = play_first(self.match, self.host)
        match = play_first(match, match.active_seat.player)
        match = undo.undo_last_action(match.pk, self.host, force=True)
        match = undo.undo_last_action(match.pk, self.host, force=True)

        response = self.client.post(rewind_url(match),
                                    {'target_position': '2'})

        self.assertEqual(response.status_code, 303)
        match.refresh_from_db()
        self.assertEqual(match.position, 2)
        self.assertIn('Redone.', messages_of(response))


class RewindTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.host = self.players[0]
        self.client.force_login(self.host)

    def test_the_host_can_rewind_to_the_setup(self):
        match = play_first(self.match, self.host)
        play_first(match, match.active_seat.player)

        response = self.client.post(rewind_url(match),
                                    {'target_position': '0', 'force': 'on'})

        self.assertEqual(response.status_code, 303)
        match.refresh_from_db()
        self.assertEqual(match.position, 0)
        self.assertIn('Rewound.', messages_of(response))

    def test_an_unknown_step_is_refused(self):
        match = play_first(self.match, self.host)

        response = self.client.post(rewind_url(match),
                                    {'target_position': '5', 'force': 'on'})

        self.assertEqual(response.status_code, 303)
        match.refresh_from_db()
        self.assertEqual(match.position, 1)
        self.assertIn('That step is not on the match history.',
                      messages_of(response))

    def test_a_garbled_target_is_refused(self):
        match = play_first(self.match, self.host)

        response = self.client.post(rewind_url(match),
                                    {'target_position': 'soon'})

        self.assertEqual(response.status_code, 303)
        match.refresh_from_db()
        self.assertEqual(match.position, 1)


class PingTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.host, self.other = self.players
        self.client.force_login(self.host)

    def test_the_host_turns_turn_pings_off(self):
        response = self.client.post(pings_url(self.match), {})

        self.assertEqual(response.status_code, 303)
        self.match.refresh_from_db()
        self.assertFalse(self.match.turn_pings)
        self.assertIn('Turn pings are now off.', messages_of(response))

    def test_the_host_turns_turn_pings_on(self):
        self.match.turn_pings = False
        self.match.save(update_fields=['turn_pings'])

        response = self.client.post(pings_url(self.match),
                                    {'turn_pings': 'on'})

        self.assertEqual(response.status_code, 303)
        self.match.refresh_from_db()
        self.assertTrue(self.match.turn_pings)
        self.assertIn('Turn pings are now on.', messages_of(response))

    def test_another_player_is_refused(self):
        self.client.force_login(self.other)

        response = self.client.post(pings_url(self.match), {})

        self.assertEqual(response.status_code, 303)
        self.match.refresh_from_db()
        self.assertTrue(self.match.turn_pings)
        self.assertIn('Only the host of this match, or a manager of this '
                      'server, can do that.', messages_of(response))


class MethodTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.client.force_login(self.players[0])

    def test_the_write_endpoints_reject_get(self):
        for url in (act_url(self.match), undo_url(self.match),
                    redo_url(self.match), rewind_url(self.match),
                    pings_url(self.match)):
            self.assertEqual(self.client.get(url).status_code, 405)