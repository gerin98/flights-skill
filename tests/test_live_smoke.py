"""Run the smoke check offline with representative search and return responses."""

# pylint: disable=missing-function-docstring

from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from io import StringIO
import unittest
from unittest.mock import Mock, patch

from flights_skill.search import search_return_flights
from tests import live_smoke
from tests.fixtures import itinerary, leg, response


def flight_on(day, origin, destination):
    """Use the actual query date for both the itinerary and continuation token."""
    date = [day.year, day.month, day.day]
    return itinerary(segments=[leg(
        origin=origin, destination=destination, departure_date=date, arrival_date=date,
    )])


@patch("flights_skill.session.MIN_INTERVAL", 0)
class SmokeDiagnosticTests(unittest.TestCase):
    """Check the local live test's console diagnostics with synthetic responses."""

    def setUp(self):
        create_client = self.enterContext(patch("flights_skill.search.transport._search_client"))
        self.client = create_client.return_value

    @staticmethod
    def _reply(html, *, status=200, path="/travel/flights"):
        return Mock(
            url=f"https://www.google.com{path}?token=LEAKTEST-query",
            status_code=status, text=html, headers={"set-cookie": "LEAKTEST-cookie"},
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
        # A traceback can include a checkout under /private on macOS.
        self.assertNotIn("LEAKTEST", logs)
        self.assertNotIn("https://", logs)
        return result, logs

    def test_repeated_short_payload_reports_the_shape_without_contents(self):
        short = self._reply(
            '<body>Oops, something went wrong. LEAKTEST-body'
            '<script>var message = "unusual traffic"</script>'
            '<script class="ds:1">callback({data:[13,null,[["LEAKTEST-token"]]]})</script>'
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

    def test_unexpected_types_and_untrusted_values_stay_out_of_logs(self):
        result, logs = self._run_smoke(
            self._reply('<script class="ds:1">callback({data:{"LEAKTEST-key":1}})</script>'),
            self._reply('<script class="ds:1">callback({data:"LEAKTEST-text"})</script>'),
            self._reply('<script class="ds:1">callback({data:[123456789,"LEAKTEST"]})</script>'),
        )
        self.assertEqual(len(result.failures), 1)
        self.assertIn("got object[1]", logs)
        self.assertIn("got str", logs)
        self.assertIn("got list[2] fields=[int,str]", logs)
        self.assertNotIn("123456789", logs)

    def test_challenge_with_short_payload_and_consent_stop_retries(self):
        for marker, expected in (
            ('<form id="captcha-form">LEAKTEST</form>', "captcha"),
            ("Our systems have detected unusual traffic. LEAKTEST", "unusual traffic"),
            ("Before you continue to Google, LEAKTEST", "consent"),
        ):
            with self.subTest(marker=marker):
                self.client.get.reset_mock()
                html = marker + '<script class="ds:1">callback({data:[]})</script>'
                result, logs = self._run_smoke(self._reply(html))
                self.assertEqual(len(result.failures), 1)
                self.assertIn("signals=" + expected, logs)
                self.client.get.assert_called_once()

    def test_redirect_paths_and_queries_are_redacted(self):
        result, logs = self._run_smoke(self._reply("LEAKTEST", path="/sorry/LEAKTEST"))
        self.assertEqual(len(result.failures), 1)
        self.assertIn("HTTP 200 path=other", logs)
        self.assertIn("traffic challenge", logs)
        self.client.get.assert_called_once()

    def test_unpriced_or_unselectable_return_fails(self):
        day = datetime.now(UTC).date() + timedelta(days=56)
        outbound = flight_on(day, "JFK", "LAX")
        unpriced = flight_on(day + timedelta(days=7), "LAX", "JFK")
        unpriced[1] = None
        nearby = flight_on(day + timedelta(days=7), "LAX", "LGA")
        for inbound in (unpriced, nearby):
            with self.subTest(inbound=inbound):
                result, logs = self._run_smoke(
                    self._reply(response(best=[outbound])),
                    self._reply(response(best=[inbound], selected=outbound[0])),
                )
                self.assertEqual(len(result.failures), 1)
                self.assertIn("No priced itinerary with booking_token", logs)

    def test_changed_return_date_with_the_same_flight_number_fails(self):
        day = datetime.now(UTC).date() + timedelta(days=56)
        outbound = flight_on(day, "JFK", "LAX")
        inbound = flight_on(day + timedelta(days=7), "LAX", "JFK")

        def changed_return(**args):
            data = search_return_flights(**args)
            data["flights"][0]["segments"][0]["departure"] = day.isoformat() + "T21:00"
            return data

        with patch("flights_skill.server.search_return_flights", side_effect=changed_return):
            result, logs = self._run_smoke(
                self._reply(response(best=[outbound])),
                self._reply(response(best=[inbound], selected=outbound[0])),
            )
        self.assertEqual(len(result.failures), 1)
        self.assertIn("changed the selected segments", logs)

    def test_mismatched_or_missing_itinerary_link_fails_without_printing_it(self):
        day = datetime.now(UTC).date() + timedelta(days=56)
        outbound = flight_on(day, "JFK", "LAX")
        inbound = flight_on(day + timedelta(days=7), "LAX", "JFK")
        for url in (None, "https://www.google.com/travel/flights/search?curr=USD&tfs=LEAKTEST"):
            with patch("flights_skill.search.results.flight_url", return_value=url):
                result, logs = self._run_smoke(
                    self._reply(response(best=[outbound])),
                    self._reply(response(best=[inbound], selected=outbound[0])),
                )
                self.assertEqual(len(result.failures), 1)
                self.assertIn("missing or different itinerary URL", logs)

    def test_successful_search_and_return_report_counts_without_tokens(self):
        today = datetime.now(UTC).date()
        outbound = flight_on(today + timedelta(days=56), "JFK", "LAX")
        inbound = flight_on(today + timedelta(days=63), "LAX", "JFK")
        result, logs = self._run_smoke(
            self._reply(response(best=[outbound])),
            self._reply(response(best=[inbound], selected=outbound[0])),
        )
        self.assertTrue(result.wasSuccessful(), result.failures)
        self.assertEqual(logs.count("Itineraries before filtering=1"), 2)
        self.assertEqual(logs.count("ds:1 list[8]"), 2)
        self.assertEqual(self.client.get.call_count, 2)
        self.assertEqual([line for line in logs.splitlines() if line.startswith("Calling ")],
                         ["Calling search_flights", "Calling search_return_flights"])
        self.assertNotIn("booking_token", logs)
        self.assertNotIn("return_search_token", logs)
