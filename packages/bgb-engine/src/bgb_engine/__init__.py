"""BoardGameBot Engine contracts, primitives and reference games."""

from .base import (Action, ActionOption, CardView, CellView, Context,
                   CounterView, GameDefinition, GraphEdgeView, GraphNodeView,
                   GraphView, GridEdgeView, GridView, IllegalAction, LogEntry,
                   LogEntryView, OutboxItem, Param, PendingRef, PendingSpec,
                   PendingView, RenderModel, SeatRef, SeatView, Setup,
                   TokenView, Transition, UpgradableRules, ZoneView)
from .framework import (ActionHandler, AbstractGame, DeckManager, DeckSpec,
                        FlowController, PromptHandler, PromptManager,
                        ReactionEngine, ReactionHandler, ReactionOutcome,
                        ReactionWindow, RulesPack, ViewBuilder,
                        validate_handlers)
from .primitives.counters import Counters
from .primitives.graph import BoardGraph
from .primitives.grid import BoardGrid
from .primitives.handlers import EventDispatcher, HandlerRegistry
from .primitives.majority import is_strict_leader, leaders, ranked
from .primitives.pending import for_seat, is_legal
from .primitives.phases import PhaseMachine
from .primitives.projection import hand_view
from .primitives.rng import rng_for
from .primitives.track import Track
from .primitives.turn import TurnOrder
from .primitives.zones import Card, extract, find, shuffled, take

__version__ = '0.2.1'

__all__ = [
    'Action',
    'ActionHandler',
    'ActionOption',
    'AbstractGame',
    'BoardGraph',
    'BoardGrid',
    'Card',
    'CardView',
    'CellView',
    'Context',
    'CounterView',
    'Counters',
    'DeckManager',
    'DeckSpec',
    'EventDispatcher',
    'FlowController',
    'GameDefinition',
    'GraphEdgeView',
    'GraphNodeView',
    'GraphView',
    'GridEdgeView',
    'GridView',
    'HandlerRegistry',
    'IllegalAction',
    'LogEntry',
    'LogEntryView',
    'OutboxItem',
    'Param',
    'PendingRef',
    'PendingSpec',
    'PendingView',
    'PhaseMachine',
    'PromptHandler',
    'PromptManager',
    'ReactionEngine',
    'ReactionHandler',
    'ReactionOutcome',
    'ReactionWindow',
    'RenderModel',
    'RulesPack',
    'SeatRef',
    'SeatView',
    'Setup',
    'TokenView',
    'Track',
    'Transition',
    'TurnOrder',
    'UpgradableRules',
    'ViewBuilder',
    'ZoneView',
    'extract',
    'find',
    'for_seat',
    'hand_view',
    'is_legal',
    'is_strict_leader',
    'leaders',
    'ranked',
    'rng_for',
    'shuffled',
    'take',
    'validate_handlers',
]
