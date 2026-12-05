# Writing a Game

This guide is for a game package that plugs into BoardGameBot through
`bgb-engine`. The host owns storage, Discord, the web display and undo; your
package owns the rules.

## Package layout

An installable game package needs a normal Python project and one entry point:

```text
my-game/
  pyproject.toml
  my_game/
    __init__.py
    definition.py
  tests/
```

`pyproject.toml`:

```toml
[project]
name = "my-game"
version = "0.1.0"
requires-python = ">=3.14"
dependencies = ["bgb-engine>=0.2,<0.3"]

[project.entry-points."boardgamebot.games"]
my-game = "my_game:MyGame"
```

BoardGameBot discovers the entry point and registers the definition. A plugin
may expose a definition instance, a class with a zero-argument constructor, or
a zero-argument factory. Slugs must be unique. A broken plugin is logged and
skipped without stopping the other games.

Do not import Django, Discord or the host application from `my_game`.

## The contract

Satisfy the `bgb_engine.GameDefinition` protocol. It is a structural protocol:
a plain class with these attributes and methods is enough, and no base class is
required.

```python
from typing import Any

from bgb_engine import (Action, ActionOption, Context, RenderModel, SeatRef,
                        Setup, Transition)


class MyGame:
    slug = 'my-game'
    name = 'My Game'
    version = 1
    min_players = 2
    max_players = 4
    capabilities = frozenset()

    def validate_setup(self, options: dict[str, Any],
                       seats: tuple[SeatRef, ...]) -> None:
        ...

    def setup(self, options: dict[str, Any], seats: tuple[SeatRef, ...],
              seed: int) -> Setup:
        ...

    def initial_phase(self) -> str:
        return 'play'

    def legal_actions(self, ctx: Context,
                      actor: int) -> tuple[ActionOption, ...]:
        ...

    def apply(self, ctx: Context, action: Action) -> Transition:
        ...

    def view(self, ctx: Context, position: int | None) -> RenderModel:
        ...

    def summary(self, ctx: Context,
                position: int | None) -> dict[str, Any]:
        ...

    def is_over(self, ctx: Context) -> bool:
        ...

    def scores(self, ctx: Context) -> list[dict[str, Any]]:
        ...
```

`capabilities` is a set of display capabilities such as `private`, `hands`,
`counters`, `pending`, `grid` or `graph`. It is advisory; the render model is
the source of truth for what a front end shows.

### Lifecycle

1. `validate_setup` checks options and seat counts. Raise `ValueError` for an
   invalid table.
2. `setup` deals the initial state. It must be reproducible from the match
   seed.
3. `legal_actions` returns the actions `actor` may take now. It must not mutate
   `ctx`.
4. `apply` validates one `Action` and returns a `Transition`. Raise
   `IllegalAction` when the action is not legal.
5. `view` returns what one viewer may see. A spectator has `position=None`.
6. `summary` and `scores` produce plain data for a finished match.
7. `is_over` answers whether the match has ended.

The host calls these methods; a definition never reads the database.

Return a transition whose log contains a `LogEntry` with kind `skip` or
`defer` for a prompt dismissal that only closes or defers the choice: the host
applies it and refreshes the board, but records no action row and leaves
`Match.position` unchanged.

## Optional handler registries

A game with many named abilities can keep the dispatch names in its data and
register the matching Python handlers:

```python
from bgb_engine import EventDispatcher, HandlerRegistry

ACTIONS = HandlerRegistry('action')
REACTIONS = HandlerRegistry('reaction')


@ACTIONS.register('build')
class Build:
    def options(self, game, ctx, seat, data):
        ...

    def apply(self, game, ctx, action, data):
        ...


@REACTIONS.register('counter', events=('attack',))
class Counter:
    def handle(self, event, game, *args, **kwargs):
        ...


dispatcher = EventDispatcher(REACTIONS)
dispatcher.dispatch('attack', 'handle', game, context)
```

`HandlerRegistry` rejects duplicate names and raises a clear `KeyError` for an
unknown handler. `EventDispatcher` calls a named method on every handler
registered for an event, in registration order. The game still owns the handler
protocol and all rule-specific behavior.


## State and visibility

A match has three kinds of state:

- `Match.state`: public state, readable by every viewer.
- `Match.hidden_state`: shared secret state, never shown directly to a viewer.
- `Seat.private_state`: one dictionary per seat.

`Setup` and `Transition` use the same split:

```python
from bgb_engine import Setup, Transition

setup = Setup(
    state={'round': 0, 'scores': [0, 0]},
    hidden={'deck': [4, 2, 7]},
    private={0: {'hand': ['a']}, 1: {'hand': ['b']}},
)

transition = Transition(
    state={'round': 1, 'scores': [0, 0]},
    hidden={'deck': [4, 2]},
    private={0: {'hand': ['b']}},
)
```

`Transition.state` replaces the public state. `Transition.hidden` and
`Transition.private` are patches merged into their stored dictionaries.

At a seat's view, include only that seat's private information. At a
spectator's view, include no private information. Do not put hidden cards,
deck order or another seat's hand into public state or a public view.

## Actions and parameters

`ActionOption` describes a legal move:

```python
from bgb_engine import ActionOption, Param

option = ActionOption(
    id='play_card',
    label='Play a card',
    params=(
        Param('card', 'Card', options=('card-1', 'card-2')),
    ),
)
```

The host presents the action and sends back an `Action` whose `params` contain
the stored values. Validate both the action id and every parameter in `apply`:

```python
from bgb_engine import Action, Context, IllegalAction, Transition


def apply(self, ctx: Context, action: Action) -> Transition:
    if action.id != 'play_card':
        raise IllegalAction('That action is not supported.')
    if action.actor != ctx.active:
        raise IllegalAction('It is not your turn.')
    card = action.params.get('card')
    if card not in ctx.private[action.actor].get('hand', []):
        raise IllegalAction('That card is not in your hand.')
    ...
```

Keep action ids stable. The host stores them in the action log and uses them to
render panels and replay the match. Do not use `undo` or `redo`: those are
reserved for the host's history actions.

## Pending choices and out-of-turn actions

A non-active seat may act only while it has an open pending choice. Open a
choice from a transition:

```python
from bgb_engine import PendingSpec, Transition


def apply(self, ctx: Context, action: Action) -> Transition:
    ...
    return Transition(
        state=ctx.state,
        active=action.actor,
        pending=(
            PendingSpec(
                seat=1,
                kind='react',
                label='React to the play',
                options=('accept', 'decline'),
            ),
        ),
    )
```

The pending seat receives the choice through `ctx.pending`. `legal_actions`
must return that seat's available actions:

```python
from bgb_engine import ActionOption, Param
from bgb_engine.primitives.pending import for_seat


def legal_actions(self, ctx: Context,
                  actor: int) -> tuple[ActionOption, ...]:
    choice = for_seat(ctx.pending, actor)
    if choice is not None:
        return (ActionOption(
            id='react',
            label='React',
            params=(Param('answer', 'Answer', options=choice.options),),
        ),)
    if actor != ctx.active:
        return ()
    return self.legal_actions_for_active_seat(ctx, actor)
```

Close the choice in the resolving transition:

```python
from bgb_engine import PendingSpec, Transition

return Transition(
    state=ctx.state,
    active=1,
    pending=(
        PendingSpec(
            seat=1,
            kind='react',
            close=True,
        ),
    ),
)
```

Include the viewer's pending choice in `RenderModel.pending`:

```python
from bgb_engine import PendingView

pending = None
for choice in ctx.pending:
    if choice.seat == position:
        pending = PendingView(
            kind=choice.kind,
            label=choice.label,
            options=choice.options,
        )
        break
```

While a choice is open, the host treats only its seat as needed for board
replacement and pings. Without a pending choice, the active seat is needed.

## Views and boards

`RenderModel` is the single structure the host renders:

```python
from bgb_engine import RenderModel

return RenderModel(
    board=...,
    zones=...,
    seats=...,
    counters=...,
    actions=...,
    pending=pending,
    log=...,
    status='Choose an action.',
)
```

Use `ZoneView` and `CardView` for hands and other card piles. `SeatView` carries
public seat labels, active state and counters. `CounterView` carries a named
counter across seats.

`ViewBuilder.track_view` renders a `Track` (ordered slots with a cursor and wrap
count) as a single-row `GridView`; use it for score tracks, sun paths, age
tracks or rondels.

`SeatView.label` is the seat name both the web page and Discord display. The
game chooses it: a player name, a faction, a team or another convention.

`SeatView.color` is a board-rendering hint for that seat's edges and tokens; it
is not displayed as text. Use a named host colour (`blue`, `beige`, `gold`, `gray`, `green`,
`orange`, `purple`, `red`, `teal`) or a hex colour such as `#7b4bb7`. An empty
or unknown value uses a colour based on the seat position. Custom colours need
no host CSS change.

### Grid boards

Use `GridView`, `CellView` and `GridEdgeView` for square, hex or polygon
boards. Each cell has a column, row, kind, optional label and optional tokens.
`columns` and `rows` are coordinate bounds; only supplied cells are drawn. A
cell label wraps onto a second line when it would cross the cell border.

The host renders a plain square grid as an HTML table. If `hexes=True`, a cell
has `points`, or the grid has edges, it renders an SVG board instead.

`hexes=True` defaults to flat-top hexagons. Set `hex_orientation='pointy'`
for pointy-top, odd-r coordinates. A cell without `points` gets a regular
hexagon in the selected orientation; a cell with `points` uses those layout
points as its polygon outline. Square cells without points also get an outline
when an edge or another cell requires SVG output.

`GridEdgeView` describes a border. `source` and `target` are cell coordinate
pairs, and optional `points` give the border/path polyline. When points are
omitted, the host derives the shared border of two regular square or hex
cells. `owners` is an open tuple; the renderer draws one lane for every owner,
so an edge can carry more than two paths.

```python
from bgb_engine import CellView, GridEdgeView, GridView

board = GridView(
    columns=2, rows=1, hexes=True,
    cells=(
        CellView(0, 0, kind='tree'),
        CellView(1, 0, kind='empty'),
    ),
    edges=(
        GridEdgeView(source=(0, 0), target=(1, 0), kind='path',
                     owners=(0, 1, 2)),
    ),
)
```

For an irregular tile, pass its outline in layout units:

```python
CellView(0, 0, kind='tree', points=((0, 0), (2, 0), (2, 2), (0, 2)))
```

### Graph boards

Use `GraphView`, `GraphNodeView`, `GraphEdgeView` and `TokenView` for a graph:

```python
from bgb_engine import (GraphEdgeView, GraphNodeView, GraphView, TokenView)

board = GraphView(
    nodes=(
        GraphNodeView('start', 'Start', x=0, y=0, kind='start'),
        GraphNodeView('finish', 'Finish', x=10, y=0, kind='finish'),
    ),
    edges=(
        GraphEdgeView('start', 'finish', kind='path', label='Road'),
    ),
    tokens=(TokenView('start', '1', owner=0),),
)
```

Node coordinates are layout units; the web renderer normalizes them. Edges
accept an optional label and owner seats. The engine does not render a graph;
the host decides how the board is displayed. The current web display renders
graph boards, while the Discord board shows status, seats and the action log.

`TokenView` accepts optional `count`, `detail` and `color` fields. `count` is
shown alongside the token when it is greater than one, and `detail` is the
plain text for the token in a readable cell detail. `color` is a board-
rendering hint using the same named host colours as `SeatView.color` or a hex
colour; a token without a colour inherits its owner's colour.

## Determinism

A match is replayable from its seed. Use the engine helpers instead of the
global random module:

```python
from bgb_engine import rng_for, shuffled

rng = rng_for(seed, 'deal')
deck = shuffled(cards, seed=seed, salt='deck')
```

Do not use wall-clock time, network calls, database access or unseeded
randomness in a definition. Keep public state and views JSON serialisable.
Iterate over ordered data where order affects state.

## Rules versions and upgrades

`version` identifies the rules used to create a match. A match refuses actions
under different installed rules.

If a game can migrate an in-progress match, give the same class an `upgrade`
method. `UpgradableRules` is also a structural protocol: the host detects the
method with `isinstance(definition, UpgradableRules)`, so there is no separate
base class to inherit.

```python
from bgb_engine import Setup

class MyGame(AbstractGame):  # or a plain GameDefinition implementation
    ...
    def upgrade(self, from_version, state, hidden, private, seats, options,
                seed) -> Setup | None:
        ...
```

Return a new `Setup` or `None`. A rules upgrade is never undoable. New games
usually do not need in-flight upgrades.

## Testing

Test a definition without the host:

```python
import json
from dataclasses import asdict
from unittest import TestCase

from bgb_engine import Action, Context, SeatRef
from my_game import MyGame


class MyGameTests(TestCase):
    def test_setup_is_reproducible_and_serialisable(self):
        game = MyGame()
        seats = (SeatRef(position=0, name='P1'),
                 SeatRef(position=1, name='P2'))
        first = game.setup({}, seats, seed=7)
        second = game.setup({}, seats, seed=7)
        self.assertEqual(first.state, second.state)
        json.dumps(asdict(first))

    def test_an_action_changes_the_state(self):
        game = MyGame()
        seats = (SeatRef(position=0, name='P1'),
                 SeatRef(position=1, name='P2'))
        setup = game.setup({}, seats, seed=7)
        ctx = Context(
            slug=game.slug, seed=7, options={}, state=setup.state,
            hidden=setup.hidden, private=setup.private, seats=seats,
            phase=game.initial_phase(), active=0)
        option = game.legal_actions(ctx, 0)[0]
        params = {param.key: param.options[0] for param in option.params}
        transition = game.apply(
            ctx, Action(actor=0, id=option.id, params=params))
        self.assertIsNotNone(transition)
```

Also test:

- legal and illegal actions;
- pending choices and out-of-turn actions;
- that another seat's private information never appears in a view;
- deterministic replay;
- a full game reaching `is_over`;
- scores and summary for the final state.

Run the package tests with `python -m unittest` or your configured test runner.

## Abstract base game

Most games repeat the same loops: dealing and drawing cards, rotating seats and
phases, opening pending choices, scanning hands for reactions and assembling the
view. `AbstractGame` owns those loops so a game only supplies data and the
rules that are genuinely its own. It is abstract: `build_setup` is required, and
the other hooks have defaults.

Subclass `AbstractGame`, declare the class attributes (`slug`, `name`,
`version`, `min_players`, `max_players`, `capabilities`, `phases`,
`initial_phase_name`) and override the hooks you need:

| Hook | Replaces |
| --- | --- |
| `build_setup` | `setup` |
| `active_actions` / `apply_active` | the active-seat branch of `legal_actions` / `apply` |
| `card_actions_available` | when hand cards may be played |
| `zones` / `board_view` / `seat_counters` / `status` | `view` |
| `is_over` / `scores` / `summary` | the end and scoring methods |

Register handler functions for card actions, reactions and prompts, then either
pass a `RulesPack` (a `data/` directory with a `rules.json` manifest naming the
card, ability, reaction and board files) or configure the game inline:

```python
from bgb_engine import ActionHandler, AbstractGame, HandlerRegistry

ACTIONS: HandlerRegistry[ActionHandler] = HandlerRegistry('action')
ACTIONS.register('build', BuildHandler())

class MyGame(AbstractGame):
    slug = 'my-game'
    name = 'My Game'
    action_handlers = ACTIONS
    phases = ('play', 'finished')
    initial_phase_name = 'play'

    def build_setup(self, options, seats, seed):
        ...
```

The framework services are `DeckManager`, `FlowController`, `PromptManager`,
`ReactionEngine` and `ViewBuilder`. The card, grid and graph reference games are
the worked examples; a private game can keep its own rules in Python while the
framework owns the plumbing.

### Data packs

`RulesPack` is the default loader. A game puts its static data in a `data/`
directory with a `rules.json` manifest and loads it in `__init__`:

```python
from pathlib import Path
from bgb_engine import AbstractGame, RulesPack

DATA = Path(__file__).with_name('data')

class MyGame(AbstractGame):
    def __init__(self, pack: RulesPack | None = None) -> None:
        super().__init__(pack or RulesPack.load(DATA))
        config = self.require_pack().config
        ...
```

The manifest declares `schema_version`, `players`, `phases`, `initial_phase`,
`decks` (file/key/private/limit), `abilities` (action/reaction files), `board`
(file pattern), `scoring` and a free-form `config`. `RulesPack` exposes
`cards(deck, convert=...)`, `ability_defs(kind)`, `board_file(players)`, `read`
and `config`.

Declare functional strings as constants (`_KEY` for keys, `_ID` for action ids,
`_KIND` for phases/zones/effects, `_LABEL` for display labels); values live only
in JSON.

A game that needs its own loaders can ignore the pack and read files directly;
`build_setup` is always yours to override.

## Reference games

The repository includes three original reference games:

- [Card Sample Game](sample-games.md#card-sample-game): hands, a hidden deck,
  counters and a pending choice.
- [Grid Sample Game](sample-games.md#grid-sample-game): a grid board with
  hidden cells and scoring.
- [Graph Sample Game](sample-games.md#graph-sample-game): a graph board with
  paths, tokens and a finish condition.

Read their definitions in `bgb_engine.examples` for working implementations.

## Release checklist

- The package depends on `bgb-engine` and has no host imports.
- The entry point declares one unique slug.
- Setup is deterministic and JSON serialisable.
- Every legal action is validated again in `apply`.
- Private and hidden information is never leaked to public views.
- Pending seats expose their actions and close their choices.
- A full game reaches an end state and produces scores.
- The package tests pass against the installed engine version.
