"""Resolve the values Discord sends against the choices the bot offered."""

from typing import TYPE_CHECKING

from discord import Interaction, app_commands
from django.utils.translation import gettext_lazy as _

from games import registry
from games.services import guild_games
from games.services.errors import GameUnavailable, NoMatch, UnknownGame
from bgb_engine.base import GameDefinition
from games.models import Match, MatchStatus

from . import db
from .limits import CHOICE_LIMIT, CHOICE_NAME_LIMIT

if TYPE_CHECKING:
    from core.models import Guild


def _label(definition: GameDefinition) -> str:
    """Return how a game is offered in autocomplete."""
    return f'{definition.name} ({definition.slug})'


def _matches(definition: GameDefinition, wanted: str) -> bool:
    """Return True when ``wanted`` names ``definition``."""
    wanted = wanted.casefold()
    return wanted in (definition.slug.casefold(),
                      definition.name.casefold(),
                      _label(definition).casefold())


def game_choices(current: str,
                 slugs: list[str]) -> list[app_commands.Choice[str]]:
    """Return the enabled games whose label matches what was typed."""
    wanted = current.strip().casefold()
    definitions = registry.available()
    choices = []
    for slug in slugs:
        definition = definitions.get(slug)
        if definition is None:
            continue
        label = _label(definition)
        if not wanted or wanted in label.casefold():
            choices.append(app_commands.Choice(name=label[:CHOICE_NAME_LIMIT],
                                               value=definition.slug))
    return choices[:CHOICE_LIMIT]


def registered_game_choices(current: str) -> list[app_commands.Choice[str]]:
    """Return every installed game whose label matches what was typed."""
    wanted = current.strip().casefold()
    choices = []
    for definition in registry.available().values():
        label = _label(definition)
        if not wanted or wanted in label.casefold():
            choices.append(app_commands.Choice(name=label[:CHOICE_NAME_LIMIT],
                                               value=definition.slug))
    return choices[:CHOICE_LIMIT]


def resolve_game(raw: str, guild: 'Guild') -> GameDefinition:
    """Return the enabled game named by slug, name or autocomplete label."""
    wanted = raw.strip()
    available = set(guild_games.available_slugs(guild))
    definitions = registry.available()
    for slug, definition in definitions.items():
        if slug in available and _matches(definition, wanted):
            return definition
    for definition in definitions.values():
        if _matches(definition, wanted):
            raise GameUnavailable(wanted)
    raise UnknownGame(wanted)


def resolve_registered_game(raw: str) -> GameDefinition:
    """Return any installed game named by slug, name or autocomplete label."""
    wanted = raw.strip()
    for definition in registry.available().values():
        if _matches(definition, wanted):
            return definition
    raise UnknownGame(wanted)


def _game_name(match: Match) -> str:
    """Return the display name of the match's game."""
    try:
        return registry.get(match.slug).name
    except LookupError:
        return match.slug


def match_label(match: Match) -> str:
    """Return how a match is offered in autocomplete."""
    game = _game_name(match)
    if match.name:
        return (f'#{match.pk} {match.name} '
                f'({game}, {match.get_status_display()})')
    return f'#{match.pk} {game} ({match.get_status_display()})'


def open_matches(discord_guild_id: int, channel_id: int) -> list[Match]:
    """Return the matches reachable from a channel or thread."""
    return list(Match.objects.filter(
        Match.at_channel(channel_id),
        guild__discord_id=discord_guild_id,
        status__in=[MatchStatus.SETUP, MatchStatus.ACTIVE])
        .select_related('guild')
        .order_by('-created_at')[:CHOICE_LIMIT])


async def match_choices(interaction: Interaction,
                        current: str) -> list[app_commands.Choice[str]]:
    """Return the open matches of this channel whose label matches."""
    rows = await db.run_db(open_matches, interaction.guild_id or 0,
                           interaction.channel_id or 0)
    wanted = current.strip().casefold()
    return [app_commands.Choice(name=match_label(match)[:CHOICE_NAME_LIMIT],
                                value=str(match.pk))
            for match in rows
            if not wanted or wanted in match_label(match).casefold()][:CHOICE_LIMIT]


async def resolve_match(interaction: Interaction, raw: str | None) -> Match:
    """Return the match named, or the only open match of the channel.

    Seeding the caller's manager permission happens here, on every command.
    """
    await db.seed_managers(interaction)
    rows = await db.run_db(open_matches, interaction.guild_id or 0,
                           interaction.channel_id or 0)
    if raw is None:
        if not rows:
            raise NoMatch(str(_('No match is open here.')))
        if len(rows) > 1:
            raise NoMatch(str(_('Several matches are open here; name '
                                 'the one you mean.')))
        return rows[0]
    wanted = raw.strip()
    if wanted.isdigit():
        match = await db.run_db(
            db.match_row, int(wanted), interaction.guild_id or 0,
            interaction.channel_id or 0)
        if match is not None:
            return match
    for match in rows:
        labels = (str(match.pk), match_label(match).casefold(),
                  (match.name or match.slug).casefold(),
                  match.slug.casefold())
        if wanted.casefold() in labels:
            return match
    raise NoMatch(str(_('That match is no longer open here.')))