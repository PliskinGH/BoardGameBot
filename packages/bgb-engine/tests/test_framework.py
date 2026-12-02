"""Tests for the data-driven framework services."""

import copy
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from bgb_engine import (Action, ActionOption, Context, HandlerRegistry,
                        IllegalAction, LogEntry, PendingRef, RenderModel,
                        SeatRef, Setup)
from bgb_engine.framework import (AbstractGame, DeckManager, DeckSpec,
                                  FlowController, PromptHandler, RulesPack,
                                  ReactionEngine, ReactionHandler,
                                  ReactionOutcome, ReactionWindow, ViewBuilder,
                                  validate_handlers)
from bgb_engine.primitives.phases import PhaseMachine


def seats(count):
    return tuple(SeatRef(position=index, name=f'P{index + 1}')
                 for index in range(count))


class TinyGame(AbstractGame):
    slug = 'tiny'
    name = 'Tiny'
    version = 1
    min_players = 2
    max_players = 2
    phases = ('play', 'finished')
    initial_phase_name = 'play'

    def build_setup(self, options, seat_refs, seed):
        return Setup(state={'over': False, 'turn': 0}, hidden={},
                     private={seat.position: {} for seat in seat_refs})

    def active_actions(self, ctx, actor):
        return (ActionOption(id='pass', label='Pass'),)

    def apply_active(self, ctx, action):
        if action.id != 'pass':
            raise IllegalAction('Only pass is legal.')
        state = copy.deepcopy(ctx.state)
        state['turn'] = int(state['turn']) + 1
        log = (LogEntry(f'{self._name(ctx, action.actor)} passed.'),)
        if state['turn'] >= 2:
            return self.flow.finish(state, self.scores(ctx), log)
        return self.flow.transition(
            state, phase='play',
            active=self.flow.next_seat(ctx.seats, action.actor), log=log)

    def is_over(self, ctx):
        return bool(ctx.state.get('over'))

    def scores(self, ctx):
        return [{'position': seat.position, 'total': 1}
                for seat in ctx.seats]


class PackTests(unittest.TestCase):
    def _write_pack(self, directory, actions):
        data = Path(directory)
        (data / 'rules.json').write_text(json.dumps({
            'schema_version': 1,
            'players': {'min': 2, 'max': 3},
            'phases': ['play', 'finished'],
            'initial_phase': 'play',
            'decks': {'cards': {'file': 'cards.json', 'key': 'cards'}},
            'abilities': {'actions': 'actions.json',
                          'reactions': 'reactions.json'},
            'board': {'file': 'board_{players}p.json'},
            'scoring': {'counters': ['points']},
            'config': {'rounds': 3},
        }), encoding='utf-8')
        (data / 'cards.json').write_text(
            json.dumps({'cards': [{'id': 'a'}]}), encoding='utf-8')
        (data / 'actions.json').write_text(
            json.dumps(actions), encoding='utf-8')
        (data / 'reactions.json').write_text(json.dumps({}), encoding='utf-8')

    def test_load_reads_the_manifest_and_data(self):
        with tempfile.TemporaryDirectory() as directory:
            self._write_pack(directory, {'build': {'handler': 'build'}})
            pack = RulesPack.load(Path(directory))
            self.assertEqual(pack.phases, ('play', 'finished'))
            self.assertEqual(pack.min_players, 2)
            self.assertEqual(pack.max_players, 3)
            self.assertEqual(pack.cards('cards'), [{'id': 'a'}])
            self.assertEqual(pack.board_file(3).name, 'board_3p.json')

    def test_a_bad_schema_version_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            self._write_pack(directory, {})
            (Path(directory) / 'rules.json').write_text(
                json.dumps({'schema_version': 99}), encoding='utf-8')
            with self.assertRaises(ValueError):
                RulesPack.load(Path(directory))

    def test_config_and_conversion(self):
        with tempfile.TemporaryDirectory() as directory:
            self._write_pack(directory, {})
            pack = RulesPack.load(Path(directory))
            self.assertEqual(pack.config['rounds'], 3)
            self.assertEqual(pack.deck_spec('cards').file, 'cards.json')
            self.assertEqual(
                pack.cards('cards', convert=lambda row: row['id']), ['a'])

    def test_validate_handlers_rejects_an_unknown_handler(self):
        with tempfile.TemporaryDirectory() as directory:
            self._write_pack(directory, {'build': {'handler': 'missing'}})
            pack = RulesPack.load(Path(directory))
            actions = HandlerRegistry('action')
            reactions = HandlerRegistry('reaction')
            with self.assertRaises(ValueError):
                validate_handlers(pack, actions, reactions)


class DeckTests(unittest.TestCase):
    def _manager(self, deck, discard=None):
        hidden = {'deck': list(deck)}
        state = {'discard': list(discard or [])}
        private = {0: {'hand': []}, 1: {'hand': []}}
        return DeckManager(hidden, state, private, 'deck', 'discard', seed=5,
                           salt='test')

    def test_draw_is_deterministic(self):
        first = self._manager([{'id': str(i)} for i in range(3)])
        second = self._manager([{'id': str(i)} for i in range(3)])
        self.assertEqual(first.draw(0), second.draw(0))
        self.assertEqual(first.hand(0), second.hand(0))

    def test_reshuffle_moves_the_discard_into_the_deck(self):
        manager = self._manager([], discard=[{'id': 'a'}, {'id': 'b'}])
        card = manager.draw(0)
        self.assertIsNotNone(card)
        self.assertEqual(manager.state['discard'], [])
        self.assertEqual(manager.count(), 1)

    def test_remove_and_discard_move_cards(self):
        manager = self._manager([{'id': 'a'}, {'id': 'b'}])
        manager.draw(0)
        manager.draw(0)
        self.assertIsNotNone(manager.remove(0, 'a'))
        self.assertEqual([card['id'] for card in manager.hand(0)], ['b'])
        self.assertIsNotNone(manager.discard(0, 'b'))
        self.assertEqual(manager.state['discard'], [{'id': 'b'}])

    def test_take_does_not_append_and_over_limit(self):
        manager = self._manager([{'id': 'a'}, {'id': 'b'}, {'id': 'c'}])
        manager.limit = 1
        card = manager.take(0)
        assert card is not None
        self.assertEqual(card['id'], 'a')
        self.assertEqual(manager.hand(0), [])
        self.assertFalse(manager.over_limit(0))
        manager.draw(0)
        manager.draw(0)
        self.assertTrue(manager.over_limit(0))


class FlowTests(unittest.TestCase):
    def test_next_seat_wraps(self):
        flow = FlowController(PhaseMachine(('play', 'finished')), 'play')
        refs = seats(3)
        self.assertEqual(flow.next_seat(refs, 2), 0)
        self.assertEqual(flow.next_seat(refs, 0), 1)

    def test_finish_sets_over_and_emits_the_outbox(self):
        flow = FlowController(PhaseMachine(('play', 'finished')), 'play')
        transition = flow.finish({'over': False}, [{'position': 0}])
        self.assertTrue(transition.over)
        self.assertIsNone(transition.active)
        self.assertEqual(transition.outbox[0].kind, 'match_over')
        self.assertEqual(transition.state['over'], True)


class ReactionTests(unittest.TestCase):
    class Always(ReactionHandler):
        def legal(self, window):
            return window.event == 'path_built'

        def handle(self, window):
            return ReactionOutcome(log=(LogEntry('reacted'),))

    def test_candidates_finds_legal_reactions(self):
        registry = HandlerRegistry('reaction')
        registry.register('always', self.Always(), events=('path_built',))
        engine = ReactionEngine(registry)
        private = {0: {'hand': [{'id': 'a', 'reactions': [
            {'handler': 'always'}]}]}}
        found = engine.candidates(None, None, 0, 'path_built', {}, {},
                                  private)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][0]['id'], 'a')


class ViewTests(unittest.TestCase):
    def test_seat_views_and_pending(self):
        refs = seats(2)
        ctx = Context(slug='x', seed=1, options={}, state={}, hidden={},
                      private={}, seats=refs, phase='play', active=0,
                      pending=(PendingRef(seat=1, kind='react',
                                          label='React?'),))
        views = ViewBuilder.seat_views(
            ctx, label=lambda c, p: f'P{p + 1}',
            counters=lambda c, p: {'points': p})
        self.assertEqual(views[0].counters, {'points': 0})
        self.assertTrue(views[0].is_active)
        pending = ViewBuilder.pending_view(ctx, 1)
        self.assertIsNotNone(pending)
        self.assertEqual(pending.kind, 'react')
        self.assertIsNone(ViewBuilder.pending_view(ctx, 0))


class GameTests(unittest.TestCase):
    def _context(self, game, state, hidden, private, seat_refs, phase, active,
                 pending=()):
        return Context(slug=game.slug, seed=1, options={}, state=state,
                       hidden=hidden, private=private, seats=seat_refs,
                       phase=phase, active=active, pending=pending)

    def test_a_tiny_game_plays_to_the_end(self):
        game = TinyGame()
        refs = seats(2)
        setup = game.setup({}, refs, seed=1)
        state, hidden = setup.state, setup.hidden
        private = setup.private
        phase, active, pending = game.initial_phase(), 0, ()
        outbox = ()
        for _ in range(10):
            ctx = self._context(game, state, hidden, private, refs, phase,
                                active, pending)
            if game.is_over(ctx):
                break
            option = game.legal_actions(ctx, active)[0]
            transition = game.apply(
                ctx, Action(actor=active, id=option.id, params={}))
            state = transition.state
            hidden = {**hidden, **transition.hidden}
            for position, patch in transition.private.items():
                private[position] = {**private.get(position, {}), **patch}
            phase = transition.phase or phase
            active = transition.active if transition.active is not None else active
            outbox = transition.outbox or outbox
        self.assertTrue(game.is_over(
            self._context(game, state, hidden, private, refs, phase, active)))
        self.assertEqual(outbox[0].kind, 'match_over')
        model = game.view(
            self._context(game, state, hidden, private, refs, phase, active),
            None)
        self.assertIsInstance(model, RenderModel)
        json.dumps(asdict(model))


class HandLimitGame(AbstractGame):
    slug = 'hand-limit'
    name = 'Hand Limit'
    phases = ('play', 'finished')
    initial_phase_name = 'play'

    def __init__(self) -> None:
        pack = RulesPack(
            data_dir=Path('.'), phases=('play', 'finished'),
            initial_phase='play', min_players=2, max_players=2,
            decks={'hand': DeckSpec(file='hand.json', private='hand',
                                    limit=1)},
            abilities={}, board={}, scoring={})
        super().__init__(pack)

    def build_setup(self, options, seat_refs, seed):
        return Setup(state={}, private={seat.position: {}
                                        for seat in seat_refs})


class HandLimitTests(unittest.TestCase):
    def test_discard_pending_only_when_over_limit(self):
        game = HandLimitGame()
        private = {0: {'hand': [{'id': 'a'}, {'id': 'b'}]}}
        self.assertEqual(game.hand_limit(0), 1)
        self.assertTrue(game.over_hand_limit(private, 0))
        pending = game.discard_pending(private, 0)
        assert pending is not None
        self.assertEqual(pending.options, ('a', 'b'))
        private[0]['hand'] = [{'id': 'a'}]
        self.assertFalse(game.over_hand_limit(private, 0))
        self.assertIsNone(game.discard_pending(private, 0))


class ReactionConstantsTests(unittest.TestCase):
    def test_the_single_reaction_form_is_read(self):
        engine = ReactionEngine(HandlerRegistry('reaction'))
        self.assertEqual(
            len(engine.reactions({'reaction': {'handler': 'x'}})), 1)
        self.assertEqual(
            len(engine.reactions({'reactions': [{'handler': 'x'}]})), 1)
        self.assertEqual(engine.reactions({}), ())

    def test_shared_constants_are_importable(self):
        from bgb_engine.framework.constants import (HAND_KEY, ID_KEY,
                                                    MATCH_OVER_OUTBOX,
                                                    REACTION_KEY)

        self.assertEqual(HAND_KEY, 'hand')
        self.assertEqual(ID_KEY, 'id')
        self.assertEqual(MATCH_OVER_OUTBOX, 'match_over')
        self.assertEqual(REACTION_KEY, 'reaction')


if __name__ == '__main__':
    unittest.main()