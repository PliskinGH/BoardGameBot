"""Undo the action the match is standing on, redo, or move the cursor."""

from typing import Any

from django.db import transaction

from core.models import Player
from games.constants import MAX_REWIND
from games.models import Action, ActionSnapshot, Match, Seat, UndoPolicy
from . import notifier

from .errors import (NothingToRedo, NothingToUndo, NotYourAction,
                     RedoTooLong, ReplayReadOnly, RewindTooLong, StaleMatch,
                     UndoForbidden, UnknownStep)
from .outbox import enqueue, supersede
from .permissions import require_host
from .snapshots import capture, restore

AUDIT_REASON_LIMIT = 200


def _lock(match_id: int, expected_version: int | None) -> Match:
    match = Match.objects.select_for_update().get(pk=match_id)
    if match.is_replay:
        raise ReplayReadOnly('This is a read-only replay.')
    if expected_version is not None and expected_version != match.version:
        raise StaleMatch(f'The table moved to version {match.version}.')
    return match


def _seats(match: Match) -> tuple[list[Seat], dict[int, Seat]]:
    rows = list(match.seats.select_related('player').order_by('position'))
    return rows, {seat.position: seat for seat in rows}


def _live_action(match: Match) -> Action:
    """Return the row Undo should reverse.

    A latest undo row is a step already taken, so skip it and step back again;
    a latest redo row is undone directly.
    """
    if match.version == 0:
        raise NothingToUndo('There is nothing to undo.')
    latest = (Action.objects.select_related('snapshot')
              .filter(match=match, seq__lte=match.version)
              .order_by('-seq').first())
    if latest is None:
        raise NothingToUndo('There is nothing to undo.')
    if latest.type == 'undo':
        if match.position == 0:
            raise NothingToUndo('There is nothing to undo.')
        action = (Action.objects.select_related('snapshot')
                  .filter(match=match, seq=match.position).first())
    else:
        action = latest
    if action is None or not hasattr(action, 'snapshot'):
        raise NothingToUndo('That action cannot be reversed.')
    return action


def _plain_seq(match: Match) -> int:
    """Return the newest game-action sequence, ignoring undo/redo rows."""
    latest = (match.actions.exclude(type__in=('undo', 'redo'))
              .order_by('-seq').values_list('seq', flat=True).first())
    return latest or 0


def _redo_stack(match: Match) -> list[Action]:
    """Return the applied undo rows, oldest first."""
    rows = (match.actions.filter(seq__gt=_plain_seq(match))
            .select_related('snapshot').order_by('seq'))
    stack: list[Action] = []
    for row in rows:
        if row.type == 'undo':
            stack.append(row)
        elif row.type == 'redo' and stack:
            stack.pop()
    return stack


def redo_positions(match: Match) -> list[int]:
    """Return the positions the redo stack would restore, nearest first."""
    positions: list[int] = []
    for entry in reversed(_redo_stack(match)):
        if not hasattr(entry, 'snapshot'):
            break
        position = entry.snapshot.data.get('position')
        if not isinstance(position, int):
            break
        positions.append(position)
    return positions


def next_redo_position(match: Match) -> int | None:
    """Return the position the next redo restores, or None."""
    positions = redo_positions(match)
    return positions[0] if positions else None


def _check(match: Match, action: Action, actor: Player,
           force: bool) -> None:
    if not force and action.actor_id != actor.pk:
        raise NotYourAction('That action belongs to another player.')
    if action.type == 'rules_upgrade':
        raise UndoForbidden('upgrade')
    if force or match.undo_policy == UndoPolicy.ALL:
        return
    if action.revealed:
        raise UndoForbidden('revealed')
    if action.random:
        raise UndoForbidden('random')


def _audit(force: bool, reason: str) -> dict[str, Any] | None:
    """Return the audit recorded on a forced undo, or None."""
    if not force:
        return None
    return {'forced': True, 'reason': reason.strip()[:AUDIT_REASON_LIMIT]}


def _undo_payload(action: Action) -> dict[str, Any]:
    if action.type == 'redo':
        return {'undoes': action.seq,
                'redo': action.payload.get('action',
                                           action.snapshot.data.get('position'))}
    return {'undoes': action.seq}


def _redo_payload(action: Action) -> dict[str, Any]:
    return {'redoes': action.seq,
            'action': action.snapshot.data.get('position')}


def _step(match: Match, seats: dict[int, Seat], rows: list[Seat],
          action: Action, actor: Player,
          audit: dict[str, Any] | None = None, *,
          kind: str = 'undo',
          payload: dict[str, Any] | None = None) -> Action:
    """Restore one action's snapshot and append the new log row."""
    before = capture(match, rows)
    restore(match, seats, action.snapshot.data)
    match.version += 1
    match.save()
    record = Action.objects.create(
        match=match, seq=match.version, actor=actor, type=kind,
        payload=payload if payload is not None else {'undoes': action.seq},
        result=audit or {})
    ActionSnapshot.objects.create(action=record, data=before)
    return record


def _publish(match: Match) -> None:
    if not match.is_sandbox:
        supersede(match)
        enqueue(match)
    version = match.version
    transaction.on_commit(lambda: notifier.game_changed(match.pk, version))


def _rewind_locked(match: Match, target_position: int, actor: Player, *,
                   force: bool, limit: int, reason: str) -> None:
    if target_position >= match.position:
        raise UnknownStep('That step is not behind the current position.')

    plan: list[Action] = []
    position = match.position
    while position > target_position:
        action = (Action.objects.select_related('snapshot')
                  .filter(match=match, seq=position).first())
        if action is None or not hasattr(action, 'snapshot'):
            raise UnknownStep('That step is not in the log.')
        _check(match, action, actor, force)
        plan.append(action)
        position = action.snapshot.data['position']
        if len(plan) > limit:
            raise RewindTooLong(f'Rewinding more than {limit} steps is refused.')
    if position != target_position:
        raise UnknownStep('That step is not in the log.')

    rows, seats = _seats(match)
    for action in plan:
        _step(match, seats, rows, action, actor, _audit(force, reason),
              payload=_undo_payload(action))


def _redo_locked(match: Match, target_position: int, actor: Player, *,
                 force: bool, limit: int, reason: str) -> None:
    if target_position <= match.position:
        raise UnknownStep('That step is not ahead of the current position.')

    plan: list[Action] = []
    position = match.position
    for entry in reversed(_redo_stack(match)):
        if not hasattr(entry, 'snapshot'):
            raise NothingToRedo('That action cannot be redone.')
        next_position = entry.snapshot.data.get('position')
        if not isinstance(next_position, int):
            raise NothingToRedo('That action cannot be redone.')
        if next_position > target_position:
            raise UnknownStep('That step is not on the match history.')
        plan.append(entry)
        position = next_position
        if len(plan) > limit:
            raise RedoTooLong(f'Redoing more than {limit} steps is refused.')
        if position == target_position:
            break
    else:
        raise UnknownStep('That step is not on the match history.')
    if position != target_position:
        raise UnknownStep('That step is not on the match history.')

    for entry in plan:
        _check(match, entry, actor, force)

    rows, seats = _seats(match)
    for entry in plan:
        _step(match, seats, rows, entry, actor, _audit(force, reason),
              kind='redo', payload=_redo_payload(entry))


@transaction.atomic
def undo_last_action(match_id: int, actor: Player,
                     expected_version: int | None = None, *,
                     force: bool = False, reason: str = '') -> Match:
    """Undo the live action, restoring the state it replaced."""
    match = _lock(match_id, expected_version)
    if force:
        require_host(match, actor)
    action = _live_action(match)
    _check(match, action, actor, force)
    rows, seats = _seats(match)
    _step(match, seats, rows, action, actor, _audit(force, reason),
          payload=_undo_payload(action))
    _publish(match)
    return match


@transaction.atomic
def rewind_to(match_id: int, target_position: int, actor: Player,
              expected_version: int | None = None, *, force: bool = False,
              limit: int = MAX_REWIND, reason: str = '') -> Match:
    """Undo back to the state after ``target_position``; 0 is the setup."""
    match = _lock(match_id, expected_version)
    if force:
        require_host(match, actor)
    _rewind_locked(match, target_position, actor, force=force, limit=limit,
                   reason=reason)
    _publish(match)
    return match


@transaction.atomic
def redo_to(match_id: int, target_position: int, actor: Player,
            expected_version: int | None = None, *, force: bool = False,
            limit: int = MAX_REWIND, reason: str = '') -> Match:
    """Redo forward to ``target_position``, reversing undo rows in order."""
    match = _lock(match_id, expected_version)
    if force:
        require_host(match, actor)
    _redo_locked(match, target_position, actor, force=force, limit=limit,
                 reason=reason)
    _publish(match)
    return match


@transaction.atomic
def redo_last_action(match_id: int, actor: Player,
                     expected_version: int | None = None, *,
                     force: bool = False, limit: int = MAX_REWIND,
                     reason: str = '') -> Match:
    """Redo the newest applied undo row."""
    match = _lock(match_id, expected_version)
    if force:
        require_host(match, actor)
    target_position = next_redo_position(match)
    if target_position is None:
        raise NothingToRedo('There is nothing to redo.')
    _redo_locked(match, target_position, actor, force=force, limit=limit,
                 reason=reason)
    _publish(match)
    return match


@transaction.atomic
def go_to_position(match_id: int, target_position: int, actor: Player,
                   expected_version: int | None = None, *, force: bool = False,
                   limit: int = MAX_REWIND, reason: str = '') -> Match:
    """Move the live position backward or forward in one write."""
    match = _lock(match_id, expected_version)
    if force:
        require_host(match, actor)
    if target_position == match.position:
        return match
    if target_position < match.position:
        _rewind_locked(match, target_position, actor, force=force, limit=limit,
                       reason=reason)
    else:
        _redo_locked(match, target_position, actor, force=force, limit=limit,
                     reason=reason)
    _publish(match)
    return match
