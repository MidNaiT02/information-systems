"""Timezone helpers preserve UTC instants and hotel-local calendar dates."""
import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
import timeutil


class TimeUtilTests(unittest.TestCase):
    def test_now_utc_is_aware_utc(self):
        value = timeutil.now_utc()
        self.assertIsNotNone(value.tzinfo)
        self.assertEqual(value.utcoffset().total_seconds(), 0)

    def test_to_hotel_preserves_instant(self):
        utc = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
        hotel = timeutil.to_hotel(utc)
        self.assertEqual(hotel.tzinfo, timeutil.HOTEL_TIMEZONE)
        self.assertEqual(hotel.hour, 17)
        self.assertEqual(hotel.astimezone(timezone.utc), utc)

    def test_naive_legacy_time_is_interpreted_as_hotel_wall_clock(self):
        legacy = datetime(2026, 12, 2, 17, 0)
        converted = timeutil.to_hotel(legacy)
        self.assertEqual(converted.hour, 17)
        self.assertEqual(converted.utcoffset().total_seconds(), 5 * 3600)

    def test_utc_iso_is_explicitly_utc(self):
        value = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(timeutil.utc_iso(value).endswith("Z"))
