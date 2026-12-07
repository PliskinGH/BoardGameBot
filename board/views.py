"""The read-only web display of matches, plus optional web play."""

import json
import logging
from dataclasses import asdict
from typing import Any, cast

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import AccessMixin, LoginRequiredMixin
from django.core.paginator import Paginator
from django.http import (Http404, HttpRequest, HttpResponse, HttpResponseBase)
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.generic import FormView, TemplateView

from bgb_engine.base import IllegalAction
from core.constants import LIST_PAGE_SIZE
from core.models import Player
from games.models import Match, MatchStatus
from games.services import actions, forks, matches, replay, undo
from games.services.bundle_io import (BUNDLE_CONTENT_TYPES, BUNDLE_EXTENSIONS,
                                      bundle_bytes, format_for_name,
                                      read_bundle_bytes)
from games.services.bundles import (BundleError, export_match, import_match,
                                    replay_guild)
from games.services.contexts import definition_for
from games.services.errors import (NotASeat, ReplayUnavailable,
                                   SandboxRulesMismatch, SandboxUnavailable,
                                   ServiceError, UnknownGame, UnknownStep)
from games.services.log import entries as log_entries
from games.services.matches import game_name, match_title
from games.services.messages import game_error_text, refusal_text
from games.services.permissions import is_admin
from games.services.projections import render_model, viewer_position

from . import queries
from .forms import MAX_BUNDLE_UPLOAD_BYTES, ImportBundleForm

logger = logging.getLogger(__name__)


def _superuser(request: HttpRequest) -> bool:
    """Return True for a superuser."""
    return bool(getattr(request.user, 'is_superuser', False))


def _error_detail(error: Exception) -> str:
    """Return exception detail only when DEBUG exposes traces."""
    if settings.DEBUG:
        return f'{type(error).__name__}: {error}'
    return str(_('The game could not render this state.'))


def _sandbox_seat(request: HttpRequest, match: Match) -> int | None:
    """Return a sandbox seat requested by its superuser owner."""
    if not match.is_sandbox or not _superuser(request):
        return None
    raw = request.GET.get('seat') or request.POST.get('seat')
    try:
        position = int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None
    if position is None:
        return None
    player = request.user
    if not isinstance(player, Player):
        return None
    if not match.seats.filter(position=position, player=player).exists():
        return None
    return position


@method_decorator(never_cache, name='dispatch')
class MatchView(AccessMixin, TemplateView):
    """Show a match, publicly when its server allows it."""

    template_name = 'board/match.html'
    match: Match

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        """Let a visitor in only when the server has made it public."""
        self.match = queries.match_for_display(int(kwargs['pk']))
        if self.match.is_replay:
            if _superuser(request):
                return redirect('board:match_replay', pk=self.match.pk)
            raise Http404
        if self.match.is_sandbox and not _superuser(request):
            raise Http404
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
        seat = _sandbox_seat(self.request, match)
        context.update(queries.state_context(
            match, queries.current_player(self.request), state_url, seat))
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
        if self.match.is_replay:
            raise Http404
        if self.match.is_sandbox and not _superuser(request):
            raise Http404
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
        seat = _sandbox_seat(self.request, match)
        context.update(queries.state_context(
            match, queries.current_player(self.request), state_url, seat))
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
        if self.match.is_replay:
            raise Http404
        if self.match.is_sandbox and not _superuser(request):
            raise Http404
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
        seat = _sandbox_seat(request, match)
        if match.is_sandbox and request.POST.get('seat') and seat is None:
            return self.fail(NotASeat('You hold no seat in this match.'))
        position = viewer_position(match, player, seat)
        if position is None:
            return self.fail(NotASeat('You hold no seat in this match.'))
        try:
            model = render_model(match, player, seat)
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

@method_decorator(never_cache, name='dispatch')
class MatchReplayView(AccessMixin, TemplateView):
    """Show a read-only walk through the match's retained history."""

    template_name = 'board/replay.html'
    match: Match

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        self.match = queries.match_for_display(int(kwargs['pk']))
        if self.match.is_replay or self.match.is_sandbox:
            if not _superuser(request):
                raise Http404
        elif (not request.user.is_authenticated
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
        except ReplayUnavailable:
            return render(
                request, 'board/replay_unavailable.html',
                {'match': self.match,
                 'match_title': match_title(self.match, self.match.slug)},
                status=410)

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        match = self.match
        position = _query_position(self.request, match.position)
        state_url = reverse('board:match_replay_state', args=[match.pk])
        context.update(queries.replay_state_context(
            match, queries.current_player(self.request), position, state_url))
        context['public_view'] = not self.request.user.is_authenticated
        return context


@method_decorator(never_cache, name='dispatch')
class MatchReplayStateView(TemplateView):
    """Render one replay position for the replay page."""

    template_name = 'board/_state.html'
    match: Match

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        self.match = queries.match_for_display(int(kwargs['pk']))
        if self.match.is_replay or self.match.is_sandbox:
            if not _superuser(request):
                raise Http404
        elif (not request.user.is_authenticated
              and not queries.public_display(self.match)):
            return HttpResponse(status=403)
        return super().dispatch(request, *args, **kwargs)

    def get(self, request: HttpRequest, *args: Any,
            **kwargs: Any) -> HttpResponse:
        try:
            return super().get(request, *args, **kwargs)
        except UnknownGame:
            return HttpResponse(status=409)
        except ReplayUnavailable:
            return HttpResponse(status=404)

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        match = self.match
        position = _query_position(self.request, match.position)
        state_url = reverse('board:match_replay_state', args=[match.pk])
        context.update(queries.replay_state_context(
            match, queries.current_player(self.request), position, state_url))
        return context


class MatchExportView(LoginRequiredMixin, View):
    """Download a full-information bundle for an authorized operator."""

    http_method_names = ['get', 'options']
    match: Match

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        self.match = queries.match_for_display(int(kwargs['pk']))
        player = queries.current_player(request)
        if self.match.is_replay or self.match.is_sandbox:
            if not _superuser(request):
                return HttpResponse(status=403)
        elif player is None or not is_admin(self.match, player):
            return HttpResponse(status=403)
        return super().dispatch(request, *args, **kwargs)

    def options(self, request: HttpRequest, *args: Any,
                **kwargs: Any) -> HttpResponseBase:
        response = super().options(request, *args, **kwargs)
        response['Allow'] = 'GET, OPTIONS'
        return response

    def get(self, request: HttpRequest, *args: Any,
            **kwargs: Any) -> HttpResponse:
        try:
            selected = format_for_name(request.GET.get('format', 'zip'))
        except BundleError:
            return HttpResponse(status=400)
        payload = bundle_bytes(export_match(self.match), selected)
        response = HttpResponse(payload,
                                content_type=BUNDLE_CONTENT_TYPES[selected])
        response['Content-Disposition'] = (
            f'attachment; filename="bgb-match-{self.match.pk}-'
            f'{self.match.slug}{BUNDLE_EXTENSIONS[selected]}"')
        return response


@method_decorator(never_cache, name='dispatch')
class MatchReplayListView(LoginRequiredMixin, TemplateView):
    """List imported replays for a superuser."""

    template_name = 'board/replays.html'

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        if not _superuser(request):
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        queryset = (Match.objects.filter(is_replay=True)
                    .select_related('guild', 'host')
                    .order_by('-created_at', '-pk'))
        page_obj = Paginator(queryset, LIST_PAGE_SIZE).get_page(
            self.request.GET.get('page'))
        rows = []
        for match in page_obj.object_list:
            name = game_name(match)
            rows.append({
                'match': match,
                'game_name': name,
                'match_title': match_title(match, name),
                'replay_url': reverse('board:match_replay',
                                      args=[match.pk]),
                'debug_url': reverse('board:match_debug', args=[match.pk]),
            })
        context.update(
            rows=rows,
            page_obj=page_obj,
            page_numbers=page_obj.paginator.get_elided_page_range(
                page_obj.number),
            import_url=reverse('board:match_import'),
        )
        return context


@method_decorator(never_cache, name='dispatch')
class MatchImportView(LoginRequiredMixin, FormView):  # type: ignore[type-arg]
    """Upload a match bundle and create a read-only replay."""

    template_name = 'board/import.html'
    form_class = ImportBundleForm
    imported: Match

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        if not _superuser(request):
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        context['max_upload_mb'] = MAX_BUNDLE_UPLOAD_BYTES // (1024 * 1024)
        return context

    def form_valid(self, form: ImportBundleForm) -> HttpResponse:
        upload = form.cleaned_data['bundle']
        try:
            raw = upload.read(MAX_BUNDLE_UPLOAD_BYTES + 1)
        except OSError as error:
            form.add_error(None, str(error))
            return self.form_invalid(form)
        if len(raw) > MAX_BUNDLE_UPLOAD_BYTES:
            form.add_error(
                'bundle',
                _('The bundle is larger than the 128 MiB upload limit.'))
            return self.form_invalid(form)
        player = self.request.user
        if not isinstance(player, Player):
            form.add_error(None, _('Only a board game player can import.'))
            return self.form_invalid(form)
        try:
            bundle = read_bundle_bytes(raw)
            guild = form.cleaned_data['guild'] or replay_guild()
            self.imported = import_match(
                bundle, guild=guild, owner=player,
                link_players=bool(form.cleaned_data['link_players']),
                allow_version_mismatch=bool(
                    form.cleaned_data['allow_version_mismatch']))
        except BundleError as error:
            form.add_error(None, str(error))
            return self.form_invalid(form)
        except ServiceError as error:
            form.add_error(None, refusal_text(error))
            return self.form_invalid(form)
        messages.success(self.request, _('Replay imported.'))
        return super().form_valid(form)

    def get_success_url(self) -> str:
        return reverse('board:match_replay', args=[self.imported.pk])


@method_decorator(never_cache, name='dispatch')
class MatchDebugView(LoginRequiredMixin, TemplateView):
    """Show raw and per-seat state for a superuser."""

    template_name = 'board/debug.html'
    match: Match

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        if not _superuser(request):
            raise Http404
        self.match = queries.match_for_display(int(kwargs['pk']))
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        match = self.match
        chain = replay.current_chain(match)
        events = replay.full_events(match)
        seq = _query_int(self.request, 'seq')
        if seq is not None and seq not in {event.seq for event in events}:
            raise Http404
        position = _query_position(self.request, match.position)
        error = ''
        historical: Any = None
        try:
            historical = (replay.state_after_event(match, seq)
                          if seq is not None
                          else replay.state_at(match, position))
            engine_context = replay.context_for_historical(match, historical)
        except Exception as exception:
            error = _error_detail(exception)
            engine_context = None
        models: dict[str, str] = {}
        if engine_context is not None:
            try:
                definition = definition_for(match)
                viewer_positions = [None] + [
                    seat.position for seat in match.seats.all()]
                for viewer in viewer_positions:
                    key = 'spectator' if viewer is None else str(viewer)
                    try:
                        model = definition.view(engine_context, viewer)
                        models[key] = _json(asdict(model))
                    except Exception as exception:
                        models[key] = _error_detail(exception)
            except Exception as exception:
                error = _error_detail(exception)
        selected_position = historical.position if historical else position
        table = queries.replay_steps(match, chain, selected_position)
        chain_positions = {step.position for step in chain}
        fork_url = ''
        if (seq is None and historical is not None
                and historical.status == MatchStatus.ACTIVE
                and historical.position in chain_positions):
            fork_url = reverse('board:match_fork', args=[match.pk])
        context.update(
            match=match,
            match_title=match_title(match, match.slug),
            chain=chain,
            steps=table,
            events=events,
            selected_seq=seq,
            position=selected_position,
            historical=historical,
            state_json=_json(historical.state) if historical else '',
            hidden_json=_json(historical.hidden_state) if historical else '',
            private_json=_json(historical.private) if historical else '',
            pending_json=_json(historical.pending) if historical else '',
            seats_json=_json(historical.seats) if historical else '',
            models=models,
            error=error,
            export_url=reverse('board:match_export', args=[match.pk]),
            fork_url=fork_url,
            source=match.forked_from,
        )
        return context


class MatchForkView(LoginRequiredMixin, View):
    """Create a writable sandbox from a watched replay position."""

    http_method_names = ['post', 'options']
    match: Match

    def dispatch(self, request: HttpRequest, *args: Any,
                 **kwargs: Any) -> HttpResponseBase:
        if not _superuser(request):
            raise Http404
        self.match = queries.match_for_display(int(kwargs['pk']))
        return super().dispatch(request, *args, **kwargs)

    def options(self, request: HttpRequest, *args: Any,
                **kwargs: Any) -> HttpResponseBase:
        response = super().options(request, *args, **kwargs)
        response['Allow'] = 'POST, OPTIONS'
        return response

    def post(self, request: HttpRequest, *args: Any,
             **kwargs: Any) -> HttpResponseBase:
        try:
            position = int(request.POST.get('position', ''))
        except (TypeError, ValueError):
            messages.error(request, _('Pick a replay position first.'))
            return self._back()
        owner = cast(Player, self.request.user)
        try:
            sandbox = forks.fork_match(
                self.match, position, owner,
                use_installed_rules=('use_installed_rules'
                                     in request.POST))
        except (SandboxUnavailable, SandboxRulesMismatch,
                ServiceError) as error:
            messages.error(request, refusal_text(error))
            return self._back()
        messages.success(request, _('Sandbox created.'))
        return redirect('board:match', sandbox.pk)

    def _back(self) -> HttpResponseBase:
        if self.match.is_replay:
            return redirect('board:match_replay', pk=self.match.pk)
        return redirect('board:match', pk=self.match.pk)


def _query_int(request: HttpRequest, name: str) -> int | None:
    raw = request.GET.get(name)
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        raise Http404


def _query_position(request: HttpRequest, default: int) -> int:
    value = _query_int(request, 'position')
    return default if value is None else value


def _json(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)
