"""Regression coverage for Palace message footer timestamps."""

import unittest
from datetime import datetime, timedelta, timezone

from palace_gui import format_message_timestamp, format_time_only

class MessageTimestampTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 24, 21, 30)

    def check_timestamp(self, raw, expected, *, now=None):
        self.assertEqual(
            format_message_timestamp(
                raw,
                now=self.now if now is None else now,
            ),
            expected,
        )

    def test_today_time_only(self):
        self.check_timestamp(
            "2026-12-24T19:27:00",
            "7:27 PM",
        )

    def test_yesterday(self):
        self.check_timestamp(
            "2026-12-23T20:59:00",
            "Yesterday · 8:59 PM",
        )

    def test_older_same_year(self):
        self.check_timestamp(
            "2026-12-21T20:59:00",
            "Dec 21 · 8:59 PM",
        )

    def test_older_different_year(self):
        self.check_timestamp(
            "2025-12-23T20:59:00",
            "Dec 23, 2025 · 8:59 PM",
        )

    def test_single_digit_day_without_leading_zero(self):
        self.check_timestamp(
            "2026-02-03T09:05:00",
            "Feb 3 · 9:05 AM",
        )

    def test_yesterday_across_year_boundary(self):
        self.check_timestamp(
            "2025-12-31T23:59:59",
            "Yesterday · 11:59 PM",
            now=datetime(2026, 1, 1, 0, 1),
        )

    def test_midnight_calendar_boundary(self):
        self.check_timestamp(
            "2026-12-23T23:59:59.999999",
            "Yesterday · 11:59 PM",
            now=datetime(2026, 12, 24, 0, 0),
        )

    def test_yesterday_is_not_an_elapsed_24_hour_window(self):
        self.check_timestamp(
            "2026-12-23T00:01:00",
            "Yesterday · 12:01 AM",
            now=datetime(2026, 12, 24, 23, 59),
        )

    def test_midnight(self):
        self.check_timestamp(
            "2026-12-24T00:00:00",
            "12:00 AM",
        )

    def test_noon(self):
        self.check_timestamp(
            "2026-12-24T12:00:00",
            "12:00 PM",
        )

    def test_fractional_seconds(self):
        self.check_timestamp(
            "2026-12-24T19:27:05.123456",
            "7:27 PM",
        )

    def test_utc_timestamp(self):
        self.check_timestamp(
            "2026-12-24T19:27:05Z",
            "7:27 PM",
            now=datetime(2026, 12, 24, 21, 30, tzinfo=timezone.utc),
        )

    def test_timezone_conversion_changes_calendar_day(self):
        local_zone = timezone(timedelta(hours=-5))
        self.check_timestamp(
            "2026-12-24T02:15:00.123456+00:00",
            "Yesterday · 9:15 PM",
            now=datetime(2026, 12, 24, 10, 0, tzinfo=local_zone),
        )

    def test_positive_offset_converts_to_previous_day(self):
        self.check_timestamp(
            "2026-12-24T01:30:00+10:00",
            "Yesterday · 3:30 PM",
            now=datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc),
        )

    def test_leap_day(self):
        self.check_timestamp(
            "2024-02-29T20:59:00",
            "Yesterday · 8:59 PM",
            now=datetime(2024, 3, 1, 9, 0),
        )

    def test_missing_timestamp(self):
        for raw in (None, "", "   "):
            with self.subTest(raw=raw):
                self.check_timestamp(raw, "")

    def test_invalid_timestamp_is_hidden(self):
        for raw in (
            "not-a-timestamp",
            "2026-02-30T12:00:00",
            "<script>alert(1)</script>",
        ):
            with self.subTest(raw=raw):
                self.check_timestamp(raw, "")

    def test_future_date_is_not_yesterday(self):
        self.check_timestamp(
            "2026-12-25T09:05:00",
            "Dec 25 · 9:05 AM",
        )

    def test_naive_message_preserves_wall_clock_with_aware_reference(self):
        local_zone = timezone(timedelta(hours=10))
        reference = datetime(
            2026, 12, 24, 0, 15, tzinfo=local_zone
        )
        self.check_timestamp(
            "2026-12-23T23:59:00",
            "Yesterday · 11:59 PM",
            now=reference,
        )
        self.check_timestamp(
            "2026-12-24T00:05:00",
            "12:05 AM",
            now=reference,
        )

    def test_utc_message_crosses_local_year_boundary(self):
        local_zone = timezone(timedelta(hours=10))
        self.check_timestamp(
            "2026-12-31T14:05:00Z",
            "12:05 AM",
            now=datetime(
                2027, 1, 1, 0, 30, tzinfo=local_zone
            ),
        )

    def test_legacy_formatter_still_omits_date(self):
        self.assertEqual(
            format_time_only("2025-12-23T20:59:00"),
            "8:59 PM",
        )

    def test_legacy_formatter_missing_timestamp(self):
        self.assertEqual(format_time_only(None), "")
        self.assertEqual(format_time_only(""), "")

if __name__ == "__main__":
    unittest.main()