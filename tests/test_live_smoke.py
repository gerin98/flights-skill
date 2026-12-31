"""Run the smoke check offline with representative search and browser responses."""

# pylint: disable=missing-function-docstring

from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from io import StringIO
import unittest
from unittest.mock import patch

import live_smoke
from tests.test_booking_details import fare_html
from tests.test_flight_search import itinerary, leg, response


def flight_on(day, origin, destination):
    """Use the actual query date for both the itinerary and continuation token."""
    date = [day.year, day.month, day.day]
    return itinerary(segments=[leg(
        origin=origin, destination=destination, departure_date=date, arrival_date=date,
    )])


class SmokeChecks(unittest.TestCase):
    """Ensure the scheduled check fails on a seller-only response."""

    @patch("booking_details._fetch_booking_pages")
    @patch("flight_search.fetch_flights_html")
    def test_round_trip_requires_real_fare_terms(self, fetch, pages):
        today = datetime.now(UTC).date()
        departure = today + timedelta(days=56)
        outbound = flight_on(departure, "JFK", "LAX")
        inbound = flight_on(departure + timedelta(days=7), "LAX", "JFK")
        fetch.side_effect = [
            response(best=[outbound]), response(best=[inbound], selected=outbound[0]),
        ] * 2
        pages.side_effect = [
            [fare_html()],
            ['<button aria-label="Continue to book with Delta airline for 830 US dollars"/>'],
        ]
        smoke = live_smoke.LiveFlightsTest("test_round_trip_fares")
        with redirect_stdout(StringIO()):
            smoke.test_round_trip_fares()
            with self.assertRaisesRegex(AssertionError, "No priced fare tier"):
                smoke.test_round_trip_fares()
        self.assertEqual(pages.call_count, 2)
