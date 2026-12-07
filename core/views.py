"""The Discord login the web display guards its pages with."""

import secrets
from typing import Any, cast

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Page, Paginator
from django.http import (Http404, HttpRequest, HttpResponse,
                         HttpResponseBase, HttpResponseRedirect)
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.functional import Promise
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.generic import TemplateView

from . import discord_api
from .forms import (ChannelForm, GameSelectionForm, PingRoleForm,
                    PublicDisplayForm, PublicDisplayOverrideForm, ThreadForm,
                    ThreadOverrideForm, form_errors)
from .services import guilds as guild_settings
from .services import permissions
from .constants import LIST_PAGE_SIZE, OAUTH_STATE_BYTES
from .models import Guild, Player
from games import registry
from games.models import GuildGame, Match
from games.services import guild_games
from games.services.matches import game_name, match_title


def _safe_next(request: HttpRequest, url: str) -> bool:
    """Return True when a next URL stays on this site."""
    return url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()},
        require_https=request.is_secure())


class LoginView(TemplateView):
    """Offer the Discord login button."""

    template_name = 'core/login.html'

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        context['discord_enabled'] = discord_api.discord_oauth_configured()
        return context


class DiscordConnectView(View):
    """Send the visitor to Discord to authorize the application."""

    http_method_names = ['get', 'options']

    def get(self, request: HttpRequest, *args: Any,
            **kwargs: Any) -> HttpResponse:
        if not discord_api.discord_oauth_configured():
            raise Http404(discord_api.DISCORD_OAUTH_DISABLED)
        state = secrets.token_urlsafe(OAUTH_STATE_BYTES)
        request.session[discord_api.STATE_SESSION_KEY] = state
        wanted = request.GET.get('next', '')
        if wanted and _safe_next(request, wanted):
            request.session[discord_api.NEXT_SESSION_KEY] = wanted
        else:
            request.session.pop(discord_api.NEXT_SESSION_KEY, None)
        return HttpResponseRedirect(discord_api.authorize_url(request, state))


class DiscordCallbackView(View):
    """Finish the Discord flow: verify it, then log the player in."""

    http_method_names = ['get', 'options']

    def get(self, request: HttpRequest, *args: Any,
            **kwargs: Any) -> HttpResponse:
        if not discord_api.discord_oauth_configured():
            raise Http404(discord_api.DISCORD_OAUTH_DISABLED)
        state = request.session.pop(discord_api.STATE_SESSION_KEY, None)
        if request.GET.get('error'):
            return self._refuse(request, _('Discord login was cancelled.'))
        code = request.GET.get('code')
        if (not code or not state or not secrets.compare_digest(
                request.GET.get('state', ''), state)):
            return self._refuse(request, discord_api.DISCORD_OAUTH_ERROR)
        try:
            identity = discord_api.fetch_discord_identity(request, code)
        except (requests.RequestException, KeyError, ValueError):
            return self._refuse(request, discord_api.DISCORD_OAUTH_ERROR)
        player = Player.objects.from_discord(discord_api.account_of(identity))
        discord_api.store_identity(request.session, identity)
        permissions.seed_managers(
            player, permissions.access_from_session(request.session))
        login(request, player,
              backend='django.contrib.auth.backends.ModelBackend')
        return redirect(self._next_url(request))

    def _next_url(self, request: HttpRequest) -> str:
        """Return the page the login was asked for, or the default one."""
        wanted = request.session.pop(discord_api.NEXT_SESSION_KEY, '')
        if wanted and _safe_next(request, wanted):
            return str(wanted)
        return str(settings.LOGIN_REDIRECT_URL)

    def _refuse(self, request: HttpRequest,
                reason: str | Promise) -> HttpResponse:
        """Send the visitor back to the login page with a message."""
        # No str(): the proxy is translated when the message is rendered.
        messages.error(request, cast(str, reason))
        return redirect('core:login')


def _choice_label(options: list[dict[str, Any]] | None, value: int | None,
                  prefix: str) -> str:
    """Return a stored Discord id's label, or its fallback."""
    if value is None:
        return ''
    for option in options or []:
        if option['id'] == value:
            return str(option['label'])
    return f'{prefix}{value}'


def _page_numbers(page_obj: Page[Any]) -> list[Any]:
    """Return the page numbers around the current one, with ellipses."""
    number = page_obj.number
    total = page_obj.paginator.num_pages
    start = max(1, number - 2)
    end = min(total, number + 2)
    pages: list[Any] = list(range(start, end + 1))
    if start > 1:
        pages.insert(0, page_obj.paginator.ELLIPSIS)
    if end < total:
        pages.append(page_obj.paginator.ELLIPSIS)
    return pages


def _managed_server_rows(request: HttpRequest,
                         player: Player) -> tuple[list[dict[str, Any]], bool]:
    """Return the servers the player manages and whether the session has any."""
    guilds = discord_api.session_guilds(request.session)
    session_rows = {int(guild['id']): guild for guild in guilds
                    if discord_api.manages_guild(guild)}
    granted = {guild.discord_id: guild
               for guild in permissions.managed_guilds(player)}
    known = ({guild.discord_id: guild
              for guild in Guild.objects.filter(
                  discord_id__in=session_rows.keys())}
             if session_rows else {})
    managed_ids = set(session_rows) | set(granted)
    bot_ids = discord_api.bot_guild_ids() if managed_ids else None
    rows: list[dict[str, Any]] = []
    for guild_id in managed_ids:
        entry = session_rows.get(guild_id)
        guild = granted.get(guild_id) or known.get(guild_id)
        name = (str(entry.get('name') or guild_id) if entry is not None
                else guild.name if guild is not None else str(guild_id))
        can_manage = (guild_id in granted
                      or (entry is not None
                          and discord_api.manages_guild(entry)))
        in_server = bot_ids is not None and guild_id in bot_ids
        rows.append({'discord_id': guild_id, 'name': name,
                     'added': guild is not None,
                     'settings_url': (reverse(
                         'core:guild_settings', args=[guild_id])
                         if can_manage else ''),
                     'invite_url': (discord_api.invite_url(guild_id)
                                    if not in_server else '')})
    rows.sort(key=lambda row: (row['name'].casefold(), row['discord_id']))
    return rows, bool(guilds)


@method_decorator(never_cache, name='dispatch')
class HomeView(LoginRequiredMixin, TemplateView):
    """List the servers the logged in player manages."""

    template_name = 'core/home.html'

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        player = cast(Player, self.request.user)
        rows, session_has_guilds = _managed_server_rows(self.request, player)
        page_obj = Paginator(rows, LIST_PAGE_SIZE).get_page(
            self.request.GET.get('page'))
        context.update(managed_guilds=page_obj.object_list,
                       session_has_guilds=session_has_guilds,
                       page_obj=page_obj,
                       page_numbers=_page_numbers(page_obj))
        return context


@method_decorator(never_cache, name='dispatch')
class MatchListView(LoginRequiredMixin, TemplateView):
    """List the matches the logged in player holds a seat in."""

    template_name = 'core/matches.html'

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        player = cast(Player, self.request.user)
        queryset = (Match.objects.filter(seats__player=player,
                                         is_replay=False, is_sandbox=False)
                    .select_related('guild')
                    .order_by('-created_at', '-pk').distinct())
        page_obj = Paginator(queryset, LIST_PAGE_SIZE).get_page(
            self.request.GET.get('page'))
        matches = []
        for match in page_obj.object_list:
            name = game_name(match)
            matches.append({'match': match, 'game_name': name,
                            'match_title': match_title(match, name)})
        context.update(matches=matches, page_obj=page_obj,
                       page_numbers=_page_numbers(page_obj))
        if player.is_superuser:
            context['import_url'] = reverse('board:match_import')
            context['replays_url'] = reverse('board:replay_list')
        return context


class GuildSettingsAccessMixin(LoginRequiredMixin):
    """Resolve and authorize the guild of a settings request."""

    guild: Guild
    player: Player
    discord_guild_id: int

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        self.player = request.user
        self.discord_guild_id = int(kwargs['discord_guild_id'])
        try:
            self.guild = guild_settings.guild_for_settings(
                request.session, self.player, self.discord_guild_id)
        except Guild.DoesNotExist as error:
            raise Http404(_('This server is not known.')) from error
        return super().dispatch(request, *args, **kwargs)


class GuildSettingsView(GuildSettingsAccessMixin, TemplateView):
    """Manage the defaults used by new matches of one server."""

    template_name = 'core/guild_settings.html'

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        channels = roles = None
        gone = False
        try:
            channels = discord_api.fetch_bot_channels(self.discord_guild_id)
            roles = discord_api.fetch_bot_roles(self.discord_guild_id)
        except discord_api.BotNotInServer:
            gone = True
        except requests.RequestException:
            messages.error(self.request,
                           _('Discord could not be reached; try again.'))
            gone = True
        guild = self.guild
        definitions = registry.available()
        available = set(guild_games.available_slugs(guild))
        rows = {row.slug: row
                for row in GuildGame.objects.filter(guild=guild)}
        games = []
        for slug, definition in definitions.items():
            row = rows.get(slug)
            public = (row.public_display
                      if row is not None and row.public_display is not None
                      else guild.public_display)
            games.append({
                'slug': slug, 'name': definition.name,
                'available': slug in available, 'public': public,
                'settings_url': reverse(
                    'core:guild_game_settings',
                    args=[self.discord_guild_id, slug]),
            })
        context.update(
            guild=guild,
            bot_gone=gone,
            invite_url=(discord_api.invite_url(self.discord_guild_id)
                        if gone else ''),
            channel=_choice_label(channels, guild.default_channel_id, '#'),
            ping_role=_choice_label(roles, guild.default_ping_role_id, '@'),
            channel_form=ChannelForm(
                options=channels, current=guild.default_channel_id,
                action=reverse('core:guild_setting_channel',
                               args=[self.discord_guild_id])),
            ping_form=PingRoleForm(
                options=roles, current=guild.default_ping_role_id,
                action=reverse('core:guild_setting_ping',
                               args=[self.discord_guild_id])),
            thread_form=ThreadForm(
                initial={'enabled': guild.thread_enabled},
                action=reverse('core:guild_setting_thread',
                               args=[self.discord_guild_id])),
            games=games,
            game_form=GameSelectionForm(
                choices=[(slug, f'{definition.name} ({slug})')
                         for slug, definition in definitions.items()],
                initial={'games': sorted(available)},
                action=reverse('core:guild_setting_games',
                               args=[self.discord_guild_id])),
            public_form=PublicDisplayForm(
                initial={'enabled': guild.public_display},
                action=reverse('core:guild_setting_public',
                               args=[self.discord_guild_id])))
        return context


class GuildSettingAction(GuildSettingsAccessMixin, View):
    """Shared redirect for the settings actions."""

    http_method_names = ['post', 'options']

    def back(self) -> HttpResponseBase:
        return redirect('core:guild_settings',
                        discord_guild_id=self.discord_guild_id)

    def options(self, request: HttpRequest, *args: Any,
                **kwargs: Any) -> HttpResponseBase:
        response = super().options(request, *args, **kwargs)
        response['Allow'] = 'POST, OPTIONS'
        return response


class GuildChannelSettingView(GuildSettingAction):
    """Set or clear the channel new matches use."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        if request.POST.get('action') == 'clear':
            guild_settings.clear_default_channel(self.guild, self.player)
            messages.success(request, _('New matches use the host channel.'))
            return self.back()
        try:
            options = discord_api.fetch_bot_channels(self.discord_guild_id)
        except (discord_api.BotNotInServer, requests.RequestException):
            messages.error(request, _('The bot cannot list the channels.'))
            return self.back()
        form = ChannelForm(request.POST, options=options,
                           current=self.guild.default_channel_id)
        if not form.is_valid():
            messages.error(request, form_errors(form))
            return self.back()
        channel_id = form.cleaned_data['channel_id']
        if not channel_id:
            guild_settings.clear_default_channel(self.guild, self.player)
            messages.success(request, _('New matches use the host channel.'))
            return self.back()
        guild_settings.set_default_channel(
            self.guild, int(channel_id), self.player)
        messages.success(request, _('The default channel is updated.'))
        return self.back()


class GuildPingSettingView(GuildSettingAction):
    """Set or clear the role named on a new match's join post."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        if request.POST.get('action') == 'clear':
            guild_settings.clear_default_ping_role(self.guild, self.player)
            messages.success(request, _('New matches ping no role.'))
            return self.back()
        try:
            options = discord_api.fetch_bot_roles(self.discord_guild_id)
        except (discord_api.BotNotInServer, requests.RequestException):
            messages.error(request, _('The bot cannot list the roles.'))
            return self.back()
        form = PingRoleForm(request.POST, options=options,
                            current=self.guild.default_ping_role_id)
        if not form.is_valid():
            messages.error(request, form_errors(form))
            return self.back()
        role_id = form.cleaned_data['role_id']
        if not role_id:
            guild_settings.clear_default_ping_role(self.guild, self.player)
            messages.success(request, _('New matches ping no role.'))
            return self.back()
        guild_settings.set_default_ping_role(
            self.guild, int(role_id), self.player)
        messages.success(request, _('The default ping role is updated.'))
        return self.back()


class GuildThreadSettingView(GuildSettingAction):
    """Enable or disable game threads for new matches."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        form = ThreadForm(request.POST)
        if not form.is_valid():
            messages.error(request, form_errors(form))
            return self.back()
        guild_settings.set_thread_enabled(
            self.guild, bool(form.cleaned_data['enabled']), self.player)
        messages.success(request, _('The thread default is updated.'))
        return self.back()


class GuildPublicSettingView(GuildSettingAction):
    """Show or hide new matches from visitors who are not logged in."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        form = PublicDisplayForm(request.POST)
        if not form.is_valid():
            messages.error(request, form_errors(form))
            return self.back()
        guild_settings.set_public_display(
            self.guild, bool(form.cleaned_data['enabled']), self.player)
        messages.success(request, _('The public display default is updated.'))
        return self.back()


class GuildGameSelectionView(GuildSettingAction):
    """Choose which installed games this server makes available."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        definitions = registry.available()
        form = GameSelectionForm(
            request.POST,
            choices=[(slug, f'{definition.name} ({slug})')
                     for slug, definition in definitions.items()])
        if not form.is_valid():
            messages.error(request, form_errors(form))
            return self.back()
        guild_games.set_selection(self.guild, form.cleaned_data['games'])
        messages.success(request, _('The available games are updated.'))
        return self.back()


class GuildGameAccessMixin(GuildSettingsAccessMixin):
    """Resolve and authorize the game of a per-game settings request."""

    slug: str

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        self.slug = kwargs['slug']
        try:
            registry.get(self.slug)
        except LookupError as error:
            raise Http404(_('This game is not installed.')) from error
        return super().dispatch(request, *args, **kwargs)

    def back(self) -> HttpResponseBase:
        return redirect('core:guild_game_settings',
                        discord_guild_id=self.discord_guild_id,
                        slug=self.slug)

    def row(self) -> GuildGame | None:
        """Return the override row of this game, when one exists."""
        return GuildGame.objects.filter(
            guild=self.guild, slug=self.slug).first()


class GuildGameSettingsView(GuildGameAccessMixin, TemplateView):
    """Manage the defaults one game uses in one server."""

    template_name = 'core/guild_game_settings.html'

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        channels = roles = None
        gone = False
        try:
            channels = discord_api.fetch_bot_channels(self.discord_guild_id)
            roles = discord_api.fetch_bot_roles(self.discord_guild_id)
        except discord_api.BotNotInServer:
            gone = True
        except requests.RequestException:
            messages.error(self.request,
                           _('Discord could not be reached; try again.'))
            gone = True
        guild = self.guild
        row = self.row()
        settings = guild_games.game_settings(guild, self.slug)
        thread = ('' if row is None or row.thread_enabled is None
                  else ('on' if row.thread_enabled else 'off'))
        public = ('' if row is None or row.public_display is None
                  else ('on' if row.public_display else 'off'))
        context.update(
            guild=guild, game=registry.get(self.slug), slug=self.slug,
            bot_gone=gone,
            invite_url=(discord_api.invite_url(self.discord_guild_id)
                        if gone else ''),
            channel=_choice_label(channels, settings.channel_id, '#'),
            ping_role=_choice_label(roles, settings.ping_role_id, '@'),
            channel_form=ChannelForm(
                options=channels,
                current=(row.default_channel_id if row is not None else None),
                empty_label=str(_('Use server default')),
                action=reverse('core:guild_game_setting_channel',
                               args=[self.discord_guild_id, self.slug])),
            ping_form=PingRoleForm(
                options=roles,
                current=(row.default_ping_role_id
                         if row is not None else None),
                empty_label=str(_('Use server default')),
                action=reverse('core:guild_game_setting_ping',
                               args=[self.discord_guild_id, self.slug])),
            thread_form=ThreadOverrideForm(
                initial={'enabled': thread},
                action=reverse('core:guild_game_setting_thread',
                               args=[self.discord_guild_id, self.slug])),
            public_form=PublicDisplayOverrideForm(
                initial={'enabled': public},
                action=reverse('core:guild_game_setting_public',
                               args=[self.discord_guild_id, self.slug])),
            reset_url=reverse('core:guild_game_setting_reset',
                              args=[self.discord_guild_id, self.slug]))
        return context


class GuildGameSettingAction(GuildGameAccessMixin, View):
    """Shared redirect for the per-game settings actions."""

    http_method_names = ['post', 'options']

    def options(self, request: HttpRequest, *args: Any,
                **kwargs: Any) -> HttpResponseBase:
        response = super().options(request, *args, **kwargs)
        response['Allow'] = 'POST, OPTIONS'
        return response


class GuildGameChannelSettingView(GuildGameSettingAction):
    """Set or clear one game's channel."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        row = self.row()
        if request.POST.get('action') == 'clear':
            guild_games.set_channel(self.guild, self.slug, None)
            messages.success(request, _('The game uses the server channel.'))
            return self.back()
        try:
            options = discord_api.fetch_bot_channels(self.discord_guild_id)
        except (discord_api.BotNotInServer, requests.RequestException):
            messages.error(request, _('The bot cannot list the channels.'))
            return self.back()
        form = ChannelForm(
            request.POST, options=options,
            current=(row.default_channel_id if row is not None else None),
            empty_label=str(_('Use server default')))
        if not form.is_valid():
            messages.error(request, form_errors(form))
            return self.back()
        channel_id = form.cleaned_data['channel_id']
        guild_games.set_channel(
            self.guild, self.slug, int(channel_id) if channel_id else None)
        messages.success(request, _('The game channel is updated.'))
        return self.back()


class GuildGamePingSettingView(GuildGameSettingAction):
    """Set or clear one game's ping role."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        row = self.row()
        if request.POST.get('action') == 'clear':
            guild_games.set_ping(self.guild, self.slug, None)
            messages.success(request, _('The game uses the server ping role.'))
            return self.back()
        try:
            options = discord_api.fetch_bot_roles(self.discord_guild_id)
        except (discord_api.BotNotInServer, requests.RequestException):
            messages.error(request, _('The bot cannot list the roles.'))
            return self.back()
        form = PingRoleForm(
            request.POST, options=options,
            current=(row.default_ping_role_id if row is not None else None),
            empty_label=str(_('Use server default')))
        if not form.is_valid():
            messages.error(request, form_errors(form))
            return self.back()
        role_id = form.cleaned_data['role_id']
        guild_games.set_ping(
            self.guild, self.slug, int(role_id) if role_id else None)
        messages.success(request, _('The game ping role is updated.'))
        return self.back()


class GuildGameThreadSettingView(GuildGameSettingAction):
    """Set or clear one game's thread override."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        form = ThreadOverrideForm(request.POST)
        if not form.is_valid():
            messages.error(request, form_errors(form))
            return self.back()
        value = {'': None, 'on': True, 'off': False}[
            form.cleaned_data['enabled']]
        guild_games.set_thread(self.guild, self.slug, value)
        messages.success(request, _('The game thread default is updated.'))
        return self.back()


class GuildGamePublicSettingView(GuildGameSettingAction):
    """Set or clear one game's public display override."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        form = PublicDisplayOverrideForm(request.POST)
        if not form.is_valid():
            messages.error(request, form_errors(form))
            return self.back()
        value = {'': None, 'on': True, 'off': False}[
            form.cleaned_data['enabled']]
        guild_games.set_public_display(self.guild, self.slug, value)
        messages.success(request, _('The game public display is updated.'))
        return self.back()


class GuildGameResetView(GuildGameSettingAction):
    """Delete one game's overrides, restoring the server defaults."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        guild_games.clear_override(self.guild, self.slug)
        messages.success(request, _('The game is back to the server default.'))
        return self.back()
