"""Named handlers and event dispatch without game-specific rules."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar, overload

T = TypeVar('T')


@dataclass(frozen=True)
class HandlerEntry(Generic[T]):
    """One registered handler and the events it handles."""

    handler: T
    events: frozenset[str] = frozenset()


class HandlerRegistry(Generic[T]):
    """A named registry of handlers, optionally grouped by event."""

    def __init__(self, label: str = 'handler') -> None:
        self._label = label
        self._entries: dict[str, HandlerEntry[T]] = {}
        self._events: dict[str, list[str]] = {}

    @overload
    def register(self, name: str, handler: None = None, *,
                 events: Iterable[str] = ()) -> Callable[[T], T]: ...

    @overload
    def register(self, name: str, handler: T, *,
                 events: Iterable[str] = ()) -> T: ...

    def register(self, name: str, handler: T | None = None, *,
                 events: Iterable[str] = ()
                 ) -> T | Callable[[T], T]:
        """Register ``handler`` under ``name``, or return a decorator."""
        if handler is None:
            return lambda value: self.register(
                name, value, events=events)
        if not name:
            raise ValueError(f'A {self._label} needs a name.')
        if name in self._entries:
            raise ValueError(f'Duplicate {self._label} {name!r}.')
        event_names = frozenset(events)
        self._entries[name] = HandlerEntry(handler, event_names)
        for event in event_names:
            self._events.setdefault(event, []).append(name)
        return handler

    def get(self, name: str) -> T:
        """Return the handler named ``name``."""
        try:
            return self._entries[name].handler
        except KeyError:
            raise KeyError(f'Unknown {self._label} {name!r}.') from None

    def for_event(self, event: str) -> tuple[T, ...]:
        """Return the handlers registered for ``event`` in registration order."""
        return tuple(self._entries[name].handler
                     for name in self._events.get(event, ()))

    def names(self) -> tuple[str, ...]:
        """Return the registered names in registration order."""
        return tuple(self._entries)

    def __contains__(self, name: object) -> bool:
        return name in self._entries


class EventDispatcher(Generic[T]):
    """Dispatch an event to every handler registered for it."""

    def __init__(self, registry: HandlerRegistry[T]) -> None:
        self._registry = registry

    def handlers(self, event: str) -> tuple[T, ...]:
        """Return the handlers for ``event``."""
        return self._registry.for_event(event)

    def dispatch(self, event: str, method: str = 'handle',
                 *args: Any, **kwargs: Any) -> tuple[Any, ...]:
        """Call ``method`` on each handler registered for ``event``."""
        return tuple(getattr(handler, method)(*args, **kwargs)
                     for handler in self.handlers(event))
