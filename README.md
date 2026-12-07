# BoardGameBot

A Discord bot for asynchronous, turn-based board games, with a web page that shows each table, lets a seated player take a turn, and lets a server share a match outside Discord.

## What it does

- Opens a table in a Discord channel or public thread and seats players.
- Posts the live board message for each match, with buttons to join, leave, start, close, take a turn, undo, redo and open private information; a new active player is pinged when the board is replaced, unless the match has turn pings turned off.
- Keeps an action log, undo/redo, and a final recap.
- Shows the table on the web, where a seated player can take a turn, undo, redo and jump to any listed history position; a server can make its matches public for visitors.
- Replays a match from its retained history on the web, with previous/next, play/pause and speed controls; public servers can expose the replay to visitors, and an admin can download a full bundle to debug or move the match to another host.
- Includes Card Sample Game and Grid Sample Game as sample games.

## Engine package

The game engine is the separate MIT package [`bgb-engine`](packages/bgb-engine). It includes an abstract base game (`AbstractGame`) so a game can supply a JSON data pack and handler functions instead of implementing the whole contract. Game authors can follow the [Writing a Game guide](docs/writing-a-game.md).

## Discord commands

| Command | Effect |
| --- | --- |
| `/match new game:<game> [seats] [policy] [name] [channel] [ping] [turn_pings]` | Opens a match in a text channel, seats the caller, and posts its board. The caller is the host. |
| `/match join` / `/match leave` | Takes or frees a seat before the start. One seat per player. |
| `/match fill` | Fills every free seat with the caller, for testing a table alone (managers and superusers). |
| `/match start` | Starts the table once every seat is taken (host or manager). |
| `/match act` | Opens the caller's private move panel. |
| `/match private` | Shows the private information of the caller's seat. |
| `/match undo [force] [reason]` | Undoes the live action; a host or manager may force a reveal or a random action, with a reason. |
| `/match redo [force] [reason]` | Redoes the newest applied undo; a host or manager may force someone else's undo, with a reason. |
| `/match close` | Ends the match early as an undoable action (host or manager). |
| `/match pings [enabled]` | Shows or turns on or off the per-turn pings of a match (host or manager). |
| `/match upgrade` | Moves the match to the installed rules (host or manager). |
| `/match board` | Reposts or refreshes the public board. |
| `/match status` | Shows the table state privately. |
| `/manager add @user` / `/manager remove @user` | Gives or withdraws the server's manager permission (managers only). |
| `/manager channel set`, `clear`, `show` | Sets, clears or shows the default channel for new matches. |
| `/manager ping set`, `clear`, `show` | Sets, clears or shows the role pinged when a match opens. |
| `/manager thread on`, `off`, `show` | Enables or disables threads for new matches. |

Game and match options accept either the value or the label autocomplete showed:
- `policy` is `SAFE` by default, which stops a player undoing a reveal or a random action; `ALL` lets them.
- `channel` overrides the server's default channel and `ping` overrides its default ping role.
- `turn_pings` defaults to on; a host or manager can turn it off when opening a table, from the match page, or with `/match pings`, for example when playing live. The one-time role ping when the table opens is unaffected, and a live match that starts in a thread still pings every seated player once so Discord adds them to the thread.

When the server enables threads, the bot creates a public thread under that post and uses it once the match starts; the channel post stays in place as a public embed without controls and keeps receiving updates. Otherwise gameplay stays in the channel and the channel post keeps its controls. The game embed is edited in place while no new player needs to act, and replaced when a new player becomes active; a recap is posted when the game ends.

## Hosts and managers

The player who opens a table is its host. The host may start, close, upgrade, and force-undo that match.

A server manager may do the same for every match of that server. Managers are the people Discord allows to manage the server, plus anyone an existing manager adds with `/manager add`. The permission is granted automatically the first time a Discord server manager uses a match command or logs in to the web page. Server managers and Django superusers may use `/match fill` to take every free seat themselves when testing a multi-player game.

A manager who is still a Discord server administrator keeps the permission: remove their Discord permission first, then `/manager remove`, for that to stick. Superusers of the web admin manage every server.

## The web page

Log in with Discord to see:

- a home page listing the servers you manage, with settings and invite buttons;
- a separate Matches page listing the matches you hold a seat in.

The server settings page lets a manager choose the default channel, the role pinged when a match opens, and whether new matches use a thread. The same defaults are available through `/manager channel`, `/manager ping` and `/manager thread`.

A match page shows the match name, status, seats, zones, pending prompt, final standings and action log. A seated player also sees their own private information and the moves they may make, with buttons to play a move, undo the live action, redo an undo, and a history picker that jumps to any position, including one that was undone; a host or manager may also force an undo, redo or jump with a reason, and turn the match's per-turn pings on or off. Nobody sees another seat's private state. The page refreshes by itself while it is open. Grid boards can be enlarged with their zoom controls, and selecting a cell shows its full label and contents.

A match page links to a read-only replay of the history that is still retained. The replay page steps through past positions with previous/next, play/pause, speed and position controls, and it never shows another seat's private state. A server's public display makes the replay public too. Active matches keep the live page for real-time updates; the replay page has a Back to live match link.

A server manager or Django superuser can download a full-information replay bundle from a replay page, or with `manage.py export_match`. The default download is a ZIP containing `match.json`; `?format=json` and `?format=gzip` are available for scripts. The bundle includes every seat's private state and is meant for debugging or moving a match to another host. Regular players can replay a match on the same host, but cannot download that file.

A superuser can import a bundle from **Your matches** with the **Import replay** button, or with `manage.py import_match`. The upload page accepts ZIP, `.json.gz` and plain `.json`, allows an existing server or the local Replays guild as the target, and caps compressed uploads at 128 MiB. Imported matches are read-only replays and only open with a superuser account.

The **Replays** button on **Your matches** opens a paginated library of imported replays, with Open and Debug links for each one. The library is superuser-only and is also linked from the import and replay pages. The debug view shows raw game state to superusers; exception details appear only when `DEBUG` is on.

A server can make its matches public. Set **public display** on the server in the Django admin (`/admin/`); visitors who are not logged in then see the public state only, never a hand. Without it, a match page asks for a Discord login.

## Running your own instance

### Requirements

- Python 3.14
- PostgreSQL
- [uv](https://docs.astral.sh/uv/) for the dependencies and the virtual environment
- A Discord application (bot token, and OAuth2 credentials for the web page)

### Install

```sh
uv sync --locked --no-dev
cp .env.example .env
```

Create the PostgreSQL database named in `DATABASE_URL`, then:

```sh
uv run --no-sync python manage.py migrate
uv run --no-sync python manage.py collectstatic --no-input
uv run --no-sync python manage.py createsuperuser
```

`createsuperuser` creates the account for the Django admin; it is separate from the Discord login.

### Environment variables

| Variable | Required | Description |
| --- | --- | --- |
| `SECRET_KEY` | Yes | Django secret key. Required as soon as `DEBUG` is off. |
| `DEBUG` | Yes | `True` in development, `False` in production. |
| `ALLOWED_HOSTS` | Yes | Space-separated host names the site answers for. |
| `DATABASE_URL` | Yes | PostgreSQL URL, e.g. `postgres://user:password@host:5432/boardgamebot`. |
| `DISCORD_TOKEN` | Yes (bot) | Bot token of the Discord application. |
| `REDIS_URL` | Yes (web page) | Redis URL for real-time match updates, e.g. `redis://host:6379/0`. |
| `DISCORD_CLIENT_ID` | Yes (web page) | Application ID, for the Discord login. |
| `DISCORD_CLIENT_SECRET` | Yes (web page) | Application client secret. |
| `DISCORD_REDIRECT_URI` | No | OAuth2 redirect; defaults to `/discord/callback/` on the running site. |
| `WEB_BASE_URL` | No | Public base URL of the web page; the bot puts it in its links. |
| `TEST_GUILD_ID` | No | Space-separated server IDs where slash commands are registered immediately instead of after Discord's global propagation. |
| `BGB_PLUGIN_INDEX_URL` | No | Simple index of the private game plugin packages, read by `scripts/install_game_plugins.py` at build time. Without it no plugin is installed. |
| `BGB_PLUGIN_INDEX_USERNAME` / `BGB_PLUGIN_INDEX_PASSWORD` | No | Basic-auth credentials of that index; set both or neither. |
| `BGB_PLUGIN_PACKAGE_PREFIX` | No | Install only packages whose name starts with this prefix. |
| `BGB_PLUGIN_FALLBACK_INDEX_URL` | No | Index for the plugins' dependencies; defaults to `https://pypi.org/simple`. |

Without the OAuth variables, the bot still plays; the web page cannot log anyone in.

### Discord application

1. Create an application at <https://discord.com/developers/applications>, add a bot, and copy its token into `DISCORD_TOKEN`.
2. Add the web page callback (`<WEB_BASE_URL>/discord/callback/`) to the application's OAuth2 redirects if you want the web login.
3. Invite the bot with the `bot` and `applications.commands` scopes. The invite button on the home page is shown while the bot is not in that server and carries the permissions the board needs: view channels, send messages, embed links, read message history, manage threads, create public threads, and send messages in threads.
4. No privileged intents are needed: the bot requests only the guilds intent.

### Start the processes

The instance is two long-running processes. Activate the virtual environment first, or prefix each command with `uv run --no-sync`.

```sh
# web page
python -m uvicorn config.asgi:application --lifespan off

# Discord bot and its message queue
python manage.py runbot
```

Keep both running with whatever process manager your host provides. If your platform reads a `Procfile`, it declares a `web` process for the first command, a `worker` process for the second, and a release `migrate`. `collectstatic` belongs in the build step, and `migrate` before the web process starts.

`GET /healthz` answers without querying the database and can be used as a health check. The web process serves the static files through WhiteNoise, so no separate static server is required.

### First steps

1. Open `/admin/` with the superuser account and set **public display**, a default channel and a default ping role on a server as needed.
2. Invite the bot to a server, from the home page or with the application's invite URL.
3. Run `/match new` in a channel, invite players with `/match join`, and start with `/match start`.
4. Add managers with `/manager add`, or rely on Discord's **Manage Server** permission.

### Updating

```sh
uv sync --locked --no-dev
uv run --no-sync python manage.py migrate
uv run --no-sync python manage.py collectstatic --no-input
```

Restart both processes afterwards.

### Maintenance

- Back up the PostgreSQL database; it holds every match, player, and server.
- `python manage.py prune_snapshots` leaves active matches untouched and deletes all snapshots for matches finished more than seven days ago. `--keep N` keeps the newest N snapshots of eligible matches, `--finished-before DAYS` changes the cutoff, and `--include-active` opts active matches in. Pruned steps can no longer be undone or replayed.
- `python manage.py export_match <match_id> <file.zip>` writes a full replay bundle; the suffix selects `.zip` (recommended), `.json.gz` or `.json`. `python manage.py import_match <file>` auto-detects ZIP, gzip or plain JSON and loads a read-only replay. Export before pruning if a full history must be kept.
- The Django admin lists servers, players, matches, actions, and pending posts for inspection.

## Sample Games

BoardGameBot includes three original sample games: Card Sample Game, Grid Sample Game and Graph Sample Game. Their purpose is to test the bot and provide references for game authors. They are not adaptations of any published game.

See the [sample games rules](docs/sample-games.md).

## License

Released under the [MIT License](LICENSE).
