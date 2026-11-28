"""An exploration game on a 7x7 grid, built on the data-driven framework."""

import copy
from pathlib import Path
from typing import Any

from ... import (Action, ActionOption, CellView, Context, GridView,
                 IllegalAction, LogEntry, Param, SeatRef, Setup, TokenView,
                 Transition)
from ...framework import AbstractGame, RulesPack
from ...primitives.grid import BoardGrid
from ...primitives.rng import rng_for

PHASE = 'move'
FINISHED = 'finished'
EXPLORED = 'explored'
SUPPLY = 'supply'
COLUMNS_KEY = 'columns'
ROWS_KEY = 'rows'
CACHES_KEY = 'caches'
MIN_CACHES_KEY = 'min_caches'
ROUND_LIMIT_KEY = 'round_limit'
CACHE_SUPPLY_KEY = 'cache_supply'
OBJECTIVE_BONUS_KEY = 'objective_bonus'
MIN_ROUNDS_KEY = 'min_rounds'
MAX_ROUNDS_KEY = 'max_rounds'
VERSION = 1
DATA = Path(__file__).with_name('data')


class GridSampleGame(AbstractGame):
    """Explore a grid, reveal objectives and collect secret caches."""

    slug = 'grid-sample-game'
    name = 'Grid Sample Game'
    version = VERSION
    capabilities = frozenset({'grid'})

    def __init__(self, pack: RulesPack | None = None) -> None:
        super().__init__(pack or RulesPack.load(DATA))
        config = self.require_pack().config
        self.columns = int(config[COLUMNS_KEY])
        self.rows = int(config[ROWS_KEY])
        self.caches = int(config[CACHES_KEY])
        self.min_caches = int(config[MIN_CACHES_KEY])
        self.round_limit = int(config[ROUND_LIMIT_KEY])
        self.cache_supply = int(config[CACHE_SUPPLY_KEY])
        self.objective_bonus = int(config[OBJECTIVE_BONUS_KEY])
        self.min_rounds = int(config[MIN_ROUNDS_KEY])
        self.max_rounds = int(config[MAX_ROUNDS_KEY])

    def build_setup(self, options: dict[str, Any],
                    seats: tuple[SeatRef, ...], seed: int) -> Setup:
        cells = [self._key(column, row)
                 for row in range(self.rows) for column in range(self.columns)]
        rng = rng_for(seed, 'grid-sample')
        starts = rng.sample(cells, len(seats))
        remaining = [cell for cell in cells if cell not in starts]
        caches = rng.sample(remaining, int(options.get('caches', self.caches)))
        state: dict[str, Any] = {
            'meeples': {str(seat.position): start
                        for seat, start in zip(seats, starts)},
            'contents': {},
            'counters': {EXPLORED: [0] * len(seats),
                         SUPPLY: [0] * len(seats)},
            'rounds': 0,
            'over': False,
        }
        hidden = {
            'caches': caches,
            'objectives': {str(seat.position): start
                           for seat, start in zip(seats, starts)},
        }
        private: dict[int, dict[str, Any]] = {seat.position: {}
                                              for seat in seats}
        return Setup(state=state, hidden=hidden, private=private)

    def validate_setup(self, options: dict[str, Any],
                       seats: tuple[SeatRef, ...]) -> None:
        super().validate_setup(options, seats)
        caches = options.get('caches', self.caches)
        remaining = self.columns * self.rows - len(seats)
        if not isinstance(caches, int) or not (self.min_caches <= caches <= remaining):
            raise ValueError(
                f'caches must be an integer from {self.min_caches} to {remaining}.')
        rounds = options.get('rounds', self.round_limit)
        if not isinstance(rounds, int) or not (self.min_rounds <= rounds <= self.max_rounds):
            raise ValueError(
                f'rounds must be an integer from {self.min_rounds} to {self.max_rounds}.')

    def active_actions(self, ctx: Context,
                       actor: int) -> tuple[ActionOption, ...]:
        actions: list[ActionOption] = []
        moves = self._move_targets(ctx.state, actor)
        if moves:
            actions.append(ActionOption(
                id='move', label='Move',
                params=(Param('cell', 'Cell', options=moves,
                              labels=tuple(self._cell_label(cell)
                                           for cell in moves)),)))
        scouts = self._scout_targets(ctx.state, actor)
        if scouts:
            actions.append(ActionOption(
                id='scout', label='Scout',
                params=(Param('cell', 'Cell', options=scouts,
                              labels=tuple(self._cell_label(cell)
                                           for cell in scouts)),)))
        actions.append(ActionOption(id='pass', label='Pass'))
        return tuple(actions)

    def apply_active(self, ctx: Context, action: Action) -> Transition:
        legal = {option.id for option in self.active_actions(ctx, action.actor)}
        if action.id not in legal:
            raise IllegalAction(f'{action.id!r} is not legal here.')
        state = copy.deepcopy(ctx.state)
        hidden = copy.deepcopy(ctx.hidden)
        if action.id == 'move':
            return self._move(ctx, action, state, hidden)
        if action.id == 'scout':
            return self._scout(ctx, action, state, hidden)
        return self._pass(ctx, action, state, hidden)

    def board_view(self, ctx: Context,
                   position: int | None) -> GridView:
        grid = BoardGrid(self.columns, self.rows)
        contents = ctx.state['contents']
        meeples = {cell: int(seat) for seat, cell
                   in ctx.state['meeples'].items()}
        cells = []
        for row in range(self.rows):
            for column in range(self.columns):
                cell = grid.key(column, row)
                content = contents.get(cell)
                owner = meeples.get(cell)
                tokens: tuple[TokenView, ...] = ()
                if owner is not None:
                    tokens = (TokenView(node=cell, label=str(owner + 1),
                                        owner=owner),)
                kind = content['kind'] if content else 'hidden'
                label = ''
                if content and content['kind'] == 'objective':
                    label = self._name(ctx, int(content['seat']))
                cells.append(CellView(column=column, row=row, label=label,
                                      kind=kind, tokens=tokens))
        return GridView(columns=self.columns, rows=self.rows, cells=tuple(cells))

    def seat_counters(self, ctx: Context, position: int) -> dict[str, int]:
        return {EXPLORED: ctx.state['counters'][EXPLORED][position],
                SUPPLY: ctx.state['counters'][SUPPLY][position]}

    def summary(self, ctx: Context,
                position: int | None) -> dict[str, Any]:
        return {'phase': ctx.phase, 'rounds': ctx.state.get('rounds', 0),
                'active': ctx.active, 'scores': self.scores(ctx)}

    def is_over(self, ctx: Context) -> bool:
        return (bool(ctx.state.get('over'))
                or len(ctx.state.get('contents', {})) >= self.columns * self.rows)

    def scores(self, ctx: Context) -> list[dict[str, Any]]:
        return self._scores_from_state(ctx, ctx.state)

    def status(self, ctx: Context) -> str:
        if self.is_over(ctx):
            return f'{self.name} finished.'
        if ctx.active is None:
            return 'No active seat.'
        return (f'Round {int(ctx.state.get("rounds", 0)) + 1}: '
                f'{self._name(ctx, ctx.active)} to move.')

    def _key(self, column: int, row: int) -> str:
        return f'{column},{row}'

    def _cell_label(self, cell: str) -> str:
        column, row = (int(part) for part in cell.split(','))
        return f'Column: {column + 1}, Row: {row + 1}'

    def _name(self, ctx: Context, position: int | None) -> str:
        if position is None:
            return 'Spectator'
        seat = ctx.seat(position)
        return seat.name or f'Seat {position + 1}'

    def _adjacent(self, cell: str) -> tuple[str, ...]:
        column, row = (int(part) for part in cell.split(','))
        return tuple(self._key(column, row)
                     for column, row in BoardGrid(self.columns, self.rows).neighbours(
                         column, row))

    def _ordered(self, cells: list[str]) -> tuple[str, ...]:
        return tuple(sorted(cells,
                            key=lambda cell: (int(cell.split(',')[1]),
                                              int(cell.split(',')[0]))))

    def _occupied(self, state: dict[str, Any]) -> set[str]:
        return set(state['meeples'].values())

    def _meeple(self, state: dict[str, Any], position: int) -> str:
        return str(state['meeples'][str(position)])

    def _move_targets(self, state: dict[str, Any],
                      position: int) -> tuple[str, ...]:
        occupied = self._occupied(state)
        return self._ordered([cell for cell in
                              self._adjacent(self._meeple(state, position))
                              if cell not in occupied])

    def _scout_targets(self, state: dict[str, Any],
                       position: int) -> tuple[str, ...]:
        occupied = self._occupied(state)
        return self._ordered([cell for cell in
                              self._adjacent(self._meeple(state, position))
                              if cell not in occupied
                              and cell not in state['contents']])

    def _reveal(self, state: dict[str, Any], hidden: dict[str, Any],
                cell: str) -> dict[str, Any]:
        content: dict[str, Any]
        if cell in hidden['caches']:
            hidden['caches'] = [key for key in hidden['caches']
                                if key != cell]
            content = {'kind': 'cache', 'seat': None}
        elif cell in hidden['objectives'].values():
            owner = next(int(seat) for seat, start
                         in hidden['objectives'].items() if start == cell)
            content = {'kind': 'objective', 'seat': owner}
        else:
            content = {'kind': 'empty', 'seat': None}
        state['contents'][cell] = content
        return content

    def _move(self, ctx: Context, action: Action, state: dict[str, Any],
              hidden: dict[str, Any]) -> Transition:
        cell = str(action.params.get('cell'))
        if cell not in self._move_targets(state, action.actor):
            raise IllegalAction('Move to one of the adjacent free cells.')
        state['meeples'][str(action.actor)] = cell
        log = [LogEntry(f'{self._name(ctx, action.actor)} moved to {cell}.')]
        revealed = cell not in state['contents']
        if revealed:
            content = self._reveal(state, hidden, cell)
            state['counters'][EXPLORED][action.actor] += 1
            if content['kind'] == 'cache':
                state['counters'][SUPPLY][action.actor] += self.cache_supply
                log.append(LogEntry(f'{self._name(ctx, action.actor)} found '
                                    f'a cache.'))
            elif content['kind'] == 'objective':
                log.append(LogEntry(
                    f"{self._name(ctx, int(content['seat']))}'s objective "
                    f'was revealed.'))
        return self._advance(ctx, action.actor, state, hidden, log, revealed)

    def _scout(self, ctx: Context, action: Action, state: dict[str, Any],
               hidden: dict[str, Any]) -> Transition:
        cell = str(action.params.get('cell'))
        if cell not in self._scout_targets(state, action.actor):
            raise IllegalAction('Scout one of the adjacent hidden free cells.')
        if cell not in hidden['caches']:
            hidden['caches'] = [*hidden['caches'], cell]
        log = [LogEntry(f'{self._name(ctx, action.actor)} scouted {cell}.')]
        return self._advance(ctx, action.actor, state, hidden, log, False)

    def _pass(self, ctx: Context, action: Action, state: dict[str, Any],
              hidden: dict[str, Any]) -> Transition:
        log = [LogEntry(f'{self._name(ctx, action.actor)} passed.')]
        return self._advance(ctx, action.actor, state, hidden, log, False)

    def _advance(self, ctx: Context, actor: int, state: dict[str, Any],
                 hidden: dict[str, Any], log: list[LogEntry],
                 reveals: bool) -> Transition:
        following = self.flow.next_seat(ctx.seats, actor)
        if following == ctx.seats[0].position:
            state['rounds'] = int(state['rounds']) + 1
        over = (state['rounds'] >= int(ctx.options.get('rounds', self.round_limit))
                or len(state['contents']) >= self.columns * self.rows)
        log_entries = tuple(log)
        if over:
            return self.flow.finish(state, self._scores_from_state(ctx, state),
                                    log_entries, hidden=hidden,
                                    reveals=reveals)
        return self.flow.transition(state, phase=PHASE, active=following,
                                    log=log_entries, hidden=hidden,
                                    reveals=reveals)

    def _scores_from_state(self, ctx: Context,
                           state: dict[str, Any]) -> list[dict[str, Any]]:
        rows = []
        for seat in ctx.seats:
            explored = state['counters'][EXPLORED][seat.position]
            supply = state['counters'][SUPPLY][seat.position]
            objective = self.objective_bonus * sum(
                1 for content in state['contents'].values()
                if content['kind'] == 'objective'
                and content['seat'] == seat.position)
            rows.append({'position': seat.position,
                         'name': self._name(ctx, seat.position),
                         'explored': explored, 'supply': supply,
                         'objective': objective,
                         'total': explored + supply + objective})
        return sorted(rows, key=lambda row: row['total'], reverse=True)