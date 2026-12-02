"""Tests for the track primitive."""

import json
from unittest import TestCase

from bgb_engine.primitives.track import Track


class TrackTests(TestCase):
    def test_a_track_advances_and_wraps(self):
        track = Track(slots=('a', 'b', 'c'))
        self.assertEqual(track.position, 0)
        self.assertEqual(track.advance().position, 1)
        wrapped = track.advance(3)
        self.assertEqual(wrapped.position, 0)
        self.assertEqual(wrapped.total, 1)

    def test_a_track_can_stop_at_the_end(self):
        track = Track(slots=('a', 'b')).advance(5, wrap=False)
        self.assertEqual(track.position, 1)
        self.assertEqual(track.total, 0)

    def test_place_and_flip_change_a_copy(self):
        track = Track(slots=('sun', None, None))
        placed = track.place(1, 'x')
        self.assertIsNone(track.at(1))
        self.assertEqual(placed.at(1), 'x')
        flipped = track.flip('sun', 'night')
        self.assertEqual(flipped.token, 'night')
        self.assertEqual(track.token, 'sun')

    def test_clear_empties_every_slot(self):
        track = Track(slots=('a', 'b')).clear()
        self.assertEqual(track.slots, (None, None))

    def test_a_track_round_trips_through_a_dict(self):
        track = Track(slots=('a', None), cursor=1, total=2)
        self.assertEqual(Track.from_dict(track.as_dict()), track)
        json.dumps(track.as_dict())

    def test_an_invalid_cursor_is_refused(self):
        with self.assertRaises(ValueError):
            Track(slots=('a',), cursor=2)
        with self.assertRaises(ValueError):
            Track(slots=('a',)).place(3, 'x')