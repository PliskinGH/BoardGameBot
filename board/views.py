"""The read-only web display of matches, plus optional web play."""

from typing import Any, cast

from django.contrib import messages
from django.contrib.auth.mixins import AccessMixin, LoginRequiredMixin
from django.http import HttpRequest, HttpResponse, HttpResponseBase
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.generic import TemplateView

from bgb_engine.base import IllegalAction
from core import discord_api
from core.services import permissions
from core.models import Guild, Player
from games.models import Match, MatchStatus
from games.services import actions, matches, undo
from games.services.errors import (NotASeat, ServiceError, UnknownGame,
                                   UnknownStep)
from games.services.matches import match_title
from games.services.messages import refusal_text
from games.services.projections import render_model, viewer_position

from . import queries
from .constants import RECENT_MATCHES_LIMIT


@method_decorator(never_cache, name='dispatch')
class IndexView(LoginRequiredMixin, TemplateView):
    """List the matches the logged in player holds a seat in."""

    template_name = 'board/index.html'

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        context.update(self._guilds())
        player = queries.current_player(self.request)
        if player is None:
            context['matches'] = []
            return context
        rows = (Match.objects.filter(seats__player=player)
                .select_related('guild').distinct()[:RECENT_MATCHES_LIMIT])
        context['matches'] = [
            {'match': match, 'game_name': queries.game_name(match),
             'match_title': match_title(match, queries.game_name(match))}
            for match in rows]
        return context

    def _guilds(self) -> dict[str, Any]:
        """Return the servers the player manages, with their invite links."""
        guilds = discord_api.session_guilds(self.request.session)
        session_rows = {int(guild['id']): guild for guild in guilds
                        if discord_api.manages_guild(guild)}
        player = queries.current_player(self.request)
        granted = ({guild.discord_id: guild
                    for guild in permissions.managed_guilds(player)}
                   if player is not None else {})
        known = ({guild.discord_id: guild
                  for guild in Guild.objects.filter(
                      discord_id__in=session_rows.keys())}
                 if session_rows else {})
        managed_ids = set(session_rows) | set(granted)
        bot_ids = (discord_api.bot_guild_ids()
                   if managed_ids else None)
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
        rows.sort(key=lambda row: row['name'].casefold())
        return {'managed_guilds': rows, 'session_has_guilds': bool(guilds)}


@method_decorator(never_cache, name='dispatch')
class MatchView(AccessMixin, TemplateView):
    """Show a match, publicly when its server allows it."""

    template_name = 'board/match.html'
    match: Match

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        """Let a visitor in only when the server has made it public."""
        self.match = queries.match_for_display(
            int(kwargs['discord_guild_id']), int(kwargs['pk']))
        if (not request.user.is_authenticated
                and not queries.public_display(self.match)):
            return self.handle_no_permission()
        return super().dispatch(request, *args, **kwargs)

    def get(self, request: HttpRequest, *args: Any,
            **kwargs: Any) -> HttpResponse:
        try:
            return super().get(request, *args, **kwargs)
        except UnknownGame:
            return render(
                request, 'board/unavailable.html',
                {'match': self.match,
                 'match_title': match_title(self.match, self.match.slug)},
                status=409)

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        match = self.match
        state_url = reverse('board:match_state',
                            args=[match.guild.discord_id, match.pk])
        context.update(queries.state_context(
            match, queries.current_player(self.request), state_url))
        context['public_view'] = not self.request.user.is_authenticated
        return context


@method_decorator(never_cache, name='dispatch')
class MatchStateView(TemplateView):
    """Render the match state, or answer 204 when the viewer is up to date."""

    template_name = 'board/_state.html'
    match: Match

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        """Refuse a poll the match page would send to login."""
        self.match = queries.match_for_display(
            int(kwargs['discord_guild_id']), int(kwargs['pk']))
        if (not request.user.is_authenticated
                and not queries.public_display(self.match)):
            return HttpResponse(status=403)
        return super().dispatch(request, *args, **kwargs)

    def get(self, request: HttpRequest, *args: Any,
            **kwargs: Any) -> HttpResponse:
        match = self.match
        since = self._since(request)
        if match.status != MatchStatus.SETUP and since == match.version:
            response = HttpResponse(status=204)
            response['X-Match-Version'] = str(match.version)
            return response
        try:
            return super().get(request, *args, **kwargs)
        except UnknownGame:
            response = HttpResponse(status=409)
            response['X-Match-Version'] = str(match.version)
            return response

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        match = self.match
        state_url = reverse('board:match_state',
                            args=[match.guild.discord_id, match.pk])
        context.update(queries.state_context(
            match, queries.current_player(self.request), state_url))
        return context

    @staticmethod
    def _since(request: HttpRequest) -> int | None:
        """Return the version the viewer last saw, or None when unknown."""
        raw = request.GET.get('since')
        try:
            return int(raw) if raw is not None else None
        except ValueError:
            return None


class MatchWriteView(LoginRequiredMixin, View):
    """Shared gate for the optional web play endpoints."""

    http_method_names = ['post', 'options']
    match: Match

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        self.match = queries.match_for_display(
            int(kwargs['discord_guild_id']), int(kwargs['pk']))
        return super().dispatch(request, *args, **kwargs)

    def options(self, request: HttpRequest, *args: Any,
                **kwargs: Any) -> HttpResponseBase:
        response = super().options(request, *args, **kwargs)
        response['Allow'] = 'POST, OPTIONS'
        return response

    def back(self) -> HttpResponseBase:
        response = redirect('board:match',
                            self.match.guild.discord_id, self.match.pk)
        response.status_code = 303
        return response

    def fail(self, error: Exception) -> HttpResponseBase:
        messages.error(self.request, refusal_text(error))
        return self.back()

    def player(self) -> Player:
        return cast(Player, self.request.user)


class MatchActView(MatchWriteView):
    """Apply one legal move of the caller's seat."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        match = self.match
        player = self.player()
        position = viewer_position(match, player)
        if position is None:
            return self.fail(NotASeat('You hold no seat in this match.'))
        model = render_model(match, player)
        action_id = request.POST.get('action_id', '')
        option = next((item for item in model.actions
                       if item.id == action_id), None)
        if option is None:
            return self.fail(IllegalAction('That move is not legal here.'))
        params: dict[str, Any] = {}
        for param in option.params:
            raw = request.POST.get(param.key)
            values = {str(value): value for value in param.options}
            if raw is None or raw not in values:
                return self.fail(
                    IllegalAction('That move is not legal here.'))
            params[param.key] = values[raw]
        expected = self._version(request)
        try:
            actions.apply_action(match.pk, player, option.id, params, expected,
                                 seat_position=position)
        except (ServiceError, IllegalAction) as error:
            return self.fail(error)
        messages.success(request, _('Move played.'))
        return self.back()

    @staticmethod
    def _version(request: HttpRequest) -> int | None:
        raw = request.POST.get('version')
        try:
            return int(raw) if raw is not None else None
        except ValueError:
            return None


class MatchUndoView(MatchWriteView):
    """Undo the live action, when the policy and the caller allow it."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        try:
            undo.undo_last_action(
                self.match.pk, self.player(),
                force='force' in request.POST,
                reason=request.POST.get('reason', ''))
        except (ServiceError, IllegalAction) as error:
            return self.fail(error)
        messages.success(request, _('Undone. The board follows.'))
        return self.back()


class MatchRewindView(MatchWriteView):
    """Rewind back to an earlier step of the log."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        try:
            target = int(request.POST.get('target_position', ''))
        except (TypeError, ValueError):
            return self.fail(
                UnknownStep('That step is not behind the current position.'))
        try:
            undo.rewind_to(
                self.match.pk, target, self.player(),
                force='force' in request.POST,
                reason=request.POST.get('reason', ''))
        except (ServiceError, IllegalAction) as error:
            return self.fail(error)
        messages.success(request, _('Rewound.'))
        return self.back()


class MatchPingsView(MatchWriteView):
    """Turn the per-turn pings of a match on or off."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        enabled = 'turn_pings' in request.POST
        try:
            matches.set_turn_pings(self.match.pk, self.player(), enabled)
        except ServiceError as error:
            return self.fail(error)
        messages.success(
            request,
            _('Turn pings are now on.') if enabled
            else _('Turn pings are now off.'))
        return self.back()
