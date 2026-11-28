"""Handler protocols and reaction values for data-driven games."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from ..base import (Action, ActionOption, Context, LogEntry, Param,
                    PendingSpec, Transition)


@dataclass
class ReactionWindow:
    """One card's reaction being considered for an event."""

    event: str
    game: Any
    ctx: Context
    seat: int
    card: dict[str, Any]
    reaction: dict[str, Any]
    state: dict[str, Any]
    hidden: dict[str, Any]
    private: dict[int, dict[str, Any]]
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class ReactionOutcome:
    """What a reaction changed."""

    log: tuple[LogEntry, ...] = ()
    pending: tuple[PendingSpec, ...] = ()


@runtime_checkable
class ActionHandler(Protocol):
    """A card action that offers parameters and applies them."""

    def options(self, game: Any, ctx: Context, seat: int,
                card: dict[str, Any],
                ability: dict[str, Any]) -> tuple[Param, ...] | None: ...

    def apply(self, game: Any, ctx: Context, action: Action,
              card: dict[str, Any],
              ability: dict[str, Any]) -> Transition: ...


@runtime_checkable
class ReactionHandler(Protocol):
    """A card reaction that may be legal for an event."""

    def legal(self, window: ReactionWindow) -> bool: ...

    def handle(self, window: ReactionWindow) -> ReactionOutcome | None: ...


@runtime_checkable
class PromptHandler(Protocol):
    """A pending choice that offers actions and applies the answer."""

    def options(self, game: Any, ctx: Context, seat: int,
                prompt: Any) -> tuple[ActionOption, ...]: ...

    def apply(self, game: Any, ctx: Context, action: Action, prompt: Any,
              state: dict[str, Any], hidden: dict[str, Any],
              private: dict[int, dict[str, Any]]) -> Transition: ...