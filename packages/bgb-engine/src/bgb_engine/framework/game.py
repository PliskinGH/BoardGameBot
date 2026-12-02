"""A data-driven base game that composes the framework services."""

from __future__ import annotations

import copy
from abc import ABC, abstractmethod
from typing import Any

from ..base import (Action, ActionOption, Context, GraphView, GridView,
                    IllegalAction, PendingSpec, RenderModel, SeatRef, Setup,
                    Transition, ZoneView)
from ..primitives.handlers import HandlerRegistry
from ..primitives.phases import PhaseMachine
from .constants import (ACTION_PHASE, ACTIVE_KEY, ACTIONS_KEY,
                        CARD_ACTION_PREFIX, DISCARD_PENDING, FINISHED_PHASE,
                        HANDLER_KEY, HAND_KEY, ID_KEY, KIND_KEY, LABEL_KEY,
                        NAME_KEY, OVER_KEY, PHASE_KEY, PLAY_PHASE, PROMPT_PENDING,
                        REACTION_PENDING, SCORES_KEY, TEXT_KEY)
from .flow import FlowController
from .pack import RulesPack
from .prompts import PromptManager
from .protocols import ActionHandler, PromptHandler, ReactionHandler
from .reactions import ReactionEngine
from .view import ViewBuilder


class AbstractGame(ABC):
    """Abstract base that owns the generic loops and calls game hooks."""

    slug: str = ''
    name: str = ''
    version: int = 1
    min_players: int = 2
    max_players: int = 4
    capabilities: frozenset[str] = frozenset()
    phases: tuple[str, ...] = (PLAY_PHASE, FINISHED_PHASE)
    initial_phase_name: str = PLAY_PHASE

    action_handlers: HandlerRegistry[ActionHandler] = HandlerRegistry(ACTION_PHASE)
    reaction_handlers: HandlerRegistry[ReactionHandler] = HandlerRegistry(
        REACTION_PENDING)
    prompt_handlers: HandlerRegistry[PromptHandler] = HandlerRegistry(PROMPT_PENDING)

    def __init__(self, pack: RulesPack | None = None) -> None:
        self.pack = pack
        self.load_data()
        if pack is not None:
            self.min_players = pack.min_players
            self.max_players = pack.max_players
            if pack.phases:
                self.phases = pack.phases
            if pack.initial_phase:
                self.initial_phase_name = pack.initial_phase
        self.flow = FlowController(PhaseMachine(self.phases),
                                   self.initial_phase_name)
        self.reactions = ReactionEngine(self.reaction_handlers)
        self.prompts = PromptManager(self.prompt_handlers)

    def load_data(self) -> None:
        """Build registries or typed data from the pack; override when needed."""

    def require_pack(self) -> RulesPack:
        if self.pack is None:
            raise ValueError(f'{self.name} needs a rules pack.')
        return self.pack

    def hand_limit(self, seat: int) -> int | None:
        if self.pack is None:
            return None
        for spec in self.pack.decks.values():
            if spec.private is not None and spec.limit is not None:
                return spec.limit
        return None

    def over_hand_limit(self, private: dict[int, dict[str, Any]],
                        seat: int) -> bool:
        limit = self.hand_limit(seat)
        if limit is None:
            return False
        return len(private.get(seat, {}).get(HAND_KEY, [])) > limit

    def discard_pending(self, private: dict[int, dict[str, Any]],
                        seat: int) -> PendingSpec | None:
        if not self.over_hand_limit(private, seat):
            return None
        hand = private.get(seat, {}).get(HAND_KEY, [])
        return PendingSpec(seat=seat, kind=DISCARD_PENDING,
                           options=tuple(card[ID_KEY] for card in hand))

    # Hooks a game overrides.
    @abstractmethod
    def build_setup(self, options: dict[str, Any],
                    seats: tuple[SeatRef, ...], seed: int) -> Setup:
        raise NotImplementedError

    def active_actions(self, ctx: Context,
                       actor: int) -> tuple[ActionOption, ...]:
        return ()

    def apply_active(self, ctx: Context, action: Action) -> Transition:
        raise IllegalAction(f'{action.id!r} is not legal here.')

    def zones(self, ctx: Context,
              position: int | None) -> tuple[ZoneView, ...]:
        return ()

    def board_view(self, ctx: Context,
                   position: int | None) -> GraphView | GridView | None:
        return None

    def seat_label(self, ctx: Context, position: int) -> str:
        seat = ctx.seat(position)
        return seat.name or f'Seat {position + 1}'

    def seat_color(self, ctx: Context, position: int) -> str:
        return ''

    def seat_counters(self, ctx: Context, position: int) -> dict[str, int]:
        return {}

    def card_actions_available(self, ctx: Context) -> bool:
        return True

    def status(self, ctx: Context) -> str:
        return ''

    def is_over(self, ctx: Context) -> bool:
        return bool(ctx.state.get(OVER_KEY))

    def scores(self, ctx: Context) -> list[dict[str, Any]]:
        return []

    # The contract.
    def validate_setup(self, options: dict[str, Any],
                       seats: tuple[SeatRef, ...]) -> None:
        if not self.min_players <= len(seats) <= self.max_players:
            raise ValueError(f'{self.name} seats {self.min_players} to '
                             f'{self.max_players} players.')
        if len({seat.position for seat in seats}) != len(seats):
            raise ValueError('Seat positions must be unique.')

    def setup(self, options: dict[str, Any], seats: tuple[SeatRef, ...],
              seed: int) -> Setup:
        self.validate_setup(options, seats)
        return self.build_setup(options, seats, seed)

    def initial_phase(self) -> str:
        return self.flow.first()

    def legal_actions(self, ctx: Context,
                      actor: int) -> tuple[ActionOption, ...]:
        if self.is_over(ctx):
            return ()
        prompt = self.prompts.for_seat(ctx, actor)
        if prompt is not None:
            return self.prompts.options(self, ctx, actor, prompt)
        if ctx.pending or ctx.active != actor:
            return ()
        actions = tuple(self.active_actions(ctx, actor))
        if self.card_actions_available(ctx):
            actions += self.card_action_options(ctx, actor)
        return actions

    def apply(self, ctx: Context, action: Action) -> Transition:
        if self.is_over(ctx):
            raise IllegalAction('The game is over.')
        prompt = self.prompts.for_seat(ctx, action.actor)
        if prompt is not None:
            state, hidden, private = self.copies(ctx)
            return self.prompts.apply(self, ctx, action, prompt, state, hidden,
                                      private)
        if ctx.pending:
            raise IllegalAction('Waiting for an open choice.')
        if action.actor != ctx.active:
            raise IllegalAction('It is not your turn.')
        if action.id.startswith(CARD_ACTION_PREFIX):
            if not self.card_actions_available(ctx):
                raise IllegalAction('That card ability is not available now.')
            return self.apply_card_action(ctx, action)
        return self.apply_active(ctx, action)

    def view(self, ctx: Context, position: int | None) -> RenderModel:
        seats = ViewBuilder.seat_views(
            ctx, label=self.seat_label, counters=self.seat_counters,
            color=self.seat_color)
        actions = (self.legal_actions(ctx, position)
                   if position is not None else ())
        return RenderModel(
            board=self.board_view(ctx, position),
            zones=self.zones(ctx, position), seats=seats, actions=actions,
            pending=ViewBuilder.pending_view(ctx, position),
            status=self.status(ctx))

    def summary(self, ctx: Context,
                position: int | None) -> dict[str, Any]:
        return {PHASE_KEY: ctx.phase, ACTIVE_KEY: ctx.active,
                SCORES_KEY: self.scores(ctx)}

    # Shared helpers.
    def copies(self, ctx: Context) -> tuple[dict[str, Any], dict[str, Any],
                                            dict[int, dict[str, Any]]]:
        return (copy.deepcopy(ctx.state), copy.deepcopy(ctx.hidden),
                {position: copy.deepcopy(values)
                 for position, values in ctx.private.items()})

    def _state_hidden(self, ctx: Context) -> tuple[
            dict[str, Any], dict[str, Any], dict[int, dict[str, Any]]]:
        return self.copies(ctx)

    def _result(self, state: dict[str, Any], **kwargs: Any) -> Transition:
        kwargs.setdefault(PHASE_KEY, state.get(PHASE_KEY, self.flow.first()))
        kwargs.setdefault(ACTIVE_KEY, state.get(ACTIVE_KEY))
        return Transition(state=state, **kwargs)

    def _name(self, ctx: Context, position: int | None) -> str:
        if position is None:
            return 'Spectator'
        return self.seat_label(ctx, position)

    def _hand(self, ctx: Context, seat: int) -> list[dict[str, Any]]:
        return list(ctx.private.get(seat, {}).get(HAND_KEY, []))

    def _card(self, ctx: Context, seat: int,
              card_id: str) -> dict[str, Any] | None:
        return next((card for card in self._hand(ctx, seat)
                     if card[ID_KEY] == card_id), None)

    # Card actions.
    def card_action_options(self, ctx: Context,
                            seat: int) -> tuple[ActionOption, ...]:
        options: list[ActionOption] = []
        for card in ctx.private.get(seat, {}).get(HAND_KEY, []):
            for ability in card.get(ACTIONS_KEY) or ():
                handler = self.action_handlers.get(str(ability.get(HANDLER_KEY)))
                params = handler.options(self, ctx, seat, card, ability)
                if params is None:
                    continue
                label = str(ability.get(LABEL_KEY) or ability.get(TEXT_KEY)
                            or card.get(NAME_KEY))
                options.append(ActionOption(
                    id=f'{CARD_ACTION_PREFIX}{card[ID_KEY]}:{ability[ID_KEY]}',
                    label=label, params=params,
                    group=str(card.get(ID_KEY)),
                    group_label=str(card.get(NAME_KEY) or card.get(ID_KEY))))
        return tuple(options)

    def apply_card_action(self, ctx: Context, action: Action) -> Transition:
        _, card_id, ability_id = action.id.split(':', 2)
        card = self._card(ctx, action.actor, card_id)
        if card is None:
            raise IllegalAction('That card is not in your hand.')
        ability = next((item for item in card.get(ACTIONS_KEY) or ()
                        if item[ID_KEY] == ability_id), None)
        if ability is None:
            raise IllegalAction('That card ability is not available.')
        handler = self.action_handlers.get(str(ability.get(HANDLER_KEY)))
        return handler.apply(self, ctx, action, card, ability)