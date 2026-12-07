"""Read a match's retained history without changing the live rows."""

from dataclasses import dataclass
from typing import Any

from bgb_engine.base import Context, PendingRef, RenderModel, SeatRef
from games.models import Action, ActionSnapshot, Match, MatchStatus, Seat

from .contexts import (context_from_values, definition_for,
                       pending_refs_from_data)
from .errors import ReplayUnavailable
from .log import entries_for_actions


@dataclass(frozen=True)
class ReplayStep:
    """One position on the current live chain."""

    position: int
    action_seq: int | None


@dataclass(frozen=True)
class ReplayEvent:
    """One action-log row, in write order."""

    seq: int
    action: Action


@dataclass(frozen=True)
class HistoricalState:
    """The persisted state at one historical position."""

    state: dict[str, Any]
    hidden_state: dict[str, Any]
    private: dict[int, dict[str, Any]]
    pending: list[dict[str, Any]]
    active_position: int | None
    phase: str
    status: str
    finished_at: str | None
    position: int
    rules_version: int
    seats: dict[int, dict[str, Any]]


def _seat_metadata(seats: list[Seat]) -> dict[int, dict[str, Any]]:
    return {seat.position: {'role': seat.role,
                            'display_name': seat.display_name,
                            'eliminated': seat.eliminated}
            for seat in seats}


def _int_private(values: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(position): dict(state)
            for position, state in values.items()
            if isinstance(state, dict)}


def _historical(data: dict[str, Any], match: Match) -> HistoricalState:
    raw_private = data.get('private') or {}
    private = _int_private(raw_private) if isinstance(raw_private, dict) else {}
    raw_seats = data.get('seats') or {}
    seats = ({int(position): dict(values)
              for position, values in raw_seats.items()
              if isinstance(values, dict)}
             if isinstance(raw_seats, dict) else {})
    pending = [dict(entry) for entry in (data.get('pending') or [])
               if isinstance(entry, dict)]
    active = data.get('active_position')
    rules = data.get('rules_version', match.rules_version)
    position = data.get('position')
    return HistoricalState(
        state=dict(data.get('state') or {}),
        hidden_state=dict(data.get('hidden_state') or {}),
        private=private,
        pending=pending,
        active_position=int(active) if isinstance(active, int) else None,
        phase=str(data.get('phase', match.phase)),
        status=str(data.get('status', match.status)),
        finished_at=(str(data['finished_at'])
                     if data.get('finished_at') else None),
        position=int(position) if isinstance(position, int) else 0,
        rules_version=int(rules) if isinstance(rules, int)
        else match.rules_version,
        seats=seats,
    )


def _live(match: Match) -> HistoricalState:
    seats = list(match.seats.select_related('player').order_by('position'))
    pending = list(match.pending_choices.filter(resolved_at__isnull=True)
                   .select_related('seat').order_by('pk'))
    return HistoricalState(
        state=dict(match.state),
        hidden_state=dict(match.hidden_state),
        private={seat.position: dict(seat.private_state) for seat in seats},
        pending=[{'seat': choice.seat.position, 'kind': choice.kind,
                  'label': choice.label, 'options': choice.options,
                  'context': choice.context} for choice in pending],
        active_position=(match.active_seat.position
                         if match.active_seat else None),
        phase=match.phase,
        status=str(match.status),
        finished_at=(match.finished_at.isoformat()
                     if match.finished_at else None),
        position=match.position,
        rules_version=match.rules_version,
        seats=_seat_metadata(seats),
    )


def state_at(match: Match, position: int) -> HistoricalState:
    """Return the state at ``position``, or the live state for the cursor."""
    if position == match.position:
        return _live(match)
    snapshot = (ActionSnapshot.objects
                .filter(action__match=match, data__position=position)
                .order_by('-action__seq').first())
    if snapshot is None or not isinstance(snapshot.data, dict):
        raise ReplayUnavailable(
            f'Position {position} is no longer retained.')
    return _historical(snapshot.data, match)


def state_before_event(match: Match, seq: int) -> HistoricalState:
    """Return the state captured immediately before action ``seq``."""
    snapshot = (ActionSnapshot.objects
                .filter(action__match=match, action__seq=seq).first())
    if snapshot is None or not isinstance(snapshot.data, dict):
        raise ReplayUnavailable(f'Action {seq} has no retained snapshot.')
    return _historical(snapshot.data, match)


def state_after_event(match: Match, seq: int) -> HistoricalState:
    """Return the state after action ``seq``, including later skips."""
    following = (ActionSnapshot.objects
                 .filter(action__match=match, action__seq__gt=seq)
                 .order_by('action__seq').first())
    if following is None or not isinstance(following.data, dict):
        return _live(match)
    return _historical(following.data, match)


def current_chain(match: Match) -> list[ReplayStep]:
    """Return the current live positions, oldest first, without redo future."""
    previous = {
        int(seq): int(position)
        for seq, position in (ActionSnapshot.objects
                              .filter(action__match=match)
                              .values_list('action__seq', 'data__position'))
        if isinstance(position, int)
    }
    positions: list[int] = [match.position]
    seen = {match.position}
    position = match.position
    while position > 0:
        prior = previous.get(position)
        if prior is None or prior in seen:
            break
        positions.append(prior)
        seen.add(prior)
        position = prior
    positions.reverse()
    actions = set(Action.objects.filter(
        match=match, seq__in=[step for step in positions if step > 0])
        .values_list('seq', flat=True))
    return [ReplayStep(position=step,
                       action_seq=(step if step in actions else None))
            for step in positions]


def oldest_position(match: Match) -> int:
    """Return the oldest position the current chain can reach."""
    return current_chain(match)[0].position


def history_complete(match: Match) -> bool:
    """Return whether the current chain reaches the setup state."""
    return oldest_position(match) == 0


def full_events(match: Match) -> list[ReplayEvent]:
    """Return every action row in write order, including undo and redo."""
    return [ReplayEvent(seq=action.seq, action=action)
            for action in match.actions.select_related('actor')
            .order_by('seq')]


def _seat_refs(match: Match,
               historical: HistoricalState) -> tuple[SeatRef, ...]:
    rows = list(match.seats.select_related('player').order_by('position'))
    references: list[SeatRef] = []
    for row in rows:
        metadata = historical.seats.get(row.position, {})
        role = str(metadata.get('role', row.role))
        display = str(metadata.get('display_name', row.display_name))
        player_name = row.player.display_name if row.player else ''
        references.append(SeatRef(
            position=row.position, role=role, player_id=row.player_id,
            name=display or player_name))
    return tuple(references)


def context_for_historical(match: Match,
                           historical: HistoricalState) -> Context:
    """Return the engine context for one historical state."""
    seats = _seat_refs(match, historical)
    positions = [seat.position for seat in seats]
    private = {seat: dict(historical.private.get(seat, {}))
               for seat in positions}
    active = (historical.active_position
              if historical.active_position in positions else None)
    pending = pending_refs_from_data(historical.pending)
    return context_from_values(
        slug=match.slug, seed=match.seed, options=match.options,
        state=historical.state, hidden=historical.hidden_state,
        private=private, seats=seats, phase=historical.phase,
        active=active, pending=pending)


def context_at(match: Match, position: int) -> Context:
    """Return the engine context for one historical position."""
    return context_for_historical(match, state_at(match, position))


def render_model_at(match: Match, position: int,
                    viewer_position: int | None) -> RenderModel:
    """Render the state at ``position`` for one viewer."""
    return definition_for(match).view(context_at(match, position),
                                      viewer_position)


def summary_at(match: Match, position: int,
               viewer_position: int | None) -> dict[str, Any]:
    """Return the historical summary for one viewer."""
    return definition_for(match).summary(context_at(match, position),
                                         viewer_position)


def log_at(match: Match, position: int) -> list[dict[str, Any]]:
    """Return the log lines that lead to ``position`` on the live chain."""
    steps = current_chain(match)
    if position not in [step.position for step in steps]:
        raise ReplayUnavailable(
            f'Position {position} is not on the current chain.')
    seqs = [step.action_seq for step in steps
            if step.position <= position and step.action_seq is not None]
    actions = (Action.objects.filter(match=match, seq__in=seqs)
               .select_related('actor').order_by('seq'))
    return entries_for_actions(actions)


def is_active_position(historical: HistoricalState) -> bool:
    """Return whether a historical state can be continued."""
    return historical.status == MatchStatus.ACTIVE
