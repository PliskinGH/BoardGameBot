"""Data-driven game framework: services a game composes instead of rewriting."""

from .deck import DeckManager
from .flow import FlowController
from .game import AbstractGame
from .pack import DeckSpec, RulesPack, validate_handlers
from .prompts import PromptManager
from .protocols import (ActionHandler, PromptHandler, ReactionHandler,
                        ReactionOutcome, ReactionWindow)
from .reactions import ReactionEngine
from .view import ViewBuilder

__all__ = [
    'ActionHandler',
    'AbstractGame',
    'DeckManager',
    'DeckSpec',
    'FlowController',
    'PromptHandler',
    'PromptManager',
    'ReactionEngine',
    'ReactionHandler',
    'ReactionOutcome',
    'ReactionWindow',
    'RulesPack',
    'ViewBuilder',
    'validate_handlers',
]