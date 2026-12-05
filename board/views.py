"""The read-only web display of matches, plus optional web play."""

import logging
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
from core.models import Player
from games.models import Match, MatchStatus
from games.services import actions, matches, undo
from games.services.errors import (NotASeat, ServiceError, UnknownGame,
                                   UnknownStep)
from games.services.log import entries as log_entries
from games.services.matches import match_title
from games.services.messages import game_error_text, refusal_text
from games.services.projections import render_model, viewer_position

from . import queries

logger = logging.getLogger(__name__)


@method_decorator(never_cache, name='dispatch')
class MatchView(AccessMixin, TemplateView):
    """Show a match, publicly when its server allows it."""

    template_name = 'board/match.html'
    match: Match

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        """Let a visitor in only when the server has made it public."""
        self.match = queries.match_for_display(int(kwargs['pk']))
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
        state_url = reverse('board:match_state', args=[match.pk])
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
        self.match = queries.match_for_display(int(kwargs['pk']))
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
        state_url = reverse('board:match_state', args=[match.pk])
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
        self.match = queries.match_for_display(int(kwargs['pk']))
        return super().dispatch(request, *args, **kwargs)

    def options(self, request: HttpRequest, *args: Any,
                **kwargs: Any) -> HttpResponseBase:
        response = super().options(request, *args, **kwargs)
        response['Allow'] = 'POST, OPTIONS'
        return response

    def back(self) -> HttpResponseBase:
        response = redirect('board:match', self.match.pk)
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
        try:
            model = render_model(match, player)
        except UnknownGame as error:
            return self.fail(error)
        except Exception as error:
            logger.exception('Match %s could not render for an action',
                             match.pk)
            messages.error(request, game_error_text(error))
            return self.back()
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
            match = actions.apply_action(
                match.pk, player, option.id, params, expected,
                seat_position=position)
        except (ServiceError, IllegalAction) as error:
            return self.fail(error)
        except Exception as error:
            logger.exception('Match %s failed to apply an action', match.pk)
            messages.error(request, game_error_text(error))
            return self.back()
        if getattr(match, 'was_defer', False):
            messages.success(request, _('Waiting for a response.'))
        elif getattr(match, 'was_skip', False):
            messages.success(request, _('Skipped.'))
        else:
            lines = log_entries(match, limit=1)
            text = ' '.join(str(line['text']) for line in lines)
            messages.success(request, text or _('Move played.'))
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


class MatchRedoView(MatchWriteView):
    """Redo the newest applied undo."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        try:
            undo.redo_last_action(
                self.match.pk, self.player(),
                force='force' in request.POST,
                reason=request.POST.get('reason', ''))
        except (ServiceError, IllegalAction) as error:
            return self.fail(error)
        messages.success(request, _('Redone. The board follows.'))
        return self.back()


class MatchRewindView(MatchWriteView):
    """Move the live position backward or forward in the history."""

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        try:
            target = int(request.POST.get('target_position', ''))
        except (TypeError, ValueError):
            return self.fail(
                UnknownStep('That step is not on the match history.'))
        current = self.match.position
        try:
            undo.go_to_position(
                self.match.pk, target, self.player(),
                force='force' in request.POST,
                reason=request.POST.get('reason', ''))
        except (ServiceError, IllegalAction) as error:
            return self.fail(error)
        if target == current:
            messages.success(request, _('Already there.'))
        elif target < current:
            messages.success(request, _('Rewound.'))
        else:
            messages.success(request, _('Redone.'))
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
