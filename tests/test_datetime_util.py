# Copyright (c) 2014, Menno Smits
# Released subject to the New BSD License
# Please see http://en.wikipedia.org/wiki/BSD_licenses

import os
import time
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timezone
from unittest.mock import patch

from imapclient.datetime_util import (
    datetime_to_INTERNALDATE,
    datetime_to_native,
    format_criteria_date,
    parse_to_datetime,
)
from imapclient.fixed_offset import FixedOffset


@contextmanager
def system_timezone(tz):
    """Run the block with the TZ environment variable set to tz."""
    old = os.environ.get("TZ")
    os.environ["TZ"] = tz
    time.tzset()
    try:
        yield
    finally:
        if old is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = old
        time.tzset()


# US Eastern time: UTC-5, or UTC-4 while DST is in effect.
EASTERN = "EST+05EDT,M3.2.0,M11.1.0"


class TestParsing(unittest.TestCase):
    def check_normalised_and_not(self, in_string, expected_datetime):
        self.assertEqual(
            parse_to_datetime(in_string), datetime_to_native(expected_datetime)
        )
        self.assertEqual(
            parse_to_datetime(in_string, normalise=False), expected_datetime
        )

    def test_rfc822_style(self):
        self.check_normalised_and_not(
            b"Sun, 24 Mar 2013 22:06:10 +0200",
            datetime(2013, 3, 24, 22, 6, 10, 0, FixedOffset(120)),
        )

    def test_internaldate_style(self):
        self.check_normalised_and_not(
            b" 9-Feb-2007 17:08:08 -0430",
            datetime(2007, 2, 9, 17, 8, 8, 0, FixedOffset(-4 * 60 - 30)),
        )
        self.check_normalised_and_not(
            b"19-Feb-2007 17:08:08 0400",
            datetime(2007, 2, 19, 17, 8, 8, 0, FixedOffset(4 * 60)),
        )

    def test_dots_for_time_separator(self):
        # As reported in issue #154.
        self.check_normalised_and_not(
            b"Sat, 8 May 2010 16.03.09 +0200",
            datetime(2010, 5, 8, 16, 3, 9, 0, FixedOffset(120)),
        )
        self.check_normalised_and_not(
            b"Tue, 18 May 2010 16.03.09 -0200",
            datetime(2010, 5, 18, 16, 3, 9, 0, FixedOffset(-120)),
        )
        self.check_normalised_and_not(
            b"Wednesday,18 August 2010 16.03.09 -0200",
            datetime(2010, 8, 18, 16, 3, 9, 0, FixedOffset(-120)),
        )

    def test_invalid(self):
        self.assertRaises(ValueError, parse_to_datetime, b"ABC")


@unittest.skipUnless(hasattr(time, "tzset"), "needs time.tzset()")
class TestNormaliseAcrossDST(unittest.TestCase):
    def test_uses_offset_in_effect_at_the_date(self):
        # The local offset is that of the parsed date, not of today.
        with system_timezone(EASTERN):
            self.assertEqual(
                parse_to_datetime(b"17-Jan-2026 12:00:00 +0000"),
                datetime(2026, 1, 17, 7, 0, 0),
            )
            self.assertEqual(
                parse_to_datetime(b"17-Jul-2026 12:00:00 +0000"),
                datetime(2026, 7, 17, 8, 0, 0),
            )

    def test_datetime_to_native(self):
        with system_timezone(EASTERN):
            dt = datetime(2026, 7, 17, 12, 0, 0, tzinfo=timezone.utc)
            self.assertEqual(datetime_to_native(dt), datetime(2026, 7, 17, 8, 0, 0))


class TestDatetimeToINTERNALDATE(unittest.TestCase):
    def test_with_timezone(self):
        dt = datetime(2009, 1, 2, 3, 4, 5, 0, FixedOffset(2 * 60 + 30))
        self.assertEqual(datetime_to_INTERNALDATE(dt), "02-Jan-2009 03:04:05 +0230")

    @unittest.skipUnless(hasattr(time, "tzset"), "needs time.tzset()")
    def test_without_timezone(self):
        with system_timezone(EASTERN):
            dt = datetime(2009, 1, 2, 3, 4, 5, 0)
            self.assertEqual(datetime_to_INTERNALDATE(dt), "02-Jan-2009 03:04:05 -0500")

    @unittest.skipUnless(hasattr(time, "tzset"), "needs time.tzset()")
    def test_without_timezone_during_DST(self):
        # The offset sent is the one in effect at dt, not today's.
        with system_timezone(EASTERN):
            dt = datetime(2009, 7, 2, 3, 4, 5, 0)
            self.assertEqual(datetime_to_INTERNALDATE(dt), "02-Jul-2009 03:04:05 -0400")

    @patch("imapclient.datetime_util.FixedOffset.for_system")
    def test_without_timezone_fallback(self, for_system):
        # If the platform can't give the local offset for dt, today's is used.
        class NoLocalOffset(datetime):
            def astimezone(self, tz=None):
                if tz is None:
                    raise OverflowError
                return super().astimezone(tz)

        for_system.return_value = FixedOffset(-5 * 60)
        dt = NoLocalOffset(2009, 1, 2, 3, 4, 5, 0)
        self.assertEqual(datetime_to_INTERNALDATE(dt), "02-Jan-2009 03:04:05 -0500")


class TestCriteriaDateFormatting(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(format_criteria_date(date(1996, 2, 22)), b"22-Feb-1996")

    def test_single_digit_day(self):
        self.assertEqual(format_criteria_date(date(1996, 4, 4)), b"04-Apr-1996")
