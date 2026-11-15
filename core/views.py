"""The Discord login the web display guards its pages with."""

import secrets
from typing import Any, cast

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import (Http404, HttpRequest, HttpResponse,
                         HttpResponseBase, HttpResponseRedirect)
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.functional import Promise
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.generic import TemplateView

from . import discord_api
from .forms import ChannelForm, PingRoleForm, ThreadForm, form_errors
from .services import guilds as guild_settings
from .services import permissions
from .constants import OAUTH_STATE_BYTES
from .models import Guild, Player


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
