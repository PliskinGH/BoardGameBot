"""Tests for the template rows built from a render model."""

from types import SimpleNamespace
from unittest import mock

from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase
from django.utils import translation

from board.renderers import graph, grid, seats, standings, zones
from games.services import log
from bgb_engine.base import (ActionOption, CardView, CellView, GraphEdgeView,
                             GraphNodeView, GraphView, GridEdgeView, GridView,
                             RenderModel, SeatView, TokenView, ZoneView)
from games.services import undo
from games.services.matches import close_match
from tests.factories import play_first, started_match


class GridRowTests(SimpleTestCase):
    def test_a_model_without_a_grid_has_no_rows(self):
        self.assertIsNone(grid.rows(RenderModel()))

    def test_a_grid_keeps_each_cell_and_token(self):
        model = RenderModel(board=GridView(columns=2, rows=2, cells=(
            CellView(column=0, row=0, kind='hidden',
                     tokens=(TokenView(node='0,0', label='1', owner=0),)),
            CellView(column=1, row=0, kind='cache'),
            CellView(column=0, row=1, kind='objective', label='Wendy'),
        )))

        rows = grid.rows(model)

        self.assertEqual(rows['columns'], 2)
        self.assertEqual(len(rows['cells']), 2)
        self.assertEqual(rows['cells'][0][0]['kind'], 'hidden')
        self.assertEqual(rows['cells'][0][0]['tokens'][0]['label'], '1')
        self.assertEqual(rows['cells'][0][1]['kind'], 'cache')
        self.assertEqual(rows['cells'][1][0]['kind'], 'objective')
        self.assertEqual(rows['cells'][1][1]['kind'], 'hidden')

    def test_a_grid_exposes_zero_based_headers(self):
        model = RenderModel(board=GridView(columns=2, rows=1, cells=(
            CellView(column=0, row=0, kind='hidden'),)))

        rows = grid.rows(model)

        self.assertEqual(rows['column_numbers'], [0, 1])
        self.assertEqual(rows['cells'][0][0]['column_number'], 0)
        self.assertEqual(rows['cells'][0][0]['row_number'], 0)

    def test_the_state_includes_a_grid_only_when_there_is_one(self):
        model = RenderModel(
            board=GridView(columns=1, rows=1, cells=(
                CellView(column=0, row=0, kind='hidden'),)),
            status='Playing.')
        html = render_to_string('board/_state.html', {
            'model': model, 'version': 1, 'state_url': '/state/',
            'seats': [], 'zones': [], 'log': [], 'is_setup': False,
            'grid': grid.rows(model)})

        self.assertIn('board-grid', html)

        html = render_to_string('board/_state.html', {
            'model': RenderModel(status='Playing.'), 'version': 1,
            'state_url': '/state/', 'seats': [], 'zones': [], 'log': [],
            'is_setup': False, 'grid': None})
        self.assertNotIn('board-grid', html)

    def test_a_plain_grid_keeps_the_table_mode(self):
        model = RenderModel(board=GridView(columns=1, rows=1, cells=(
            CellView(column=0, row=0, kind='hidden'),)))

        self.assertEqual(grid.rows(model)['mode'], 'table')

    def test_a_hex_grid_uses_svg_polygons(self):
        model = RenderModel(board=GridView(
            columns=2, rows=1, hexes=True,
            cells=(CellView(column=0, row=0, kind='tree'),
                   CellView(column=1, row=0, kind='empty'))))

        rows = grid.rows(model)

        self.assertEqual(rows['mode'], 'svg')
        self.assertEqual(len(rows['cells']), 2)
        self.assertEqual(len(rows['cells'][0]['points'].split()), 6)
        self.assertIn('x', rows['cells'][0])
        self.assertIn('y', rows['cells'][0])
        _x, _y, width, height = (float(value)
                                for value in rows['view_box'].split())
        self.assertGreater(max(width, height), 100)
        self.assertLessEqual(max(width, height), 1200)

    def test_custom_polygon_points_are_preserved(self):
        model = RenderModel(board=GridView(
            columns=1, rows=1, cells=(
                CellView(column=0, row=0, kind='tree',
                         points=((0, 0), (2, 0), (2, 2), (0, 2))),)))

        rows = grid.rows(model)

        self.assertEqual(rows['mode'], 'svg')
        self.assertEqual(len(rows['cells'][0]['points'].split()), 4)

    def test_an_edge_keeps_all_owners_and_draws_a_lane_for_each(self):
        model = RenderModel(board=GridView(
            columns=2, rows=1, cells=(
                CellView(column=0, row=0, kind='tree'),
                CellView(column=1, row=0, kind='empty')),
            edges=(GridEdgeView(source=(0, 0), target=(1, 0),
                                owners=(0, 1, 2, 3, 4, 5)),)))

        rows = grid.rows(model)

        self.assertEqual(rows['edges'][0]['owners'], [0, 1, 2, 3, 4, 5])
        self.assertEqual([lane['owner'] for lane in rows['edges'][0]['lanes']],
                         [0, 1, 2, 3, 4, 5])

    def test_grid_edges_use_seat_colours(self):
        model = RenderModel(
            board=GridView(
                columns=2, rows=2, hexes=True,
                cells=(CellView(column=0, row=0, kind='tree'),
                       CellView(column=1, row=1, kind='empty')),
                edges=(GridEdgeView(source=(0, 0), target=(1, 1),
                                    owners=(2,)),)),
            seats=(SeatView(position=2, label='Red', color='red'),))
        rows = grid.rows(model)

        self.assertEqual(rows['edges'][0]['lanes'][0]['color'],
                         'var(--bgb-seat-red)')
        html = render_to_string('board/_grid.html', {'grid': rows})
        self.assertIn('--lane-color: var(--bgb-seat-red)', html)

    def test_a_custom_hex_colour_is_used_for_grid_edges(self):
        model = RenderModel(
            board=GridView(
                columns=2, rows=2, hexes=True,
                cells=(CellView(column=0, row=0, kind='tree'),
                       CellView(column=1, row=1, kind='empty')),
                edges=(GridEdgeView(source=(0, 0), target=(1, 1),
                                    owners=(2,)),)),
            seats=(SeatView(position=2, label='Moss',
                            color='#7b4bb7'),))
        rows = grid.rows(model)

        self.assertEqual(rows['edges'][0]['lanes'][0]['color'], '#7b4bb7')
        html = render_to_string('board/_grid.html', {'grid': rows})
        self.assertIn('--lane-color: #7b4bb7', html)

    def test_an_unknown_colour_uses_the_positional_fallback(self):
        model = RenderModel(
            board=GridView(
                columns=2, rows=2, hexes=True,
                cells=(CellView(column=0, row=0, kind='tree'),
                       CellView(column=1, row=1, kind='empty')),
                edges=(GridEdgeView(source=(0, 0), target=(1, 1),
                                    owners=(2,)),)),
            seats=(SeatView(position=2, label='Moss', color='moss'),))

        rows = grid.rows(model)

        self.assertEqual(rows['edges'][0]['lanes'][0]['color'],
                         'var(--bgb-seat-green)')

    def test_table_tokens_use_the_seat_colour(self):
        model = RenderModel(
            board=GridView(
                columns=1, rows=1,
                cells=(CellView(column=0, row=0, kind='tree',
                                tokens=(TokenView(node='0,0', label='G1',
                                                  owner=0),)),)),
            seats=(SeatView(position=0, label='Blue', color='blue'),))

        rows = grid.rows(model)

        self.assertEqual(
            rows['cells'][0][0]['tokens'][0]['color'],
            'var(--bgb-seat-blue)')
        html = render_to_string('board/_grid.html', {'grid': rows})
        self.assertIn('--token-color: var(--bgb-seat-blue)', html)

    def test_the_grid_template_renders_svg_edges_and_tokens(self):
        model = RenderModel(board=GridView(
            columns=2, rows=1, hexes=True,
            cells=(CellView(column=0, row=0, kind='tree',
                            tokens=(TokenView(node='0,0', label='G1',
                                              owner=0),)),
                   CellView(column=1, row=1, kind='empty')),
            edges=(GridEdgeView(source=(0, 0), target=(1, 1),
                                kind='path', owners=(0, 1, 2, 3)),)))
        rows = grid.rows(model)

        html = render_to_string('board/_grid.html', {'grid': rows})

        self.assertIn('board-grid-svg', html)
        self.assertIn('board-grid-polygon', html)
        self.assertIn('board-grid-edge-lane', html)
        self.assertIn('owner-3', html)

    def test_a_hex_grid_offers_cell_details_and_zoom_controls(self):
        model = RenderModel(board=GridView(
            columns=1, rows=1, hexes=True,
            cells=(CellView(column=0, row=0, label='North Field',
                            kind='tree',
                            tokens=(TokenView(node='0,0', label='T1',
                                              owner=0),)),)))

        html = render_to_string('board/_grid.html',
                                {'grid': grid.rows(model)})

        self.assertIn('data-board-grid', html)
        self.assertIn('board-grid-stage', html)
        self.assertIn('board-grid-detail-anchor', html)
        self.assertIn('data-board-zoom-in', html)
        self.assertIn('data-board-zoom-out', html)
        self.assertIn('data-board-detail', html)
        self.assertIn('tabindex="0"', html)
        self.assertIn('data-cell-id="0:0"', html)
        self.assertIn('data-cell-label="North Field"', html)
        self.assertIn('board-grid-label', html)
        self.assertIn('data-cell-position="Row 0, column 0"', html)
        self.assertIn('data-cell-tokens="T1"', html)
        self.assertIn('role="group"', html)

    def test_quantity_tokens_render_a_suffix_and_detail(self):
        model = RenderModel(board=GridView(
            columns=1, rows=1, hexes=True,
            cells=(CellView(column=0, row=0, kind='terrain',
                            tokens=(TokenView(node='0,0', label='T',
                                              count=3,
                                              detail='3 tokens'),)),)))

        rows = grid.rows(model)
        token = rows['cells'][0]['tokens'][0]
        html = render_to_string('board/_grid.html', {'grid': rows})

        self.assertEqual(token['count'], 3)
        self.assertEqual(token['detail'], '3 tokens')
        self.assertIn('data-cell-tokens="3 tokens"', html)
        self.assertIn('board-grid-token-count', html)
        self.assertIn('×3', html)
        self.assertIn('r="16"', html)

    def test_token_colours_and_inks_are_readable(self):
        model = RenderModel(board=GridView(
            columns=1, rows=1, hexes=True,
            cells=(CellView(column=0, row=0, label='North Field',
                            kind='terrain',
                            tokens=(TokenView(node='0,0', label='B', count=3,
                                              detail='3 tokens',
                                              color='gold'),
                                    TokenView(node='0,0', label='T', count=1,
                                              detail='1 token',
                                              color='gray'))),),))

        rows = grid.rows(model)
        gold_token, gray_token = rows['cells'][0]['tokens']
        html = render_to_string('board/_grid.html', {'grid': rows})

        self.assertEqual(gold_token['color'], 'var(--bgb-seat-gold)')
        self.assertEqual(gold_token['ink'], '#212529')
        self.assertEqual(gray_token['color'], 'var(--bgb-seat-gray)')
        self.assertEqual(gray_token['ink'], '#fff')
        self.assertIn('--token-color: var(--bgb-seat-gold)', html)
        self.assertIn('--token-ink: #212529', html)
        self.assertIn('--token-color: var(--bgb-seat-gray)', html)
        self.assertIn('board-grid-label', html)
        self.assertIn('data-cell-label="North Field"', html)

    def test_beige_tokens_keep_white_ink(self):
        model = RenderModel(
            board=GridView(
                columns=1, rows=1, hexes=True,
                cells=(CellView(column=0, row=0, kind='terrain',
                                tokens=(TokenView(node='0,0', label='T',
                                                  owner=0),)),)),
            seats=(SeatView(position=0, label='Beige', color='beige'),))

        token = grid.rows(model)['cells'][0]['tokens'][0]

        self.assertEqual(token['color'], 'var(--bgb-seat-beige)')
        self.assertEqual(token['ink'], '#fff')

    def test_six_tokens_fill_top_rows_without_overlapping(self):
        tokens = tuple(TokenView(node='0,0', label=str(index), count=2,
                                 detail=f'{index} tokens')
                       for index in range(6))
        model = RenderModel(board=GridView(
            columns=1, rows=1, hexes=True,
            cells=(CellView(column=0, row=0, kind='terrain',
                            tokens=tokens),)))

        rows = grid.rows(model)
        cell = rows['cells'][0]
        positioned = cell['tokens']

        self.assertEqual([round(token['x'] - cell['x'], 2)
                          for token in positioned],
                         [-18.0, 18.0, -18.0, 18.0, -18.0, 18.0])
        self.assertEqual([round(token['y'] - cell['y'], 2)
                          for token in positioned],
                         [-36.0, -36.0, 0.0, 0.0, 36.0, 36.0])
        self.assertEqual([token['count_anchor'] for token in positioned],
                         ['end', 'start', 'end', 'start', 'end', 'start'])
        self.assertTrue(cell['hide_label'])

    def test_three_tokens_keep_the_cell_name(self):
        model = RenderModel(board=GridView(
            columns=1, rows=1, hexes=True,
            cells=(CellView(column=0, row=0, label='North Field',
                            kind='terrain',
                            tokens=(TokenView(node='0,0', label='T'),
                                    TokenView(node='0,0', label='B'),
                                    TokenView(node='0,0', label='T'))),)))

        cell = grid.rows(model)['cells'][0]
        html = render_to_string('board/_grid.html',
                                {'grid': grid.rows(model)})

        self.assertEqual(round(cell['label_y'] - cell['y'], 2), 40.0)
        self.assertEqual(len(cell['label_lines']), 1)
        self.assertIn('board-grid-label', html)
        self.assertIn('data-cell-label="North Field"', html)

    def test_a_long_cell_name_wraps_to_two_lines(self):
        cells = tuple(
            CellView(column=column, row=0, kind='terrain',
                     label='Northern Post' if column == 0 else '')
            for column in range(10))
        model = RenderModel(board=GridView(
            columns=10, rows=1, hexes=True, cells=cells))

        cell = grid.rows(model)['cells'][0]
        html = render_to_string('board/_grid.html',
                                {'grid': grid.rows(model)})

        self.assertEqual([line['text'] for line in cell['label_lines']],
                         ['Northern', 'Post'])
        self.assertIn('<tspan', html)
        self.assertIn('Northern', html)
        self.assertIn('Post', html)

    def test_four_tokens_keep_the_cell_name(self):
        model = RenderModel(board=GridView(
            columns=1, rows=1, hexes=True,
            cells=(CellView(column=0, row=0, label='North Field',
                            kind='terrain',
                            tokens=tuple(TokenView(node='0,0', label=str(i))
                                         for i in range(4))),)))

        html = render_to_string('board/_grid.html',
                                {'grid': grid.rows(model)})

        self.assertIn('board-grid-label', html)

    def test_five_tokens_hide_the_cell_name(self):
        model = RenderModel(board=GridView(
            columns=1, rows=1, hexes=True,
            cells=(CellView(column=0, row=0, label='North Field',
                            kind='terrain',
                            tokens=tuple(TokenView(node='0,0', label=str(i))
                                         for i in range(5))),)))

        html = render_to_string('board/_grid.html',
                                {'grid': grid.rows(model)})

        self.assertNotIn('board-grid-label', html)
        self.assertIn('data-cell-label="North Field"', html)

    def test_the_grid_template_marks_each_kind_and_meeple(self):
        rows = {
            'columns': 2, 'rows': 1, 'hexes': False,
            'column_numbers': [0, 1],
            'cells': [[
                {'column': 0, 'row': 0, 'label': '',
                 'kind': 'hidden',
                 'tokens': [{'node': '0,0', 'label': '1', 'owner': 0}]},
                {'column': 1, 'row': 0, 'label': 'Wendy',
                 'kind': 'objective', 'tokens': []},
                {'column': 2, 'row': 0, 'label': '', 'kind': 'cache',
                 'tokens': []},
            ]],
        }

        html = render_to_string('board/_grid.html', {'grid': rows})

        self.assertIn('kind-hidden', html)
        self.assertIn('kind-objective', html)
        self.assertIn('kind-cache', html)
        self.assertIn('board-token', html)
        self.assertIn('token-owner-0', html)


class GraphRowTests(SimpleTestCase):
    def model(self, nodes, edges=(), tokens=()):
        return RenderModel(board=GraphView(nodes=nodes, edges=edges,
                                           tokens=tokens))

    def test_a_model_without_a_graph_has_no_rows(self):
        self.assertIsNone(graph.rows(RenderModel()))

    def test_a_graph_keeps_nodes_edges_and_tokens(self):
        model = self.model(
            (GraphNodeView('a', 'A', 0, 0, 'start'),
             GraphNodeView('b', 'B', 10, 0, 'finish')),
            (GraphEdgeView('a', 'b', kind='path', label='road',
                           owners=(0,)),),
            (TokenView('a', '1', 0),))

        rows = graph.rows(model)

        self.assertEqual(rows['view_box'], '0 0 1000 700')
        self.assertEqual(len(rows['nodes']), 2)
        self.assertEqual(rows['nodes'][0]['kind'], 'start')
        self.assertEqual(rows['nodes'][1]['x'], 930.0)
        self.assertEqual(rows['nodes'][0]['tokens'][0]['label'], '1')
        self.assertEqual(rows['edges'][0]['label'], 'road')
        self.assertEqual(rows['edges'][0]['owners'], (0,))

    def test_graph_edges_and_tokens_use_the_seat_colour(self):
        model = RenderModel(
            board=GraphView(
                nodes=(GraphNodeView('a', 'A', 0, 0),
                       GraphNodeView('b', 'B', 10, 0)),
                edges=(GraphEdgeView('a', 'b', kind='path', owners=(0,)),),
                tokens=(TokenView('a', '1', 0),)),
            seats=(SeatView(position=0, label='Moss',
                            color='#7b4bb7'),))

        rows = graph.rows(model)

        self.assertEqual(rows['edges'][0]['color'], '#7b4bb7')
        self.assertEqual(rows['nodes'][0]['tokens'][0]['color'], '#7b4bb7')
        html = render_to_string('board/_graph.html', {'graph': rows})
        self.assertIn('--edge-color: #7b4bb7', html)
        self.assertIn('--token-color: #7b4bb7', html)

    def test_a_single_position_uses_a_circular_fallback(self):
        model = self.model((GraphNodeView('a', 'A'), GraphNodeView('b', 'B')))

        rows = graph.rows(model)

        self.assertNotEqual((rows['nodes'][0]['x'], rows['nodes'][0]['y']),
                            (rows['nodes'][1]['x'], rows['nodes'][1]['y']))

    def test_duplicate_and_unknown_edges_are_dropped(self):
        model = self.model(
            (GraphNodeView('a', 'A', 0, 0), GraphNodeView('b', 'B', 1, 1)),
            (GraphEdgeView('a', 'b'), GraphEdgeView('b', 'a'),
             GraphEdgeView('a', 'missing')))

        self.assertEqual(len(graph.rows(model)['edges']), 1)

    def test_the_graph_template_renders_svg_markup(self):
        model = self.model(
            (GraphNodeView('a', 'A', 0, 0, 'start'),
             GraphNodeView('b', 'B', 10, 0, 'finish')),
            (GraphEdgeView('a', 'b', kind='path'),),
            (TokenView('a', '1', 0),))

        html = render_to_string('board/_graph.html', {
            'graph': graph.rows(model)})

        self.assertIn('board-graph', html)
        self.assertIn('board-graph-edge', html)
        self.assertIn('kind-start', html)
        self.assertIn('kind-finish', html)
        self.assertIn('token-owner-0', html)

    def test_the_state_includes_a_graph_only_when_there_is_one(self):
        model = RenderModel(
            board=GraphView(nodes=(
                GraphNodeView('a', 'A', 0, 0),
                GraphNodeView('b', 'B', 1, 1),
            )), status='Playing.')
        html = render_to_string('board/_state.html', {
            'model': model, 'version': 1, 'state_url': '/state/',
            'seats': [], 'zones': [], 'log': [], 'is_setup': False,
            'graph': graph.rows(model), 'grid': None})

        self.assertIn('board-graph', html)
        self.assertNotIn('board-grid', html)

        html = render_to_string('board/_state.html', {
            'model': RenderModel(status='Playing.'), 'version': 1,
            'state_url': '/state/', 'seats': [], 'zones': [], 'log': [],
            'is_setup': False, 'graph': None, 'grid': None})

        self.assertNotIn('board-graph', html)


class StandingsRowTests(SimpleTestCase):
    def test_scores_become_named_details(self):
        rows = standings.rows({'scores': [
            {'position': 0, 'name': 'Wendy', 'coins': 3, 'total': 5},
            {'position': 1, 'name': 'Guest', 'coins': 2, 'total': 4},
        ]})

        self.assertEqual(rows[0]['name'], 'Wendy')
        self.assertEqual(rows[0]['details'], [('Coins', 3), ('Total', 5)])

    def test_the_standings_template_lists_the_scores(self):
        html = render_to_string('board/_standings.html', {
            'standings': standings.rows({'scores': [
                {'name': 'Wendy', 'coins': 3}]})})

        self.assertIn('Final standings', html)
        self.assertIn('Wendy', html)
        self.assertIn('Coins: 3', html)


class ZoneRowTests(SimpleTestCase):
    def test_a_zone_keeps_its_cards_and_hidden_count(self):
        model = RenderModel(zones=(ZoneView(
            kind='hand', label='Your hand',
            cards=(CardView(id='c1', label='3', value=3),)),))

        self.assertEqual(zones.rows(model), [{
            'kind': 'hand', 'label': 'Your hand', 'private': False,
            'cards': [{'id': 'c1', 'label': '3', 'value': 3,
                       'detail': ''}],
            'hidden_count': None}])

    def test_card_detail_reaches_the_tooltip(self):
        rows = zones.rows(RenderModel(zones=(ZoneView(
            kind='hand', label='Your hand',
            cards=(CardView(id='c1', label='Name',
                            detail='Long text'),)),)))
        html = render_to_string('board/_zones.html', {'zone': rows[0]})

        self.assertIn('zone-card-tooltip', html)
        self.assertIn('role="tooltip"', html)
        self.assertIn('Long text', html)

    def test_a_model_with_nothing_renders_an_empty_state(self):
        html = render_to_string('board/_state.html', {
            'model': RenderModel(status='Nothing yet.'), 'version': 0,
            'state_url': '/state/', 'seats': [], 'zones': [], 'log': [],
            'is_setup': False})

        self.assertIn('Nothing yet.', html)
        self.assertIn('id="state-since"', html)


class SeatRowTests(SimpleTestCase):
    def test_a_seat_keeps_its_counters(self):
        model = RenderModel(seats=(SeatView(
            position=0, label='Wendy', is_active=True,
            counters={'coins': 3}, hidden_cards=2),))

        self.assertEqual(seats.rows(model), [{
            'position': 0, 'label': 'Wendy', 'is_active': True,
            'eliminated': False, 'counters': {'coins': 3},
            'hidden_cards': 2}])

    def test_the_active_badge_follows_the_seat_label(self):
        model = RenderModel(seats=(SeatView(
            position=0, label='Wendy', is_active=True),))

        html = render_to_string('board/_seats.html',
                                {'seats': seats.rows(model)})

        self.assertLess(html.index('Wendy'), html.index('Playing'))

    def test_a_custom_seat_label_is_rendered_unchanged(self):
        model = RenderModel(seats=(SeatView(
            position=0, label='Faction: Shadows', color='blue'),))

        html = render_to_string('board/_seats.html',
                                {'seats': seats.rows(model)})

        self.assertIn('Faction: Shadows', html)
        self.assertNotIn('(Blue)', html)


class LogTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()

    def test_engine_lines_are_kept_oldest_first(self):
        match = play_first(self.match, self.players[0])

        lines = log.entries(match)

        self.assertEqual(lines[0]['seq'], 1)
        self.assertTrue(lines[0]['text'].endswith('.'))
        self.assertEqual(lines[0]['actor'], self.players[0].display_name)

    def test_an_undo_is_described(self):
        match = play_first(self.match, self.players[0])
        match = undo.undo_last_action(match.pk, self.players[0], force=True)

        self.assertEqual(log.entries(match)[-1]['text'], 'Undid step 1.')

    def test_a_redo_is_described(self):
        match = play_first(self.match, self.players[0])
        match = undo.undo_last_action(match.pk, self.players[0], force=True)
        match = undo.redo_last_action(match.pk, self.players[0])

        self.assertEqual(log.entries(match)[-1]['text'], 'Redid step 1.')

    def test_undoing_a_redo_is_described(self):
        match = play_first(self.match, self.players[0])
        match = undo.undo_last_action(match.pk, self.players[0], force=True)
        match = undo.redo_last_action(match.pk, self.players[0])
        match = undo.undo_last_action(match.pk, self.players[0])

        self.assertEqual(log.entries(match)[-1]['text'],
                         'Undid the redo of step 1.')

    def test_the_fallbacks_go_through_the_translation_layer(self):
        match = close_match(self.match.pk, self.players[0])
        with mock.patch.object(log, '_',
                               side_effect=lambda text: f'[{text}]'):
            lines = log.entries(match)

        self.assertEqual(str(lines[-1]['text']), '[Closed the match.]')

    def test_an_undo_passes_its_step_to_the_translation(self):
        match = play_first(self.match, self.players[0])
        match = undo.undo_last_action(match.pk, self.players[0], force=True)
        with mock.patch.object(log, '_', side_effect=lambda text: text):
            lines = log.entries(match)

        self.assertEqual(lines[-1]['text'], 'Undid step 1.')

    def test_a_close_is_described(self):
        match = close_match(self.match.pk, self.players[0])

        self.assertEqual(log.entries(match)[-1]['text'], 'Closed the match.')

    def test_only_the_latest_actions_are_kept(self):
        match = play_first(self.match, self.players[0])

        self.assertEqual(len(log.entries(match, limit=1)), 1)

    def test_a_card_action_fallback_uses_a_label(self):
        action = SimpleNamespace(
            type='card_action:magic-mushling#2:reorder_nutrient', payload={})

        self.assertEqual(str(log._fallback(action)),
                         'Magic Mushling: Reorder nutrient')

    def test_a_plain_action_fallback_has_no_id(self):
        action = SimpleNamespace(type='draw_nutrient', payload={})

        self.assertEqual(str(log._fallback(action)), 'Draw nutrient')


class TranslatedFragmentTests(SimpleTestCase):
    def test_the_fragment_renders_in_another_language(self):
        with translation.override('fr'):
            html = render_to_string('board/_state.html', {
                'model': RenderModel(status='Rien à faire.'),
                'version': 0, 'state_url': '/state/',
                'seats': [], 'zones': [], 'log': [], 'is_setup': False})

        self.assertIn('Rien à faire.', html)

    def test_the_setup_list_numbers_its_seats(self):
        html = render_to_string('board/_state.html', {
            'model': RenderModel(status=''), 'version': 0,
            'state_url': '/state/', 'seats': [], 'zones': [], 'log': [],
            'is_setup': True,
            'setup_seats': [{'number': 1, 'player': ''},
                            {'number': 2, 'player': 'Wendy'}]})

        self.assertIn('Seat 1', html)
        self.assertIn('Open', html)
        self.assertIn('Wendy', html)


class MoveGroupTests(SimpleTestCase):
    def test_the_moves_are_grouped_by_origin(self):
        from types import SimpleNamespace

        option = ActionOption(id='build', label='Build')
        html = render_to_string('board/_moves.html', {
            'action_forms': [{'option': option, 'params': []}],
            'match': SimpleNamespace(pk=1,
                                     guild=SimpleNamespace(discord_id=1)),
            'version': 1})

        self.assertIn('card-header', html)
        self.assertIn('Your actions', html)
        self.assertNotIn('card-title', html)

    def test_a_card_group_is_titled_with_the_card_name(self):
        from types import SimpleNamespace

        option = ActionOption(id='card_action:x:y', label='Swap',
                              group='x', group_label='Death Cap')
        html = render_to_string('board/_moves.html', {
            'action_forms': [{'option': option, 'params': []}],
            'match': SimpleNamespace(pk=1,
                                     guild=SimpleNamespace(discord_id=1)),
            'version': 1})

        self.assertIn('card-title', html)
        self.assertIn('Death Cap', html)
