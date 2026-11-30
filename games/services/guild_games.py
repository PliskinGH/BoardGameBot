"""Per-server game availability and default overrides."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from games import registry
from games.models import GuildGame

from .errors import GameUnavailable, UnknownGame

if TYPE_CHECKING:
    from bgb_engine.base import GameDefinition
    from core.models import Guild


@dataclass(frozen=True)
class GameSettings:
    """The effective defaults one game uses in one server."""

    channel_id: int | None
    ping_role_id: int | None
    thread_enabled: bool
    public_display: bool


def available_slugs(guild: 'Guild') -> list[str]:
    """Return the slugs a manager has enabled in ``guild``."""
    definitions = registry.available()
    rows = {row.slug: row for row in GuildGame.objects.filter(guild=guild)}
    return [slug for slug in definitions
            if (row := rows.get(slug)) is not None and row.enabled]


def available_definitions(
        guild: 'Guild') -> list[tuple[str, 'GameDefinition']]:
    """Return the enabled definitions of ``guild`` in registry order."""
    definitions = registry.available()
    return [(slug, definitions[slug]) for slug in available_slugs(guild)]


def game_settings(guild: 'Guild', slug: str) -> GameSettings:
    """Return the effective settings of ``slug``, falling back to the guild."""
    row = GuildGame.objects.filter(guild=guild, slug=slug).first()
    channel = (row.default_channel_id
               if row is not None and row.default_channel_id is not None
               else guild.default_channel_id)
    ping = (row.default_ping_role_id
            if row is not None and row.default_ping_role_id is not None
            else guild.default_ping_role_id)
    thread = (row.thread_enabled
              if row is not None and row.thread_enabled is not None
              else guild.thread_enabled)
    public = (row.public_display
              if row is not None and row.public_display is not None
              else guild.public_display)
    return GameSettings(channel_id=channel, ping_role_id=ping,
                        thread_enabled=bool(thread),
                        public_display=bool(public))


def _row(guild: 'Guild', slug: str) -> GuildGame:
    """Return the row for ``slug``, creating a disabled one when absent."""
    row, _created = GuildGame.objects.get_or_create(guild=guild, slug=slug)
    return row


def set_enabled(guild: 'Guild', slug: str, enabled: bool) -> GuildGame:
    """Enable or disable ``slug`` in ``guild``."""
    row = _row(guild, slug)
    row.enabled = bool(enabled)
    row.save(update_fields=['enabled'])
    return row


def clear_override(guild: 'Guild', slug: str) -> None:
    """Delete the override row, restoring the server defaults."""
    GuildGame.objects.filter(guild=guild, slug=slug).delete()


def reset(guild: 'Guild') -> None:
    """Delete every override row of ``guild``."""
    GuildGame.objects.filter(guild=guild).delete()


def set_channel(guild: 'Guild', slug: str, channel_id: int | None) -> GuildGame:
    """Store the channel override of ``slug``."""
    row = _row(guild, slug)
    row.default_channel_id = channel_id
    row.save(update_fields=['default_channel_id'])
    return row


def set_ping(guild: 'Guild', slug: str, role_id: int | None) -> GuildGame:
    """Store the ping role override of ``slug``."""
    row = _row(guild, slug)
    row.default_ping_role_id = role_id
    row.save(update_fields=['default_ping_role_id'])
    return row


def set_thread(guild: 'Guild', slug: str, enabled: bool | None) -> GuildGame:
    """Store the thread override of ``slug``; ``None`` inherits the server."""
    row = _row(guild, slug)
    row.thread_enabled = enabled
    row.save(update_fields=['thread_enabled'])
    return row


def set_public_display(guild: 'Guild', slug: str,
                       enabled: bool | None) -> GuildGame:
    """Store the public display override of ``slug``; ``None`` inherits."""
    row = _row(guild, slug)
    row.public_display = enabled
    row.save(update_fields=['public_display'])
    return row


def set_selection(guild: 'Guild', slugs: list[str]) -> None:
    """Store which registered games ``guild`` makes available."""
    wanted = set(slugs)
    for slug in registry.available():
        row = _row(guild, slug)
        row.enabled = slug in wanted
        row.save(update_fields=['enabled'])


def require_available(guild: 'Guild', slug: str) -> None:
    """Refuse a game that is not registered or not enabled in ``guild``."""
    if slug not in registry.available():
        raise UnknownGame(slug)
    if slug not in available_slugs(guild):
        raise GameUnavailable(slug)