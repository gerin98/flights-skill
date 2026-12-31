"""Run the smoke check offline with representative search and browser responses."""

# pylint: disable=missing-function-docstring

from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from io import StringIO
import unittest
from unittest.mock import Mock, patch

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
    """Ensure the local smoke test fails on a seller-only response."""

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


@patch("request_controls.MIN_INTERVAL", 0)
class SmokeDiagnosticTests(unittest.TestCase):
    """Check the local live test's console diagnostics with synthetic responses."""

    def setUp(self):
        self.client = self.enterContext(patch("flight_search._search_client")).return_value
        self.pages = self.enterContext(patch("booking_details._fetch_booking_pages"))

    @staticmethod
    def _reply(html, *, status=200, path="/travel/flights"):
        return Mock(
            url=f"https://www.google.com{path}?token=private-query",
            status_code=status, text=html, headers={"set-cookie": "private-cookie"},
        )

    def _run_smoke(self, *responses):
        self.client.get.side_effect = responses
        reporter = live_smoke.SEARCH_LOG
        before = (reporter.level, list(reporter.handlers))
        output = StringIO()
        with redirect_stdout(output):
            result = live_smoke.LiveFlightsTest("test_round_trip_fares").run()
        self.assertEqual((reporter.level, reporter.handlers), before)
        self.assertFalse(result.errors, result.errors)
        logs = output.getvalue() + "\n".join(reason for _, reason in result.failures)
        self.assertNotIn("private", logs)
        self.assertNotIn("https://", logs)
        return result, logs

    def test_repeated_short_payload_reports_the_shape_without_contents(self):
        short = self._reply(
            '<body>Oops, something went wrong. private-body'
            '<script>var message = "unusual traffic"</script>'
            '<script class="ds:1">callback({data:[13,null,[["private-token"]]]})</script>'
            '</body>'
        )
        result, logs = self._run_smoke(short, short, short)
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(self.client.get.call_count, 3)
        self.assertEqual(logs.count("[search] HTTP 200 path=/travel/flights"), 3)
        self.assertIn("Attempt 3/3 view=default", logs)
        self.assertIn("ds:1_scripts=1 signals=error page", logs)
        self.assertIn("list[3] fields=[int,null,list[1]] first_int=13", logs)
        self.assertIn("incomplete ds:1 payload", logs)
        self.assertNotIn("Calling search_return_flights", logs)
        self.pages.assert_not_called()

    def test_home_page_and_missing_data_do_not_pass_as_an_empty_search(self):
        home = "Find and book cheap flights worldwide"
        result, logs = self._run_smoke(
            self._reply(home + '<script class="ds:1">callback({data:[[1,2,3,4],[1]]})</script>'),
            self._reply("<html></html>"),
            self._reply(
                home + '<script class="ds:1">callback({data:[[1,2,3,4],[1,2,3]]})</script>'
            ),
        )
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(logs.count("signals=flights home"), 2)
        self.assertIn("ds:1_scripts=0 signals=none", logs)
        self.assertIn("list[2] fields=[list[4],list[3]]", logs)
        self.assertNotIn("Calling search_return_flights", logs)
        self.pages.assert_not_called()

    def test_unexpected_types_and_untrusted_values_stay_out_of_logs(self):
        result, logs = self._run_smoke(
            self._reply('<script class="ds:1">callback({data:{"private-key":1}})</script>'),
            self._reply('<script class="ds:1">callback({data:"private-text"})</script>'),
            self._reply('<script class="ds:1">callback({data:[123456789,"private"]})</script>'),
        )
        self.assertEqual(len(result.failures), 1)
        self.assertIn("got object[1]", logs)
        self.assertIn("got str", logs)
        self.assertIn("got list[2] fields=[int,str]", logs)
        self.assertNotIn("123456789", logs)

    def test_challenge_with_short_payload_and_consent_stop_retries(self):
        for marker, expected in (
            ('<form id="captcha-form">private</form>', "captcha"),
            ("Our systems have detected unusual traffic. private", "unusual traffic"),
            ("Before you continue to Google, private", "consent"),
        ):
            with self.subTest(marker=marker):
                self.client.get.reset_mock()
                html = marker + '<script class="ds:1">callback({data:[]})</script>'
                result, logs = self._run_smoke(self._reply(html))
                self.assertEqual(len(result.failures), 1)
                self.assertIn("signals=" + expected, logs)
                self.client.get.assert_called_once()
        self.pages.assert_not_called()

    def test_redirect_paths_and_queries_are_redacted(self):
        result, logs = self._run_smoke(self._reply("private", path="/sorry/private"))
        self.assertEqual(len(result.failures), 1)
        self.assertIn("HTTP 200 path=other", logs)
        self.assertIn("traffic challenge", logs)
        self.client.get.assert_called_once()

    @patch("mcp_server.get_booking_details")
    def test_mismatched_booking_url_is_never_printed(self, lookup):
        today = datetime.now(UTC).date()
        outbound = flight_on(today + timedelta(days=56), "JFK", "LAX")
        inbound = flight_on(today + timedelta(days=63), "LAX", "JFK")
        lookup.return_value = {
            "currency": "USD", "price_scope": "round-trip_all_passengers",
            "booking_url": "https://www.google.com/travel/flights?tfs=private-selection",
        }
        result, logs = self._run_smoke(
            self._reply(response(best=[outbound])),
            self._reply(response(best=[inbound], selected=outbound[0])),
        )
        self.assertEqual(len(result.failures), 1)
        self.assertIn("different itinerary URL", logs)

    def test_successful_search_and_return_report_counts_without_tokens(self):
        today = datetime.now(UTC).date()
        outbound = flight_on(today + timedelta(days=56), "JFK", "LAX")
        inbound = flight_on(today + timedelta(days=63), "LAX", "JFK")
        self.pages.return_value = [fare_html()]
        result, logs = self._run_smoke(
            self._reply(response(best=[outbound])),
            self._reply(response(best=[inbound], selected=outbound[0])),
        )
        self.assertTrue(result.wasSuccessful(), result.failures)
        self.assertEqual(logs.count("Itineraries before filtering=1"), 2)
        self.assertEqual(logs.count("ds:1 list[8]"), 2)
        self.assertIn("Calling get_booking_details", logs)
        self.assertNotIn("booking_token", logs)
        self.assertNotIn("return_search_token", logs)
