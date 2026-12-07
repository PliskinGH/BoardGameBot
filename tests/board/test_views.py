"""Tests for the read-only match page and its polling fragment."""

from unittest import mock

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from board import queries
from games.models import GuildGame
from games.services import actions, matches, undo
from games.services.errors import UnknownGame
from games.services.projections import render_model
from tests.factories import (make_guild, make_player, play_first,
                             started_match)


def match_url(match):
    """Return the page of ``match``."""
    return reverse('board:match', args=[match.pk])


def state_url(match):
    """Return the polling fragment of ``match``."""
    return reverse('board:match_state', args=[match.pk])


def mark_hand(match, position, label):
    """Give a seat a card with a label no other view may show."""
    seat = match.seats.get(position=position)
    seat.private_state = {
        **seat.private_state,
        'hand': [{'id': f'sentinel-{position}', 'label': label, 'value': 1},
                 *seat.private_state['hand']],
    }
    seat.save(update_fields=['private_state'])


class MatchAccessTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()

    def test_a_visitor_is_sent_to_login(self):
        url = match_url(self.match)

        response = self.client.get(url)

        self.assertRedirects(response,
                             f'{reverse("core:login")}?next={url}')

    def test_a_poll_by_a_visitor_is_refused(self):
        response = self.client.get(state_url(self.match))

        self.assertEqual(response.status_code, 403)

    def test_a_public_server_shows_its_match_to_a_visitor(self):
        self.match.guild.public_display = True
        self.match.guild.save(update_fields=['public_display'])

        response = self.client.get(match_url(self.match))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Public view')

    def test_a_game_override_shows_its_match_to_a_visitor(self):
        GuildGame.objects.create(guild=self.match.guild,
                                 slug=self.match.slug, enabled=True,
                                 public_display=True)

        response = self.client.get(match_url(self.match))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Public view')

    def test_a_public_server_answers_a_visitor_poll(self):
        self.match.guild.public_display = True
        self.match.guild.save(update_fields=['public_display'])

        response = self.client.get(state_url(self.match))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'data-version="{self.match.version}"')

    def test_a_public_server_answers_an_up_to_date_visitor(self):
        self.match.guild.public_display = True
        self.match.guild.save(update_fields=['public_display'])

        response = self.client.get(state_url(self.match),
                                   {'since': self.match.version})

        self.assertEqual(response.status_code, 204)

    def test_a_visitor_never_sees_a_hand(self):
        mark_hand(self.match, 0, 'ZEBRA')
        mark_hand(self.match, 1, 'UNICORN')
        self.match.guild.public_display = True
        self.match.guild.save(update_fields=['public_display'])

        page = self.client.get(match_url(self.match))
        fragment = self.client.get(state_url(self.match))

        self.assertNotContains(page, 'ZEBRA')
        self.assertNotContains(page, 'UNICORN')
        self.assertNotContains(fragment, 'ZEBRA')
        self.assertNotContains(fragment, 'UNICORN')

    def test_an_unknown_match_is_not_found(self):
        self.client.force_login(self.players[0])
        url = reverse('board:match', args=[self.match.pk + 1])

        self.assertEqual(self.client.get(url).status_code, 404)

    def test_the_page_and_state_reject_post(self):
        self.client.force_login(self.players[0])

        self.assertEqual(self.client.post(match_url(self.match)).status_code,
                         405)
        self.assertEqual(self.client.post(state_url(self.match)).status_code,
                         405)


class MatchPageTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.spectator = make_player('spectator')
        self.client.force_login(self.players[0])

    def test_the_page_has_no_legacy_polling_attributes(self):
        response = self.client.get(match_url(self.match))

        self.assertNotContains(response, 'hx-get')
        self.assertNotContains(response, 'hx-trigger')
        self.assertNotContains(response, 'hx-include')

    def test_the_page_shows_the_status_and_the_seats(self):
        response = self.client.get(match_url(self.match))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, response.context['model'].status)
        self.assertContains(response, 'bgb-breadcrumb')
        self.assertContains(
            response,
            f'<title>{response.context["match_title"]} | BoardGameBot</title>')
        self.assertContains(response, self.players[0].display_name)
        self.assertContains(response, self.players[1].display_name)

    def test_the_layout_has_side_and_flow_columns(self):
        response = self.client.get(match_url(self.match))

        content = response.content.decode()
        self.assertIn('data-board-layout', content)
        self.assertIn('<div class="match-side" data-side-column></div>', content)
        self.assertIn('data-flow-column', content)
        self.assertLess(content.index('data-board-column'),
                        content.index('data-side-column'))

    def test_the_moves_undo_and_history_blocks_come_before_seats(self):
        match = play_first(self.match, self.players[0])

        content = self.client.get(match_url(match)).content.decode()

        self.assertLess(content.index('Your actions'),
                        content.index('Undo up to'))
        self.assertLess(content.index('Undo up to'),
                        content.index('Seats'))

    def test_the_layout_script_loads_after_realtime(self):
        content = self.client.get(match_url(self.match)).content.decode()

        self.assertLess(content.index('js/board-realtime.js'),
                        content.index('js/board-layout.js'))

    def test_the_page_uses_server_display_names(self):
        seat = self.match.seats.get(position=0)
        seat.display_name = 'Wendy on this server'
        seat.save(update_fields=['display_name'])

        response = self.client.get(match_url(self.match))

        self.assertContains(response, 'Wendy on this server')

    def test_the_page_lists_the_action_log(self):
        match = play_first(self.match, self.players[0])
        text = match.actions.get(seq=1).result['log'][0]['text']

        self.assertContains(self.client.get(match_url(self.match)), text)

    def test_the_page_shows_a_named_match(self):
        self.match.name = 'Friday table'
        self.match.save(update_fields=['name'])

        response = self.client.get(match_url(self.match))

        self.assertContains(response, 'Friday table')
        self.assertContains(
            response,
            f'<title>Card Sample Game: Friday table '
            f'(#{self.match.pk}) | BoardGameBot</title>')

    def test_the_page_shows_final_standings(self):
        matches.close_match(self.match.pk, self.players[0])

        response = self.client.get(match_url(self.match))

        self.assertContains(response, 'Final standings')
        self.assertContains(response, self.players[0].display_name)
        self.assertContains(response, 'Coins')

    def test_the_web_log_limit_is_a_constant(self):
        match = play_first(self.match, self.players[0])
        play_first(match, match.active_seat.player)

        with mock.patch.object(queries, 'WEB_LIMIT', 1):
            response = self.client.get(match_url(match))

        self.assertEqual(len(response.context['log']), 1)

    def test_the_page_does_not_use_em_dashes_or_dots(self):
        response = self.client.get(match_url(self.match))

        self.assertNotContains(response, '\N{EM DASH}')
        self.assertNotContains(response, '\N{MIDDLE DOT}')

    def test_a_match_in_setup_waits_for_players(self):
        waiting = matches.create_match(
            guild=make_guild(), channel_id=1, slug='card-sample-game',
            player=self.players[0], options={'deck_rounds': 1})

        response = self.client.get(match_url(waiting))

        self.assertContains(response, 'Waiting for players')
        self.assertContains(response, 'Open')

    def test_a_host_sees_the_turn_ping_control(self):
        response = self.client.get(match_url(self.match))

        self.assertContains(response, 'Turn pings')
        self.assertContains(response, 'id="turn-pings" checked')

    def test_turn_ping_control_reflects_it_is_off(self):
        self.match.turn_pings = False
        self.match.save(update_fields=['turn_pings'])

        response = self.client.get(match_url(self.match))

        self.assertContains(response, 'id="turn-pings">')
        self.assertNotContains(response, 'id="turn-pings" checked')

    def test_a_non_manager_does_not_see_the_turn_ping_control(self):
        self.client.force_login(self.players[1])

        response = self.client.get(match_url(self.match))

        self.assertNotContains(response, 'Turn pings')

    def test_a_host_sees_the_turn_ping_control_during_setup(self):
        waiting = matches.create_match(
            guild=make_guild(), channel_id=1, slug='card-sample-game',
            player=self.players[0], options={'deck_rounds': 1})

        response = self.client.get(match_url(waiting))

        self.assertContains(response, 'Turn pings')

    def test_a_seat_sees_only_its_own_hand(self):
        mark_hand(self.match, 0, 'ZEBRA')
        mark_hand(self.match, 1, 'UNICORN')

        own = self.client.get(match_url(self.match))
        self.assertContains(own, 'ZEBRA')
        self.assertNotContains(own, 'UNICORN')

        self.client.force_login(self.players[1])
        other = self.client.get(match_url(self.match))
        self.assertContains(other, 'UNICORN')
        self.assertNotContains(other, 'ZEBRA')

    def test_a_spectator_sees_no_hand(self):
        mark_hand(self.match, 0, 'ZEBRA')

        self.client.force_login(self.spectator)
        response = self.client.get(match_url(self.match))

        self.assertNotContains(response, 'ZEBRA')
        self.assertNotIn('hand',
                         [zone.kind
                          for zone in response.context['model'].zones])

    def test_a_pending_choice_is_shown_to_its_seat(self):
        seat = self.match.seats.get(position=0)
        seat.private_state = {
            **seat.private_state,
            'hand': [{'id': 'swap', 'label': 'Swap', 'value': 0},
                     *seat.private_state['hand']],
        }
        seat.save(update_fields=['private_state'])
        actions.apply_action(self.match.pk, self.players[0], 'play_card',
                             {'card': 'swap'})

        response = self.client.get(match_url(self.match))
        self.assertContains(response, 'Swap counters with which seat?')

        self.client.force_login(self.players[1])
        other = self.client.get(match_url(self.match))
        self.assertNotContains(other, 'Swap counters with which seat?')

    def test_the_match_page_explains_an_uninstalled_game(self):
        self.match.slug = 'missing-game'
        self.match.save(update_fields=['slug'])

        response = self.client.get(match_url(self.match))

        self.assertEqual(response.status_code, 409)
        self.assertContains(response, 'not installed on this server',
                            status_code=409)
        self.assertContains(response, 'missing-game', status_code=409)

    def test_the_state_poll_stops_for_an_uninstalled_game(self):
        self.match.slug = 'missing-game'
        self.match.save(update_fields=['slug'])

        response = self.client.get(state_url(self.match))

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response['X-Match-Version'],
                         str(self.match.version))


class GameRenderErrorTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.client.force_login(self.players[0])

    def test_the_page_shows_a_public_error_instead_of_crashing(self):
        with mock.patch.object(queries, 'render_model',
                               side_effect=KeyError('vertices')):
            with self.assertLogs('board.queries', level='ERROR'):
                response = self.client.get(match_url(self.match))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response,
                            'There is an internal error with the game.')
        self.assertContains(response, 'Please file a bug report.')
        self.assertNotContains(response, 'vertices')

    @override_settings(DEBUG=True)
    def test_debug_keeps_the_exception_text_on_the_page(self):
        with mock.patch.object(queries, 'render_model',
                               side_effect=KeyError('vertices')):
            with self.assertLogs('board.queries', level='ERROR'):
                response = self.client.get(match_url(self.match))

        self.assertContains(response,
                            'There is an internal error with the game.')
        self.assertContains(response, 'KeyError:')
        self.assertContains(response, 'vertices')

    def test_the_state_fragment_shows_the_same_public_error(self):
        with mock.patch.object(queries, 'render_model',
                               side_effect=KeyError('vertices')):
            with self.assertLogs('board.queries', level='ERROR'):
                response = self.client.get(state_url(self.match))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response,
                            'There is an internal error with the game.')
        self.assertContains(response, f'value="{self.match.version}"')
        self.assertNotContains(response, 'vertices')

    def test_a_same_version_poll_does_not_retry_the_render(self):
        with mock.patch.object(queries, 'render_model',
                               side_effect=KeyError('vertices')):
            with self.assertLogs('board.queries', level='ERROR'):
                first = self.client.get(state_url(self.match))
                second = self.client.get(
                    state_url(self.match),
                    {'since': str(self.match.version)})

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 204)

    def test_an_uninstalled_game_keeps_the_unavailable_page(self):
        with mock.patch.object(queries, 'render_model',
                               side_effect=UnknownGame('missing')):
            response = self.client.get(match_url(self.match))

        self.assertEqual(response.status_code, 409)
        self.assertContains(response, 'not installed', status_code=409)


class HistoryTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()

    def test_history_lists_past_and_future_positions(self):
        match = play_first(self.match, self.players[0])
        match = play_first(match, match.active_seat.player)
        match = undo.undo_last_action(match.pk, self.players[0], force=True)

        steps = queries.history_steps(match)

        self.assertEqual([step['position'] for step in steps], [0, 1, 2])
        self.assertEqual([step['position'] for step in steps
                          if step['current']], [1])
        self.assertEqual([step['position'] for step in steps
                          if step['future']], [2])

    def test_history_skips_an_abandoned_branch(self):
        match = play_first(self.match, self.players[0])
        match = play_first(match, match.active_seat.player)
        match = undo.undo_last_action(match.pk, self.players[0], force=True)
        match = play_first(match, match.active_seat.player)

        steps = queries.history_steps(match)

        self.assertEqual([step['position'] for step in steps], [0, 1, 4])
        self.assertFalse(any(step['future'] for step in steps))

    def test_the_page_offers_redo_after_an_undo(self):
        match = play_first(self.match, self.players[0])
        match = undo.undo_last_action(match.pk, self.players[0], force=True)
        self.client.force_login(self.players[0])

        content = self.client.get(match_url(match)).content.decode()

        self.assertIn('Redo', content)
        self.assertIn('Undo up to', content)


class GridBoardTests(TestCase):
    def test_a_grid_match_renders_its_board(self):
        match, players = started_match(slug='grid-sample-game')
        self.client.force_login(players[0])

        response = self.client.get(match_url(match))

        self.assertContains(response, 'class="board-grid')
        self.assertContains(response, 'kind-hidden')
        self.assertContains(response, 'Grid Sample Game')
        content = response.content.decode()
        self.assertLess(content.index('bootstrap.bundle.min.js'),
                        content.index('js/board-grid.js'))

    def test_the_board_and_blocks_share_the_layout(self):
        match, players = started_match(slug='grid-sample-game')
        self.client.force_login(players[0])

        content = self.client.get(match_url(match)).content.decode()

        self.assertIn('data-board-layout', content)
        self.assertIn('class="board-grid', content)
        self.assertIn('data-flow-column', content)
        self.assertLess(content.index('data-board-column'),
                        content.index('data-side-column'))

    def test_a_card_match_has_no_grid(self):
        match, players = started_match()
        self.client.force_login(players[0])

        response = self.client.get(match_url(match))

        self.assertNotContains(response, 'class="board-grid')


class GraphBoardTests(TestCase):
    def test_a_graph_match_renders_its_board(self):
        match, players = started_match(slug='graph-sample-game')
        self.client.force_login(players[0])

        response = self.client.get(match_url(match))

        self.assertContains(response, 'class="board-graph')
        self.assertContains(response, 'Graph Sample Game')
        self.assertNotContains(response, 'class="board-grid')


class MatchStateTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.spectator = make_player('spectator')
        self.client.force_login(self.players[0])

    def test_a_poll_with_no_change_answers_204(self):
        response = self.client.get(state_url(self.match),
                                   {'since': self.match.version})

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response['X-Match-Version'],
                         str(self.match.version))

    def test_a_poll_after_an_action_carries_the_new_version(self):
        match = play_first(self.match, self.players[0])

        response = self.client.get(state_url(self.match),
                                   {'since': self.match.version})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'data-version="{match.version}"')
        self.assertContains(response, 'data-state-url')
        self.assertContains(response, f'value="{match.version}"')

    def test_a_poll_without_a_version_renders(self):
        self.assertEqual(
            self.client.get(state_url(self.match)).status_code, 200)

    def test_a_poll_with_a_garbled_version_renders(self):
        response = self.client.get(state_url(self.match), {'since': 'soon'})

        self.assertEqual(response.status_code, 200)

    def test_the_fragment_keeps_the_other_hands_out(self):
        mark_hand(self.match, 0, 'ZEBRA')
        mark_hand(self.match, 1, 'UNICORN')

        own = self.client.get(state_url(self.match))
        self.assertContains(own, 'ZEBRA')
        self.assertNotContains(own, 'UNICORN')

        self.client.force_login(self.players[1])
        other = self.client.get(state_url(self.match))
        self.assertContains(other, 'UNICORN')
        self.assertNotContains(other, 'ZEBRA')

    def test_a_spectator_fragment_has_no_hand(self):
        mark_hand(self.match, 0, 'ZEBRA')

        self.client.force_login(self.spectator)
        response = self.client.get(state_url(self.match))

        self.assertNotContains(response, 'ZEBRA')
        self.assertNotIn('hand',
                         [zone.kind
                          for zone in response.context['model'].zones])

    def test_a_poll_during_setup_always_renders(self):
        guild = make_guild()
        waiting = matches.create_match(
            guild=guild, channel_id=1, slug='card-sample-game',
            player=self.players[0], options={'deck_rounds': 1})
        self.client.force_login(self.players[0])
        url = reverse('board:match_state', args=[waiting.pk])

        response = self.client.get(url, {'since': waiting.version})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Waiting for players')
        self.assertNotContains(response, 'id="state-since"')


class QueryCostTests(TestCase):
    def test_the_page_cost_does_not_grow_with_the_seats(self):
        self.assertEqual(self._page_queries(2), self._page_queries(4))

    def _page_queries(self, players):
        match, people = started_match(players=players)
        self.client.force_login(people[0])
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(match_url(match))
        self.assertEqual(response.status_code, 200)
        return len(captured)



class PendingPromptOrderTests(TestCase):
    def setUp(self):
        from tests.games.pending_game import ensure_registered

        ensure_registered()
        self.match, self.players = started_match(
            players=2, slug='pending-reaction-game')
        option = render_model(self.match, self.players[0]).actions[0]
        self.match = actions.apply_action(
            self.match.pk, self.players[0], option.id)
        self.client.force_login(self.players[1])

    def test_the_pending_prompt_is_above_the_board(self):
        content = self.client.get(match_url(self.match)).content.decode()

        status = content.index('class="lead"')
        prompt = content.index('Waiting for an answer')
        board = content.index('data-board-layout')
        self.assertLess(status, prompt)
        self.assertLess(prompt, board)

