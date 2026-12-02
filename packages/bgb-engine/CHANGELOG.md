# BoardGameBot Engine Changelog

## 0.2.1

- `Track` primitive: ordered slots with a cursor, wrap count, `advance`/`flip`/`place`/`at`/`clear` and JSON round-trip.
- `ranked`, `leaders` and `is_strict_leader` majority helpers.
- `ViewBuilder.track_view` renders a track as a single-row `GridView`.
- `ActionOption.group` and `ActionOption.group_label` are populated so hosts can group moves by source.

## 0.2.0

- Abstract base game: `AbstractGame`, the `RulesPack` manifest loader, `DeckManager`, `FlowController`, `PromptManager`, `ReactionEngine`, `ViewBuilder` and the handler protocols.
- `RulesPack` manifests carry a free-form `config` block and can convert cards on load; the reference games load their data through a manifest.
- Card, Grid and Graph reference games now build on the framework.
- Polygon grid rendering, including arbitrary cell and edge points, explicit sides, labels and kinds.
- Hex-grid rendering from cell coordinates without explicit edge points.
- Grid edges with any number of path owners.
- `GridView`-owned edges and configurable hex orientation.
- `SeatView` display colours and `TokenView` counts, details and display colours.
- Named, event-aware `HandlerRegistry` and `EventDispatcher` primitives.

## 0.1.0

- Pure-Python engine with no host-framework dependency.
- Game contract for setup, actions, transitions, rendering, scoring and rules upgrades.
- Turn-based play with pending choices and out-of-turn reactions.
- Public, hidden and per-seat private state.
- Deterministic seeded replay.
- Cards, zones, counters and turn order.
- Grid boards.
- Graph boards.
- Installable game plugins.
- Card, Grid and Graph reference games.
