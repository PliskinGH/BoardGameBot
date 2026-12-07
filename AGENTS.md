# BoardGameBot: developer guide

BoardGameBot runs asynchronous, turn-based board games in a Discord channel and shows each table on a Django web page. The README covers playing and hosting; this guide covers the code.

## Documentation and content rules

- The README is for users and hosts. Developer-only material belongs in this guide or a future `CONTRIBUTING.md`.
- Only the sample games may be named in this repository. The host and engine stay agnostic of games and IP: do not add rulebooks, copied card text, card art, board art, scans or official branding from another game, and a private plugin's name, rules or branding must not appear here.

## What exists

- A generic game engine with a contract every registered game satisfies: setup, legal actions, transitions, rendering, scoring and upgrades, plus an opt-in data-driven base that owns the generic loops.
- Match persistence: seats, an append-only action log, per-action snapshots, pending choices, undo/redo and position history, and per-seat private state.
- Discord commands for opening, seating, starting and playing a match; persistent board buttons for join, leave, start, close, turns, undo, redo and private information; a live board message edited in place and replaced when a new player needs to act; a recap at the end; a transactional outbox with retries.
- A web display with Discord login: a paginated server home page, a separate paginated match list, a server settings page for available games, the default channel, ping role, thread toggle and public display; a per-game settings page overriding those defaults; a live match page with match names, final standings, optional web play and a host/manager turn-ping toggle; and a public display mode for servers that opt in.
- Read-only match replay on the web from the retained snapshot chain, with a superuser-only full-history debug page; a superuser can fork a position into a local writable sandbox. Imported replay rows are read-only and never posted.
- Admin-only full match bundle export and import for debugging or moving a match to another host.
- Installable web app icons and manifest under `static/img`, linked from `base.html`, with the 512 icon used for social previews.
- Per-match hosts (the player who opens a table) and per-server managers (guardian object permissions), including force-undo audit and manager grants.
- Snapshot retention (`prune_snapshots`) and Django admin pages for servers, players, matches, actions and queued posts. Pruning leaves active matches untouched by default, and expiry only touches finished matches older than seven days; `--keep` defaults to 0, so their snapshots are all deleted.
- `CardSampleGame`, the original numbered-card sample, provided by the `card-sample` plugin entry point.
- `GridSampleGame`, the 7×7 exploration sample with a web-only board, provided by the `grid-sample` plugin entry point.
- `GraphSampleGame`, the graph-board sample with a web-only board, provided by the `graph-sample` plugin entry point.
- A publishable `bgb-engine` workspace package with the game contract, primitives, the data-driven framework and reference plugins.
- Data-driven games: `AbstractGame` owns the generic loops (deck/hand, hand limits, turn/phase flow, prompts, reactions, view assembly); a `RulesPack` manifest (`data/rules.json`) supplies phases, decks, abilities, board and config. A game may override any hook or load its data itself.
- **Real-time push** over Channels is implemented; polling remains the fallback for disconnected browsers and Redis failures.
- **Optional web play**: a logged-in seat may act, undo, redo and move through the position history from the match page through CSRF-protected POST endpoints (`board:match_act`, `board:match_undo`, `board:match_redo`, `board:match_rewind`) that call the same services as Discord, share the `games.services.messages.refusal_text` error mapping, and keep the public display view-only.

## Stack

- Python 3.14, Django 6.1, PostgreSQL, uvicorn (ASGI, `--lifespan off`), Channels, Redis, discord.py, django-guardian, WhiteNoise.
- Dependencies and the virtual environment are managed with [uv](https://docs.astral.sh/uv/); `pyproject.toml` and `uv.lock` are the source of truth. The dev group contains mypy, django-stubs and debugpy.
- The engine is the `bgb-engine` workspace member under `packages/bgb-engine`; its reference games are installed as `boardgamebot.games` entry points.

## Local setup

```sh
uv sync --locked
cp .env.example .env
# Create the PostgreSQL database named in DATABASE_URL.
uv run --no-sync python manage.py migrate
uv run --no-sync python manage.py createsuperuser
```

Run the web process and the bot:

```sh
uv run --no-sync python -m uvicorn config.asgi:application --reload --lifespan off
uv run --no-sync python manage.py runbot
```

## Gates

```sh
uv run --no-sync mypy
uv run --no-sync python manage.py check
uv run --no-sync python manage.py makemigrations --check --dry-run
uv run --no-sync python -m unittest discover -s packages/bgb-engine/tests
uv run --no-sync python manage.py test --noinput
uv build --package bgb-engine -o dist/bgb-engine
```

The test runner builds and drops a test database from the migration files. `tests.support.NoNetworkMixin` blocks HTTP and `NoDiscordMixin` blocks Discord; the latter also closes the ORM thread connection at teardown.

## Layout

| app | contents |
| --- | --- |
| `config` | settings, URLs, ASGI application |
| `core` | `Player`, `Guild`, Discord OAuth, services (permissions, guild defaults), the server home and match list, settings views/forms, admin, templates |
| `games` | models, services (including replay, bundles and forks), registry, plugin discovery, `prune_snapshots`, export/import/fork commands |
| `board` | live match display and read-only replay: queries, renderers, views, templates, WebSocket consumer |
| `discordbot` | bot, cogs, panels/views, embeds, outbox worker, `runbot` |
| `packages/bgb-engine` | publishable `bgb_engine` contract, primitives, data-driven framework and reference plugins |
| `tests` | host integration, services, board, core, discordbot, factories, support |

## Architecture

- Services own writes: views and the bot call `games.services.*`; engine transitions are never applied outside the service.
- `Match.state` is public, `Match.hidden_state` is shared hidden data, and `Seat.private_state` is per seat. A render model receives public state and only the viewer's own private state.
- `Match.version` counts every committed write, including skips and deferrals that append no action row, and only grows; `Match.position` is the live game-action sequence, with `0` for setup. Seating does not bump the version, so SETUP polls render fully.
- Undo is snapshot-based. It targets the live action at `position`; a latest undo row is skipped so repeated Undo steps back, while a latest redo row is undone directly. Redo reverses the newest applied undo and appends a distinct `redo` row with its own snapshot, so it can itself be undone. `SAFE` blocks undoing a reveal or a random action; the host or a server manager may force it, with a reason stored in `Action.result`. A rules upgrade is never undoable.
- The web history picker lists every live position, including undone future positions, from the `data__position` snapshot chain; selecting a past position rewinds and a future one redoes. `MAX_REWIND` (100) bounds both the list and a single jump. `undo` and `redo` are reserved action ids.
- Replay is read-only and snapshot-based: `games.services.replay` walks the current chain with `ActionSnapshot.data__position`, rebuilds a `Context` from the retained state, and renders it for a spectator or one seat. Spectator replay hides undone branches; the superuser debug page shows the full action log, raw state, hidden state and every seat's private state, with exception details only when `DEBUG` is on. New snapshots record `rules_version` and seat metadata; old snapshots fall back to current rows.
- `Match.is_replay` marks an imported archive; it is never played or posted. `Match.is_sandbox` marks a local fork of a replay position; it is playable only by a superuser, never enters the outbox, and links every seat to that superuser so the existing play/undo/redo/rewind controls work. `forked_from`/`forked_position` record its source. Both flags are excluded from `Match.at_channel`, the match list and the WebSocket; replay rows raise `ReplayReadOnly` and sandbox rows refuse lifecycle/ping/thread writes while allowing moves, undo, redo and rewind.
- Full match bundles include private and hidden state and are therefore restricted to `is_admin` (guild manager or superuser) on the web; imported replay rows require superuser. `games.services.bundle_io` writes ZIP (`match.json`), gzip or plain JSON containers and detects them by magic on read; `export_match` writes a bundle, `import_match` creates a read-only replay row, and `fork_match` creates a sandbox. The superuser-only web import page accepts the same containers, targets an existing guild or the local `discord_id=0` Replays guild, and caps compressed uploads at 128 MiB. The superuser-only Replays page lists imported rows with Open and Debug links. Management commands are operator-only.
- Every normal write queues a `board_update` outbox row; sandbox writes skip the outbox and only notify the web socket. `claim_batch` uses skip-locked rows and backoff; the worker compares the needed seats with `Match.last_needed_seats`, edits in place when no player is newly needed, and replaces the board and pings the new players otherwise. `Match.turn_pings` gates only the turn mentions: with it off, a new needed seat still replaces the board and updates `last_needed_seats`. A live match that starts in a thread still sends one start mention of every seated player so Discord adds them to the thread. It reposts a deleted board and marks terminal failures after five attempts. The first board post is the channel join post and carries the match's one-time creation ping role.
- A game render exception is caught at the web state boundary and shown as a public internal-error alert, with the exception text added when `DEBUG` is on; the state fragment keeps its version so polling does not retry. The outbox worker posts a standalone error message tracked by `Match.error_message_id`, edits that post for later failures, and clears the id after a successful render without deleting the old post.
- `Match.message_id` is the channel join post. When `Guild.thread_enabled` is true, the worker creates a public thread under that message and stores `Match.thread_id`; the thread is not used while the match is in `SETUP`. Starting posts the interactive board in the thread and queues a `MATCH_STARTED` row that only removes the channel join post's controls. The channel post remains as the public, non-interactive board for the rest of the match, refreshed after every board update and showing the recap once finished. The worker checks the thread still exists before posting, unarchives it when necessary, and falls back to the parent with `thread_missing=True` while retaining `thread_id`. `/match new` never adopts an existing thread and refuses to run inside one.
- `games.services.notifier.game_changed` runs on commit and pushes match versions through the Channels Redis layer. `MatchConsumer` refreshes its group membership every 30 seconds; if Redis is unreachable it closes the socket so the browser falls back to polling. It refuses replay rows and only admits sandbox rows to a superuser.
- Discord custom ids are length-proof: board `match:<pk>:act|private|join|leave|start|close|undo|redo`; panels `match:<pk>:<12-hex token>:do:<i>|pick:<i>:<j>|form:<i>`. Panel tokens fingerprint `(version, seat, action/param shape and labels)`; clicks re-render and stale panels are refused; select values are indices. Panels are `LayoutView` messages with text labels above selects; modals use `Label` components for multi-parameter actions. A panel action posts its confirmation and log publicly, clears the old controls, then sends a fresh ephemeral panel and a private-change embed when private data changed.
- Discord slash commands call `interaction.response.defer(ephemeral=True)` before any DB or Discord API work; `replies.reply` then answers through the followup. Autocomplete callbacks cannot defer and must answer immediately.
- `Match.host` is the creator. Guild managers are guardian `core.manage_matches` object permissions on `Guild`; `get_objects_for_user` lists managed servers for the home page. Superusers are implicit managers. The core home page and match list each paginate 20 rows.
- `core.services` holds core service code, including `permissions.py` and `guilds.py`; `games.services.guild_games` holds `GuildGame` overrides and the effective `GameSettings`. The server settings page covers available games, channel, opening ping role, threads and public display; a per-game page overrides channel, ping, threads or public display and can reset to the server defaults. The same defaults are in `ManagerCog`: `/manager channel|ping|thread|public` accept an optional `game`, and `/manager games` lists, enables, disables or resets installs. The web process reads channel and role choices with the bot token over HTTP because it has no bot client; it also caches the bot's guild ids to decide whether the home page offers an invite.
- Discord option resolution accepts either the stored value or the autocomplete label: `choices.resolve_game` is server-scoped for `/match new`, `resolve_registered_game` serves manager commands, and `resolve_match` accepts a pk, label, name or slug.
- `Match.name` is chosen by the host at creation; `Seat.display_name` stores the server display name and falls back to `Player.display_name`. `Match.last_needed_seats` drives board replacement and player pings. `Guild.default_channel_id` and `default_ping_role_id` are snapshotted into a new match unless the command overrides them; `Match.ping_role_id` is used only on the first board post. `Guild.thread_enabled` decides whether the worker creates a thread, and `Match.thread_id` records whether one exists.
- Games advertise `private` and mark their private `ZoneView`s; `board/queries` renders final standings from `summary` on a finished match. `Param.labels` supplies display labels while stored values stay unchanged.
- `Match.host`, `Seat.player` and `Action.actor` are `SET_NULL`; deleting a player keeps the seat and the log.
- A player normally holds one seat; `/match fill` lets a server manager or Django superuser take every free seat for solo testing. Actions and views resolve that player's pending seat, then active seat, then first owned seat.
- Localization: `gettext_lazy as _` in Python and `{% translate %}`/`{% blocktranslate %}` in templates. Engine content and service error messages stay English.
- Web styles are split by purpose under `static/css`: `theme.css` (palette tokens), `site.css` (global shell), `match.css` (match sections), `board-grid.css` and `board-graph.css`. `base.html` loads the first two; `match.html` loads the board styles through `{% block media_css %}` and scripts through `{% block media_js %}`. Seat colours resolve in `board/renderers/colors.py` to CSS variables or validated hex values and reach templates as `--lane-color`, `--edge-color` and `--token-color`; CSS does not hold a colour-name palette.
- `static/js/board-grid.js` adds the SVG board zoom controls, browser page-zoom compensation and the selected-cell detail; it keeps that state across realtime/polling fragment refreshes and the `match:updated` event. `static/js/board-realtime.js` owns the WebSocket with a 3-second polling fallback. `static/js/board-replay.js` owns replay play/pause, step links and fragment replacement; it also dispatches `match:updated` so the layout and grid scripts reinitialize. `static/js/board-layout.js` moves `[data-block]` controls between `[data-side-column]` and `[data-flow-column]` based on the board height, and re-runs on `match:updated` and resize.
- Site icons and installability live under `static/img` (`favicon.ico`, `favicon-96x96.png`, `apple-touch-icon.png`, `site.webmanifest`, the 192/512 manifest icons); `base.html` links them and `meta.html` uses the 512 icon for social previews.

## Database and migrations

- Project migrations are `core/0001_initial.py` through `core/0002_guild_thread_enabled.py` and `games/0001_initial.py` through `games/0008_match_replay_and_sandbox.py`; guardian ships its own package migrations. There are no data migrations.
- The test runner applies the migration files to a fresh test database, which is how migration changes are exercised.
- Model changes are captured with `makemigrations`; migrations to a shared database are applied by its operator.

## Games and engine

- A game satisfies the `bgb_engine.base.GameDefinition` protocol and returns a `Transition` from `apply`. Most games subclass `bgb_engine.framework.AbstractGame`, which implements the contract and owns the generic loops; a game supplies a `RulesPack` (or inline config) and overrides hooks such as `build_setup`, `active_actions`, `apply_active`, `board_view`, `is_over` and `scores` (`build_setup` is abstract; the other hooks have defaults). Primitives live in `bgb_engine.primitives`: phases, zones and cards, graph, grid, counters, tracks, majority ranking, turn order, pending lookups, seeded randomness and projection.
- `tests/games/test_contract.py` runs every registered game through setup reproducibility, JSON shapes, legal actions, visibility and deterministic replay.
- `bgb_engine.primitives.handlers` provides optional named handler registries and event dispatch for game-specific abilities; the handler protocol and rule behavior stay in the game package.
- `RulesPack.load(data_dir)` reads `rules.json` (schema 1) with `players`, `phases`, `initial_phase`, `decks` (file/key/private/limit), `abilities`, `board`, `scoring` and `config`. `DeckManager` handles seeded draw/reshuffle/discard and hand limits, `FlowController` phases/rotation/outbox, `PromptManager`/`ReactionEngine` prompts and reactions, and `ViewBuilder` seat/counter/pending/track views. The hand limit is opt-in: games call `over_hand_limit`/`discard_pending` at their own timing.
- `AbstractGame` calls `load_data()` during `__init__` so a game can build registries or typed objects from its pack, and `require_pack()` returns it. `RulesPack` exposes `cards(deck, convert=...)`, `ability_defs(kind)`, `deck_spec(name)`, `board_file(players)`, `read(name)` and `config`; `DeckManager.take()` pops a card without adding it to a hand. JSON keys are declared as `_KEY` constants in the game module (action ids as `_ID`, phases/zones/effects as `_KIND`, display labels as `_LABEL`); values live only in JSON.
- A match stores the rules version it was created with; actions refuse to run under other rules, and `upgrade_match` rebuilds a match before start or asks an `UpgradableRules` definition to migrate it in flight.
- Games are installed as entry points in the `boardgamebot.games` group. `games.plugins` validates instances, classes and zero-argument factories; `GamesConfig.ready()` registers them. A broken or duplicate entry point is logged and skipped, and `failed_plugins()` lists it; a match whose definition is missing keeps its slug on the match list and renders an unavailable page. There is no static built-in game list.
- The public game-author guide is `docs/writing-a-game.md`; keep it aligned with the engine contract and sample games.
- A non-active seat may act only while it has an open pending choice. Its definition returns those actions from `legal_actions`; while a choice is open, only its seat is needed, and otherwise the active seat is needed.
- `bgb_engine.examples.card_sample` is `CardSampleGame`: hands, a hidden deck, counters, phases, a pending choice and a reveal/undo path, with its deck and limits in `data/rules.json`.
- `bgb_engine.examples.grid_sample` is `GridSampleGame`: a 7×7 board, secret caches, unmarked objective starts, the grid renderer it feeds on the web, and its board config in `data/rules.json`.
- `bgb_engine.examples.graph_sample` is `GraphSampleGame`: graph nodes, paths, tokens, a finish condition, the graph renderer it feeds on the web, and its layout config in `data/rules.json`.
- Graph boards are web-only; `board/renderers/graph.py` normalizes coordinates and shapes SVG output.
- The engine package is published separately as `bgb-engine`; `bgb_engine` must not import Django, Discord or the host application.

## Deployment

- Two processes: the web ASGI process (`uvicorn config.asgi:application --lifespan off`) and the bot (`python manage.py runbot`, which also runs the outbox worker).
- `Procfile` declares `web`, `worker`, and a release `migrate`; `collectstatic` belongs in the build; WhiteNoise serves `staticfiles/`.
- `bin/post_compile` runs `scripts/install_game_plugins.py` at build time. It reads a private simple index from `BGB_PLUGIN_INDEX_URL`, optionally authenticates with `BGB_PLUGIN_INDEX_USERNAME`/`BGB_PLUGIN_INDEX_PASSWORD`, filters by `BGB_PLUGIN_PACKAGE_PREFIX`, uses `BGB_PLUGIN_FALLBACK_INDEX_URL` for dependencies, and installs with `uv pip install`; a failure is logged and the deploy continues without plugins.
- `SECRET_KEY` is required when `DEBUG` is off; `ALLOWED_HOSTS`, `DATABASE_URL`, `REDIS_URL`, the OAuth variables, `WEB_BASE_URL` and the `BGB_PLUGIN_*` variables configure the instance.
- CI is split: `.github/workflows/django.yml` runs the Django gates against PostgreSQL 17; `.github/workflows/engine.yml` runs the engine checks, builds `bgb-engine`, and publishes a `bgb-engine-v<version>` tag with PyPI trusted publishing. `.github/workflows/dokku.yml` deploys `main` to Dokku after Django CI succeeds, and `.github/workflows/publish-plugin.yml` is a reusable workflow that builds and publishes a plugin wheel; with `rebuild_app`, `DOKKU_SSH_TARGET`, `DOKKU_SSH_PRIVATE_KEY` and a pinned `DOKKU_SSH_KNOWN_HOSTS`, it also rebuilds the host.
