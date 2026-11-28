"""A small graph game that exercises the graph view and web renderer."""

import copy
import math
from pathlib import Path
from typing import Any

from ... import (Action, ActionOption, Context, GraphEdgeView, GraphNodeView,
                 GraphView, IllegalAction, LogEntry, Param, SeatRef, Setup,
                 TokenView, Transition)
from ...framework import AbstractGame, RulesPack

PLAY_PHASE = 'play'
FINISHED_PHASE = 'finished'
POSITIONS_KEY = 'positions'
TURNS_KEY = 'turns'
WINNER_KEY = 'winner'
OVER_KEY = 'over'
ADVANCE_ACTION = 'advance'
NODE_PARAM = 'node'
FINISH_KEY = 'finish'
START_KEY = 'start'
MID_KEY = 'mid'
OUTER_RADIUS_KEY = 'outer_radius'
MID_RADIUS_KEY = 'mid_radius'
VERSION = 1
DATA = Path(__file__).with_name('data')


class GraphSampleGame(AbstractGame):
    """Advance a token along a path to the shared finish."""

    slug = 'graph-sample-game'
    name = 'Graph Sample Game'
    version = VERSION
    capabilities = frozenset({'graph'})

    def __init__(self, pack: RulesPack | None = None) -> None:
        super().__init__(pack or RulesPack.load(DATA))
        config = self.require_pack().config
        self.finish = str(config[FINISH_KEY])
        self.start = str(config[START_KEY])
        self.mid = str(config[MID_KEY])
        self.outer_radius = float(config[OUTER_RADIUS_KEY])
        self.mid_radius = float(config[MID_RADIUS_KEY])

    def build_setup(self, options: dict[str, Any],
                    seats: tuple[SeatRef, ...], seed: int) -> Setup:
        positions = {str(seat.position): f'{self.start}-{seat.position}'
                     for seat in seats}
        return Setup(
            state={POSITIONS_KEY: positions, TURNS_KEY: 0,
                   WINNER_KEY: None, OVER_KEY: False},
            private={seat.position: {} for seat in seats})

    def active_actions(self, ctx: Context,
                       actor: int) -> tuple[ActionOption, ...]:
        next_node = self._next_node(ctx, actor)
        if next_node is None:
            return ()
        label = self._node_label(next_node)
        return (ActionOption(
            id=ADVANCE_ACTION, label=f'Advance to {label}',
            params=(Param(NODE_PARAM, 'Destination', options=(next_node,),
                          labels=(label,)),)),)

    def apply_active(self, ctx: Context, action: Action) -> Transition:
        if action.id != ADVANCE_ACTION:
            raise IllegalAction(f'Unknown action {action.id!r}.')
        next_node = self._next_node(ctx, action.actor)
        if next_node is None or action.params.get(NODE_PARAM) != next_node:
            raise IllegalAction('That move is not available.')
        state = copy.deepcopy(ctx.state)
        state[POSITIONS_KEY][str(action.actor)] = next_node
        state[TURNS_KEY] = int(state.get(TURNS_KEY, 0)) + 1
        log = (LogEntry(f'{self._name(ctx, action.actor)} advanced to '
                        f'{self._node_label(next_node)}.'),)
        if next_node == self.finish:
            state[WINNER_KEY] = action.actor
            return self.flow.finish(state, self._scores_from_state(ctx, state),
                                    log)
        following = self.flow.next_seat(ctx.seats, action.actor)
        return self.flow.transition(state, phase=PLAY_PHASE, active=following,
                                    log=log)

    def board_view(self, ctx: Context, position: int | None) -> GraphView:
        nodes = [GraphNodeView(id=self.finish, label='Finish', x=0.0, y=0.0,
                               kind=self.finish)]
        edges: list[GraphEdgeView] = []
        tokens: list[TokenView] = []
        count = max(len(ctx.seats), 1)
        for index, seat in enumerate(ctx.seats):
            angle = 2 * math.pi * index / count
            start = f'{self.start}-{seat.position}'
            mid = f'{self.mid}-{seat.position}'
            nodes.extend((
                GraphNodeView(start, f'Start {seat.position + 1}',
                              math.cos(angle) * self.outer_radius,
                              math.sin(angle) * self.outer_radius, self.start),
                GraphNodeView(mid, f'Middle {seat.position + 1}',
                              math.cos(angle) * self.mid_radius,
                              math.sin(angle) * self.mid_radius, self.mid),
            ))
            edges.extend((
                GraphEdgeView(start, mid, kind='path'),
                GraphEdgeView(mid, self.finish, kind='path'),
            ))
            tokens.append(TokenView(
                node=ctx.state[POSITIONS_KEY][str(seat.position)],
                label=str(seat.position + 1), owner=seat.position))
        return GraphView(nodes=tuple(nodes), edges=tuple(edges),
                         tokens=tuple(tokens))

    def summary(self, ctx: Context,
                position: int | None) -> dict[str, Any]:
        return {'scores': self.scores(ctx),
                'winner': ctx.state.get(WINNER_KEY)}

    def is_over(self, ctx: Context) -> bool:
        return bool(ctx.state.get(OVER_KEY))

    def scores(self, ctx: Context) -> list[dict[str, Any]]:
        return self._scores_from_state(ctx, ctx.state)

    def status(self, ctx: Context) -> str:
        if self.is_over(ctx):
            winner = ctx.state.get(WINNER_KEY)
            if winner is not None:
                return f'{self._name(ctx, int(winner))} wins.'
            return 'Game over.'
        if ctx.active is None:
            return 'No active seat.'
        return f'{self._name(ctx, ctx.active)} to advance.'

    def _scores_from_state(self, ctx: Context,
                           state: dict[str, Any]) -> list[dict[str, Any]]:
        rows = []
        for seat in ctx.seats:
            node = state[POSITIONS_KEY].get(str(seat.position), self.finish)
            distance = self._distance(node)
            rows.append({'position': seat.position,
                         'name': self._name(ctx, seat.position),
                         'distance': distance,
                         'total': 3 - distance})
        return sorted(rows, key=lambda row: (-row['total'], row['position']))

    def _next_node(self, ctx: Context, position: int) -> str | None:
        node = ctx.state[POSITIONS_KEY].get(str(position))
        if node == f'{self.start}-{position}':
            return f'{self.mid}-{position}'
        if node == f'{self.mid}-{position}':
            return self.finish
        return None

    def _distance(self, node: str) -> int:
        if node == self.finish:
            return 0
        return 1 if node.startswith(f'{self.mid}-') else 2

    def _node_label(self, node: str) -> str:
        if node == self.finish:
            return 'Finish'
        return node.replace('-', ' ').title()