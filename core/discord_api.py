"""Discord OAuth2, and the identity reads the web login needs beside it."""

import logging
from typing import Any, cast
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.contrib.sessions.backends.base import SessionBase
from django.core.cache import cache
from django.http import HttpRequest
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from .constants import HTTP_TIMEOUT_SECONDS
from .models import DiscordAccount

logger = logging.getLogger(__name__)

DISCORD_AUTHORIZE_URL = 'https://discord.com/oauth2/authorize'
DISCORD_API_BASE_URL = 'https://discord.com/api/v10'

# Session keys of the login flow.
STATE_SESSION_KEY = 'discord_oauth_state'
NEXT_SESSION_KEY = 'discord_oauth_next'
USER_SESSION_KEY = 'discord_user'
GUILDS_SESSION_KEY = 'discord_guilds'

# Scopes asked for, and the Manage Server bit Discord reports per guild.
DISCORD_OAUTH_SCOPES = 'identify guilds'
MANAGE_GUILD = 0x20

# Permissions the bot needs: see the channel, post the board (an embed), read
# its own message back to edit it, create and unarchive threads, and answer
# in threads.
VIEW_CHANNELS = 1 << 10
SEND_MESSAGES = 1 << 11
EMBED_LINKS = 1 << 14
READ_MESSAGE_HISTORY = 1 << 16
MANAGE_THREADS = 1 << 34
CREATE_PUBLIC_THREADS = 1 << 35
SEND_MESSAGES_IN_THREADS = 1 << 38
BOT_PERMISSIONS = (VIEW_CHANNELS | SEND_MESSAGES | EMBED_LINKS
                   | READ_MESSAGE_HISTORY | MANAGE_THREADS
                   | CREATE_PUBLIC_THREADS | SEND_MESSAGES_IN_THREADS)
BOT_SCOPES = 'bot applications.commands'

# Bot-token reads of a server used by the settings page.
BOT_REFUSED_STATUSES = (401, 403)
BOT_UNKNOWN_GUILD = 10004
PLAYABLE_CHANNEL_TYPES = frozenset({0, 5})
BOT_LIST_KEY = 'core:bot_list:{}'
BOT_GUILDS_KEY = 'core:bot_guilds'
BOT_LIST_TIMEOUT = 300

DISCORD_OAUTH_DISABLED = _('Discord login is not configured.')
DISCORD_OAUTH_ERROR = _('Discord login failed. Please try again.')


class BotNotInServer(requests.RequestException):
    """Discord refused a bot-token read: the bot is not in that server."""


def discord_oauth_configured() -> bool:
    """Return True when the Discord application credentials are set."""
    return bool(settings.DISCORD_CLIENT_ID and settings.DISCORD_CLIENT_SECRET)


def discord_redirect_uri(request: HttpRequest) -> str:
    """Return the callback URI sent to Discord."""
    return settings.DISCORD_REDIRECT_URI or request.build_absolute_uri(
        reverse('core:discord_callback'))


def invite_url(discord_guild_id: int) -> str:
    """Return the page adding the bot to one server, or empty unconfigured."""
    if not settings.DISCORD_CLIENT_ID:
        return ''
    params = urlencode({
        'client_id': settings.DISCORD_CLIENT_ID,
        'scope': BOT_SCOPES,
        'permissions': BOT_PERMISSIONS,
        'guild_id': discord_guild_id,
        'disable_guild_select': 'true',
    })
    return f'{DISCORD_AUTHORIZE_URL}?{params}'


def manages_guild(guild: dict[str, Any]) -> bool:
    """Return True when the session says the player may manage a guild."""
    return bool(int(guild.get('permissions') or 0) & MANAGE_GUILD)


def authorize_url(request: HttpRequest, state: str) -> str:
    """Return the Discord page the visitor authorizes the application on."""
    params = urlencode({
        'client_id': settings.DISCORD_CLIENT_ID or '',
        'redirect_uri': discord_redirect_uri(request),
        'response_type': 'code',
        'scope': DISCORD_OAUTH_SCOPES,
        'state': state,
    })
    return f'{DISCORD_AUTHORIZE_URL}?{params}'


def fetch_discord_identity(request: HttpRequest, code: str) -> dict[str, Any]:
    """Exchange a code for the account it belongs to and the guilds it is in.

    Raises requests.RequestException, KeyError or ValueError on failure.
    """
    token = requests.post(
        f'{DISCORD_API_BASE_URL}/oauth2/token',
        data={
            'client_id': settings.DISCORD_CLIENT_ID,
            'client_secret': settings.DISCORD_CLIENT_SECRET,
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': discord_redirect_uri(request),
        },
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    token.raise_for_status()
    headers = {'Authorization': f'Bearer {token.json()["access_token"]}'}
    account = requests.get(f'{DISCORD_API_BASE_URL}/users/@me',
                           headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
    account.raise_for_status()
    guilds = requests.get(f'{DISCORD_API_BASE_URL}/users/@me/guilds',
                          headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
    guilds.raise_for_status()
    return {'account': account.json(), 'guilds': guilds.json()}


def account_of(identity: dict[str, Any]) -> DiscordAccount:
    """Return the Discord account the fetched identity describes."""
    account = identity['account']
    return DiscordAccount(id=int(account['id']),
                          name=account.get('username', ''))


def store_identity(session: SessionBase, identity: dict[str, Any]) -> None:
    """Keep the logged in account and its guilds, with their permissions."""
    account = identity['account']
    session[USER_SESSION_KEY] = {'id': int(account['id']),
                                 'username': account.get('username', '')}
    session[GUILDS_SESSION_KEY] = [
        {'id': int(guild['id']),
         'name': guild.get('name') or str(guild['id']),
         'permissions': int(guild.get('permissions') or 0)}
        for guild in identity['guilds']]


def session_guilds(session: SessionBase) -> list[dict[str, Any]]:
    """Return the guilds the logged in account belongs to."""
    guilds: list[dict[str, Any]] = session.get(GUILDS_SESSION_KEY, [])
    return guilds


def session_guild(session: SessionBase,
                  discord_guild_id: int) -> dict[str, Any] | None:
    """Return one guild of the logged in account, when it is one of them."""
    return next((guild for guild in session_guilds(session)
                 if guild['id'] == discord_guild_id), None)


def _unknown_guild(response: requests.Response) -> bool:
    """Return True when Discord does not know the guild to the bot."""
    if response.status_code != 404:
        return False
    try:
        return bool(response.json().get('code') == BOT_UNKNOWN_GUILD)
    except (ValueError, AttributeError):
        return False


def _bot_get(path: str) -> Any:
    """Read one bot-token endpoint, refusing a server the bot left."""
    token = settings.DISCORD_TOKEN
    if not token:
        return None
    response = requests.get(
        f'{DISCORD_API_BASE_URL}{path}',
        headers={'Authorization': f'Bot {token}'},
        timeout=HTTP_TIMEOUT_SECONDS)
    if response.status_code in BOT_REFUSED_STATUSES or _unknown_guild(response):
        raise BotNotInServer(path)
    response.raise_for_status()
    return response.json()


def _bot_list(key: str, path: str) -> list[dict[str, Any]]:
    """Read a bot-token list once, then keep it briefly."""
    cached = cast(list[dict[str, Any]] | None, cache.get(key))
    if cached is not None:
        return cached
    listed = _bot_get(path)
    if not isinstance(listed, list):
        return []
    rows = cast(list[dict[str, Any]], listed)
    cache.set(key, rows, BOT_LIST_TIMEOUT)
    return rows


def bot_guild_ids() -> set[int] | None:
    """Return the servers the bot is in, or None when that is unknown."""
    token = settings.DISCORD_TOKEN
    if not token:
        return None
    cached = cast(list[int] | None, cache.get(BOT_GUILDS_KEY))
    if cached is not None:
        return {int(value) for value in cached}
    try:
        response = requests.get(
            f'{DISCORD_API_BASE_URL}/users/@me/guilds',
            headers={'Authorization': f'Bot {token}'},
            timeout=HTTP_TIMEOUT_SECONDS)
        response.raise_for_status()
        listed = response.json()
    except (requests.RequestException, ValueError):
        return None
    if not isinstance(listed, list):
        return None
    try:
        ids = {int(guild['id']) for guild in listed}
    except (KeyError, TypeError, ValueError):
        return None
    cache.set(BOT_GUILDS_KEY, sorted(ids), BOT_LIST_TIMEOUT)
    return ids


def fetch_bot_channels(discord_guild_id: int) -> list[dict[str, Any]]:
    """Return normal text channels as picker choices."""
    listed = _bot_list(
        BOT_LIST_KEY.format(f'channels:{discord_guild_id}'),
        f'/guilds/{discord_guild_id}/channels')
    return [{'id': int(channel['id']),
             'label': f"#{channel.get('name') or channel['id']}"}
            for channel in listed
            if channel.get('type') in PLAYABLE_CHANNEL_TYPES]


def fetch_bot_roles(discord_guild_id: int) -> list[dict[str, Any]]:
    """Return mentionable roles as picker choices."""
    listed = _bot_list(
        BOT_LIST_KEY.format(f'roles:{discord_guild_id}'),
        f'/guilds/{discord_guild_id}/roles')
    return [{'id': int(role['id']),
             'label': f"@{role.get('name') or role['id']}"}
            for role in listed
            if int(role['id']) != discord_guild_id and not role.get('managed')]


def channel_label(discord_guild_id: int, channel_id: int | None) -> str:
    """Return how a stored channel is shown, with its Discord name."""
    return _label_of(fetch_bot_channels(discord_guild_id), channel_id, '#')


def role_label(discord_guild_id: int, role_id: int | None) -> str:
    """Return how a stored role is shown, with its Discord name."""
    return _label_of(fetch_bot_roles(discord_guild_id), role_id, '@')


def _label_of(choices: list[dict[str, Any]], value: int | None,
              prefix: str) -> str:
    """Return the label of a stored choice, falling back to its id."""
    if value is None:
        return ''
    for choice in choices:
        if choice['id'] == value:
            return str(choice['label'])
    return f'{prefix}{value}'
