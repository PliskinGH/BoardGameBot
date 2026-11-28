"""Load a JSON data pack described by a ``rules.json`` manifest."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, overload

from ..primitives.handlers import HandlerRegistry
from .constants import DEFAULT_CARD_KEY
from .protocols import ActionHandler, ReactionHandler

SCHEMA_VERSION = 1
MANIFEST = 'rules.json'
SCHEMA_VERSION_KEY = 'schema_version'
PLAYERS_KEY = 'players'
DECKS_KEY = 'decks'
ABILITIES_KEY = 'abilities'
BOARD_KEY = 'board'
SCORING_KEY = 'scoring'
CONFIG_KEY = 'config'
PHASES_KEY = 'phases'
INITIAL_PHASE_KEY = 'initial_phase'
FILE_KEY = 'file'
KEY_KEY = 'key'
PRIVATE_KEY = 'private'
LIMIT_KEY = 'limit'
MIN_KEY = 'min'
MAX_KEY = 'max'
DEFAULT_KEY = DEFAULT_CARD_KEY


@dataclass(frozen=True)
class DeckSpec:
    """One deck declared in the manifest."""

    file: str
    key: str = DEFAULT_KEY
    private: str | None = None
    limit: int | None = None


@dataclass(frozen=True)
class RulesPack:
    """A loaded data pack: phases, decks, abilities, board and scoring."""

    data_dir: Path
    phases: tuple[str, ...]
    initial_phase: str
    min_players: int
    max_players: int
    decks: dict[str, DeckSpec]
    abilities: dict[str, str]
    board: dict[str, Any]
    scoring: dict[str, Any]
    config: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, data_dir: Path) -> 'RulesPack':
        manifest = json.loads(
            (data_dir / MANIFEST).read_text(encoding='utf-8'))
        if manifest.get(SCHEMA_VERSION_KEY) != SCHEMA_VERSION:
            raise ValueError(
                f'{data_dir / MANIFEST} needs schema version '
                f'{SCHEMA_VERSION}.')
        players = manifest.get(PLAYERS_KEY, {})
        decks = {
            name: DeckSpec(file=spec.get(FILE_KEY, ''),
                           key=spec.get(KEY_KEY, DEFAULT_KEY),
                           private=spec.get(PRIVATE_KEY),
                           limit=spec.get(LIMIT_KEY))
            for name, spec in manifest.get(DECKS_KEY, {}).items()}
        return cls(
            data_dir=data_dir,
            phases=tuple(manifest.get(PHASES_KEY, ())),
            initial_phase=str(manifest.get(INITIAL_PHASE_KEY, '')),
            min_players=int(players.get(MIN_KEY, 2)),
            max_players=int(players.get(MAX_KEY, 4)),
            decks=decks,
            abilities=dict(manifest.get(ABILITIES_KEY, {})),
            board=dict(manifest.get(BOARD_KEY, {})),
            scoring=dict(manifest.get(SCORING_KEY, {})),
            config=dict(manifest.get(CONFIG_KEY, {})))

    def read(self, name: str) -> Any:
        return json.loads((self.data_dir / name).read_text(encoding='utf-8'))

    @overload
    def cards(self, deck: str) -> list[dict[str, Any]]: ...

    @overload
    def cards(self, deck: str,
              convert: Callable[[dict[str, Any]], Any]) -> list[Any]: ...

    def cards(self, deck: str,
              convert: Callable[[dict[str, Any]], Any] | None = None
              ) -> list[Any]:
        spec = self.decks[deck]
        rows = list(self.read(spec.file).get(spec.key, []))
        if convert is None:
            return rows
        return [convert(row) for row in rows]

    def deck_spec(self, name: str) -> DeckSpec:
        return self.decks[name]

    def ability_defs(self, kind: str) -> dict[str, dict[str, Any]]:
        return dict(self.read(self.abilities[kind]))

    def board_file(self, players: int) -> Path:
        return self.data_dir / str(self.board[FILE_KEY]).format(players=players)


def validate_handlers(pack: RulesPack,
                      action_handlers: HandlerRegistry[ActionHandler],
                      reaction_handlers: HandlerRegistry[ReactionHandler]
                      ) -> None:
    """Reject ability data that references an unregistered handler."""
    for kind, registry in (('actions', action_handlers),
                           ('reactions', reaction_handlers)):
        for name, definition in pack.ability_defs(kind).items():
            handler = definition.get('handler')
            if handler not in registry:
                raise ValueError(
                    f'{kind[:-1]} {name!r} uses unknown handler {handler!r}.')