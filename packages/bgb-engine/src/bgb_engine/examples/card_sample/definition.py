"""A minimal numbered-card scoring game, built on the data-driven framework.

CardSampleGame uses hands, shared hidden state, counters, phases, turn order
and a pending choice, which is the surface a real game needs. It is an
original sample, not an adaptation of a published game.
"""

import copy
from pathlib import Path
from typing import Any, cast

from ... import (Action, ActionOption, CardView, Context, HandlerRegistry,
                 IllegalAction, LogEntry, OutboxItem, Param, PendingSpec,
                 PendingView, RenderModel, SeatRef, SeatView, Setup,
                 Transition, ZoneView)
from ...framework import AbstractGame, DeckManager, PromptHandler, RulesPack
from ...primitives.counters import Counters
from ...primitives.pending import for_seat
from ...primitives.projection import hand_view
from ...primitives.zones import Card, find, shuffled

VERSION = 1
SWAP = 0
COINS = 'coins'
VALUES_KEY = 'values'
STARTING_CARDS_KEY = 'starting_cards'
DECK_ROUNDS_KEY = 'deck_rounds'
STARTING_CARDS_MIN_KEY = 'starting_cards_min'
STARTING_CARDS_MAX_KEY = 'starting_cards_max'
DECK_ROUNDS_MIN_KEY = 'deck_rounds_min'
DECK_ROUNDS_MAX_KEY = 'deck_rounds_max'
DATA = Path(__file__).with_name('data')


class SwapTargetPrompt:
    """The pending choice that asks which seat to swap counters with."""

    def options(self, game: Any, ctx: Context, seat: int,
                prompt: Any) -> tuple[ActionOption, ...]:
        return (ActionOption(
            id='resolve_choice', label=prompt.label,
            params=(Param('target', 'Target', kind='seat',
                          options=prompt.options),)),)

    def apply(self, game: Any, ctx: Context, action: Action, prompt: Any,
              state: dict[str, Any], hidden: dict[str, Any],
              private: dict[int, dict[str, Any]]) -> Transition:
        return cast(Transition, game._resolve(ctx, action, state, hidden,
                                              private))


PROMPT_HANDLERS: HandlerRegistry[PromptHandler] = HandlerRegistry('prompt')
PROMPT_HANDLERS.register('swap_target', SwapTargetPrompt())


class CardSampleGame(AbstractGame):
    """Play a card to score its value; the swap card trades counters."""

    slug = 'card-sample-game'
    name = 'Card Sample Game'
    version = VERSION
    capabilities = frozenset({'hands', 'counters', 'pending', 'private'})
    prompt_handlers = PROMPT_HANDLERS

    def __init__(self, pack: RulesPack | None = None) -> None:
        super().__init__(pack or RulesPack.load(DATA))
        config = self.require_pack().config
        self.values = tuple(config[VALUES_KEY])
        self.starting_cards = int(config[STARTING_CARDS_KEY])
        self.deck_rounds = int(config[DECK_ROUNDS_KEY])
        self.starting_cards_min = int(config[STARTING_CARDS_MIN_KEY])
        self.starting_cards_max = int(config[STARTING_CARDS_MAX_KEY])
        self.deck_rounds_min = int(config[DECK_ROUNDS_MIN_KEY])
        self.deck_rounds_max = int(config[DECK_ROUNDS_MAX_KEY])

    def validate_setup(self, options: dict[str, Any],
                       seats: tuple[SeatRef, ...]) -> None:
        super().validate_setup(options, seats)
        count = options.get('starting_cards', self.starting_cards)
        if not isinstance(count, int) or not (
                self.starting_cards_min <= count <= self.starting_cards_max):
            raise ValueError(
                f'starting_cards must be an integer from '
                f'{self.starting_cards_min} to {self.starting_cards_max}.')
        rounds = options.get('deck_rounds', self.deck_rounds)
        if not isinstance(rounds, int) or not (
                self.deck_rounds_min <= rounds <= self.deck_rounds_max):
            raise ValueError(
                f'deck_rounds must be an integer from '
                f'{self.deck_rounds_min} to {self.deck_rounds_max}.')

    def build_setup(self, options: dict[str, Any],
                    seats: tuple[SeatRef, ...], seed: int) -> Setup:
        count = options.get('starting_cards', self.starting_cards)
        rounds = options.get('deck_rounds', self.deck_rounds)
        deck = shuffled(self.deck(len(seats), rounds), seed=seed, salt='deal')
        private = {}
        for seat in seats:
            hand, deck = deck[:count], deck[count:]
            private[seat.position] = {
                'hand': [card.to_dict() for card in hand]}
        state = {
            'counters': {COINS: [0] * len(seats)},
            'discard': [],
            'deck_count': len(deck),
        }
        hidden = {'deck': [card.to_dict() for card in deck]}
        return Setup(state=state, hidden=hidden, private=private)

    def deck(self, player_count: int,
             rounds: int | None = None) -> list[Card]:
        """Return the cards a table of ``player_count`` plays with."""
        rounds = self.deck_rounds if rounds is None else rounds
        cards = []
        for index in range(len(self.values) * rounds * player_count):
            value = self.values[index % len(self.values)]
            label = 'Swap' if value == SWAP else str(value)
            cards.append(Card(id=f'c{index:02d}', label=label, value=value))
        return cards

    def active_actions(self, ctx: Context,
                       actor: int) -> tuple[ActionOption, ...]:
        hand = self._hand(ctx, actor)
        if not hand:
            return (ActionOption(id='pass', label='Pass'),)
        return (ActionOption(
            id='play_card', label='Play a card',
            params=(Param('card', 'Card', kind='card',
                          options=tuple(card['id'] for card in hand)),)),)

    def apply_active(self, ctx: Context, action: Action) -> Transition:
        legal = {option.id for option in self.active_actions(ctx, action.actor)}
        if action.id not in legal:
            raise IllegalAction(f'{action.id!r} is not legal here.')
        state = copy.deepcopy(ctx.state)
        hidden = copy.deepcopy(ctx.hidden)
        private = {position: copy.deepcopy(values)
                   for position, values in ctx.private.items()}
        if action.id == 'play_card':
            return self._play(ctx, action, state, hidden, private)
        if action.id == 'resolve_choice':
            return self._resolve(ctx, action, state, hidden, private)
        return self._pass(ctx, action, state, hidden, private)

    def view(self, ctx: Context, position: int | None) -> RenderModel:
        state = ctx.state
        counters = Counters.from_dict(state.get('counters', {}))
        zones = []
        if position is not None:
            cards = [Card.from_dict(entry)
                     for entry in self._hand(ctx, position)]
            visible, hidden_count = hand_view(cards, owned=True)
            zones.append(ZoneView(
                kind='hand', label='Your hand',
                cards=tuple(CardView(id=card.id, label=card.label,
                                     value=card.value) for card in visible),
                hidden_count=hidden_count, private=True))
        zones.append(ZoneView(
            kind='discard', label='Discard',
            cards=tuple(CardView(id=card['id'], label=card['label'],
                                 value=card['value'])
                        for card in state.get('discard', []))))
        zones.append(ZoneView(kind='deck', label='Deck',
                              hidden_count=state.get('deck_count', 0)))

        seats = []
        for seat in ctx.seats:
            owned = seat.position == position
            _, hidden_count = hand_view(
                [Card.from_dict(entry)
                 for entry in self._hand(ctx, seat.position)], owned=owned)
            seats.append(SeatView(
                position=seat.position,
                label=self._name(ctx, seat.position),
                is_active=seat.position == ctx.active,
                counters={COINS: counters.get(COINS, seat.position)},
                hidden_cards=hidden_count or 0))

        choice = for_seat(ctx.pending, position) if position is not None else None
        pending = (PendingView(kind=choice.kind, label=choice.label,
                               options=choice.options) if choice else None)
        actions = (self.legal_actions(ctx, position)
                   if position is not None else ())
        return RenderModel(zones=tuple(zones), seats=tuple(seats),
                           actions=actions, pending=pending,
                           status=self._status(ctx))

    def summary(self, ctx: Context,
                position: int | None) -> dict[str, Any]:
        return {'phase': ctx.phase, 'active': ctx.active,
                'scores': self.scores(ctx)}

    def is_over(self, ctx: Context) -> bool:
        if ctx.pending:
            return False
        if ctx.state.get('over'):
            return True
        return (ctx.state.get('deck_count', 0) == 0
                and all(not values.get('hand')
                        for values in ctx.private.values()))

    def scores(self, ctx: Context) -> list[dict[str, Any]]:
        counters = Counters.from_dict(ctx.state.get('counters', {}))
        rows = [{'position': seat.position,
                 'name': self._name(ctx, seat.position),
                 'coins': counters.get(COINS, seat.position)}
                for seat in ctx.seats]
        return sorted(rows, key=lambda row: row['coins'], reverse=True)

    def _play(self, ctx: Context, action: Action, state: dict[str, Any],
              hidden: dict[str, Any],
              private: dict[int, dict[str, Any]]) -> Transition:
        card_id = action.params.get('card')
        if not isinstance(card_id, str):
            raise IllegalAction('Pick one of your cards.')
        hand = private[action.actor]['hand']
        card = find([Card.from_dict(entry) for entry in hand], card_id)
        if card is None:
            raise IllegalAction('That card is not in your hand.')
        hand = [entry for entry in hand if entry['id'] != card_id]
        private[action.actor]['hand'] = hand
        state['discard'].append(card.to_dict())
        log = [LogEntry(f'{self._name(ctx, action.actor)} played '
                        f'{card.label}.')]

        if card.value == SWAP:
            targets = tuple(seat.position for seat in ctx.seats
                            if seat.position != action.actor)
            return Transition(
                state=state, hidden=hidden,
                private={action.actor: {'hand': hand}},
                pending=(PendingSpec(
                    seat=action.actor, kind='swap_target',
                    label='Swap counters with which seat?',
                    options=targets),),
                log=tuple(log), active=action.actor)
        counters = Counters.from_dict(state['counters'])
        state['counters'] = counters.with_add(
            COINS, action.actor, card.value).as_dict()
        return self._end_turn(ctx, state, hidden, private, action.actor, log)

    def _resolve(self, ctx: Context, action: Action, state: dict[str, Any],
                 hidden: dict[str, Any],
                 private: dict[int, dict[str, Any]]) -> Transition:
        choice = for_seat(ctx.pending, action.actor)
        if choice is None:
            raise IllegalAction('You have no choice to resolve.')
        target = action.params.get('target')
        if not isinstance(target, int):
            raise IllegalAction('Pick one of the offered seats.')
        if target not in choice.options:
            raise IllegalAction('That target is not offered.')
        counters = Counters.from_dict(state['counters'])
        state['counters'] = counters.with_swap(
            COINS, action.actor, target).as_dict()
        log = [LogEntry(f'{self._name(ctx, action.actor)} swapped counters '
                        f'with {self._name(ctx, target)}.')]
        close = PendingSpec(seat=action.actor, kind=choice.kind, close=True)
        return self._end_turn(ctx, state, hidden, private, action.actor, log,
                              pending=(close,))

    def _pass(self, ctx: Context, action: Action, state: dict[str, Any],
              hidden: dict[str, Any],
              private: dict[int, dict[str, Any]]) -> Transition:
        log = [LogEntry(f'{self._name(ctx, action.actor)} passed.')]
        return self._end_turn(ctx, state, hidden, private, action.actor, log,
                              draw=False)

    def _end_turn(self, ctx: Context, state: dict[str, Any],
                  hidden: dict[str, Any], private: dict[int, dict[str, Any]],
                  actor: int, log: list[LogEntry], *, draw: bool = True,
                  pending: tuple[PendingSpec, ...] = ()) -> Transition:
        if draw:
            DeckManager(hidden, state, private, 'deck', 'discard',
                        seed=ctx.seed, salt='deal',
                        count_key='deck_count').draw(actor, reshuffle=False)
        patch = {actor: {'hand': private[actor]['hand']}}

        over = (state['deck_count'] == 0
                and all(not values.get('hand')
                        for values in private.values()))
        if over:
            return Transition(
                state=state, hidden=hidden, private=patch, pending=pending,
                log=tuple(log), outbox=(OutboxItem(
                    kind='match_over',
                    payload={'scores': self._scores_from_state(ctx, state)}),),
                active=None, phase=self.flow.phases.last, over=True)
        return Transition(state=state, hidden=hidden, private=patch,
                          pending=pending, log=tuple(log),
                          active=self.flow.next_seat(ctx.seats, actor),
                          phase=self.flow.first())

    def _scores_from_state(self, ctx: Context,
                           state: dict[str, Any]) -> list[dict[str, Any]]:
        counters = Counters.from_dict(state.get('counters', {}))
        return [{'position': seat.position,
                 'name': self._name(ctx, seat.position),
                 'coins': counters.get(COINS, seat.position)}
                for seat in ctx.seats]

    def _status(self, ctx: Context) -> str:
        if self.is_over(ctx):
            return 'Game over.'
        if ctx.active is None:
            return 'No active seat.'
        return f'{self._name(ctx, ctx.active)} to act.'