# BoardGameBot Engine Changelog

## 0.2.0

- Grid views now accept polygon cell outlines and edges.
- Hex grids can be rendered from their cell coordinates without supplying points.
- Grid edges carry any number of path owners, not just two.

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
