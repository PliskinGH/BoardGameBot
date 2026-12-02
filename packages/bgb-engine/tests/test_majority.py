"""Tests for the majority helpers."""

from unittest import TestCase

from bgb_engine.primitives.majority import is_strict_leader, leaders, ranked


class MajorityTests(TestCase):
    def test_ranked_orders_by_value_then_position(self):
        self.assertEqual(ranked({0: 2, 1: 3, 2: 3}), [1, 2, 0])

    def test_leaders_returns_every_tied_position(self):
        self.assertEqual(leaders({0: 3, 1: 3, 2: 1}), (0, 1))
        self.assertEqual(leaders({}), ())

    def test_a_strict_leader_is_alone_at_the_top(self):
        self.assertTrue(is_strict_leader({0: 4, 1: 2}, 0))
        self.assertFalse(is_strict_leader({0: 3, 1: 3}, 0))
        self.assertFalse(is_strict_leader({0: 3}, 1))