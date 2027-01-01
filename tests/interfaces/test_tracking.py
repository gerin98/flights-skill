"""Verify opt-in, persistent price comparisons at the CLI and MCP boundaries."""

# pylint: disable=missing-function-docstring

import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flights_skill import server
from flights_skill.google import AccessError, ResponseError
from flights_skill.history import history_path
from flights_skill.session import LookupSession, RequestLimitError
from tests.fixtures import itinerary, leg, mock_search_pages, response
from tests.interfaces.helpers import run_cli, run_tool, tool_request, tool_result


ROUTE = {"origin": "JFK", "destination": "SFO", "date": "2026-12-01"}
ARGS = ("JFK", "SFO", "2026-12-01")


def _fare(price, **changes):
    return {"currency": "USD", "partial": False, "flights": [
        {"price_amount": price, "booking_url": "https://example.org/itinerary",
         "booking_token": "secret-token"},
    ], **changes}


def _history(**options):
    return run_tool("get_price_history", **(ROUTE | options))["checks"][0]["observations"]


class TrackingTests(unittest.TestCase):
    """Keep synthetic prices and timestamps isolated from the user's history."""

    def setUp(self):
        # pylint: disable-next=consider-using-with
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_STATE_HOME=root))

    @mock_search_pages
    def test_track_is_fresh_and_never_replays_an_alert_in_one_session(self, fetch):
        session = LookupSession()
        fetch.side_effect = [
            response(best=[itinerary(price=price)]) for price in (800, 500, 450, 450, 600, 450)
        ]
        server.handle_request(tool_request("search_flights", **ROUTE), session)
        self.assertFalse(history_path().exists())
        request = tool_request("track_prices", **ROUTE)
        replies = [tool_result(server.handle_request(request, session)) for _ in range(5)]
        self.assertEqual(fetch.call_count, 6)
        self.assertEqual([item["should_notify"] for item in replies],
                         [False, True, False, False, False])
        self.assertEqual([item["checks"][0]["status"] for item in replies], [
            "baseline", "price_drop", "no_new_low", "no_new_low", "no_new_low",
        ])
        alert = replies[1]["checks"][0]
        self.assertTrue(alert["should_notify"])
        self.assertEqual(alert["drop_amount"], 50)
        self.assertIn("google.com/travel/flights", alert["booking_url"])
        self.assertNotIn("booking_token", alert)
        self.assertEqual([row["price_amount"] for row in _history(limit=3)], [450, 600, 450])

    @mock_search_pages
    def test_cli_and_new_process_see_the_same_history_and_cumulative_drops(self, fetch):
        fetch.side_effect = [
            response(best=[itinerary(price=price)]) for price in (600, 560, 540, 520, 510)
        ]
        checks = [
            run_cli("track", *ARGS, "--min-drop", "30", "--max-price", "550")["checks"][0]
            for _ in range(5)
        ]
        self.assertEqual([c["status"] for c in checks], [
            "baseline", "over_budget", "price_drop", "below_threshold", "price_drop",
        ])
        self.assertEqual(checks[4]["previous_amount"], 520)
        self.assertEqual(checks[4]["reference_amount"], 540)
        self.assertEqual(checks[4]["drop_amount"], 30)
        child = subprocess.run(
            [sys.executable, "-m", "flights_skill", "history", *ARGS], check=True,
            timeout=15, capture_output=True, text=True,
        )
        rows = json.loads(child.stdout)["checks"][0]["observations"]
        self.assertEqual(rows, _history())
        self.assertEqual([row["price_amount"] for row in rows], [510, 520, 540, 560, 600])
        self.assertEqual(set(rows[0]), {"checked_at", "price_amount", "status"})
        contents = history_path().read_bytes()
        for sensitive in (b"JFK", b"SFO", b"google.com", b"American", b"booking_token"):
            self.assertNotIn(sensitive, contents)

    @mock_search_pages
    def test_equivalent_criteria_share_history_and_distinct_trips_do_not(self, fetch):
        fetch.return_value = response(best=[itinerary(price=480)])
        run_cli("track", "jfk", "sfo", ARGS[2], "--airlines", "AA", "BA", "--currency", "cad",
                "--departure-window", "20-22", "--max-price", "400", "--min-drop", "20")
        filters = {"airlines": ["ba", "aa"], "currency": "CAD", "departure_window": "20:00-22:00"}
        self.assertEqual(_history(**filters)[0]["price_amount"], 480)
        for changed in (
            {"adults": 2}, {"currency": "USD"}, {"cabin": "business"}, {"max_stops": 0},
            {"airlines": ["BA"]}, {"checked_bags": 1}, {"exclude_basic_economy": True},
            {"date": "2026-12-02"}, {"return_date": "2026-12-09"}, {"destination": "LAX"},
            {"departure_window": "19-22"},
        ):
            with self.subTest(change=changed):
                self.assertEqual(_history(**(filters | changed)), [])
        fetch.assert_called_once()

    @mock_search_pages
    def test_missing_airline_cannot_inflate_the_baseline_and_create_a_false_alert(self, fetch):
        unknown = leg()
        unknown[22] = None
        fetch.side_effect = [
            response(best=[itinerary([unknown], price=300), itinerary(price=500)]),
            response(best=[itinerary(price=300), itinerary(price=500)]),
        ]
        options = {**ROUTE, "airlines": ["AA"]}
        incomplete = run_tool("track_prices", **options)
        self.assertTrue(incomplete["partial"])
        self.assertEqual(_history(airlines=["AA"]), [])
        complete = run_tool("track_prices", **options)
        self.assertEqual(complete["checks"][0]["status"], "baseline")
        self.assertFalse(complete["should_notify"])

    @mock_search_pages
    def test_confirmed_pair_total_overrides_estimate_and_uses_distinct_depth(self, fetch):
        outbound = itinerary(price=225)
        inbound = leg(origin="SFO", destination="JFK", departure_date=[2026, 12, 10],
                      arrival_date=[2026, 12, 11])
        fetch.side_effect = [
            response(best=[outbound]),
            response(best=[itinerary([inbound], price=410)], selected=outbound[0]),
            response(best=[outbound]), *[ResponseError("return unavailable")] * 3,
        ]
        options = {"return_date": "2026-12-10"}
        result = run_tool("track_prices", **ROUTE, **options)
        self.assertEqual(result["price_scope"], "round-trip_all_passengers")
        self.assertEqual(result["checks"][0]["price_amount"], 410)
        self.assertIn("inbound", result["checks"][0])
        again = run_tool("track_prices", **ROUTE, **options)
        self.assertTrue(again["partial"])
        self.assertFalse(again["should_notify"])
        self.assertEqual(_history(**options, top_n=1), [])
        self.assertEqual([r["price_amount"] for r in _history(**options, top_n=2)], [410])

    @patch("flights_skill.tracking.search_itineraries")
    def test_incomplete_or_unavailable_quotes_cannot_corrupt_baseline(self, search):
        missing = _fare(80)
        del missing["flights"][0]["booking_url"]
        search.side_effect = [
            _fare(350), _fare(100, partial=True), _fare(90, cache_age_seconds=1),
            _fare(None), _fare(0), missing, _fare(100, flights=[]),
            _fare(100, currency="EUR"), _fare(345),
        ]
        run_tool("track_prices", **ROUTE)
        for _ in range(5):
            result = run_tool("track_prices", **ROUTE)
            self.assertTrue(result["partial"])
            self.assertFalse(result["should_notify"])
        self.assertEqual(run_tool("track_prices", **ROUTE)["checks"][0]["status"], "no_match")
        self.assertIn("error", run_cli("track", *ARGS))
        self.assertTrue(run_tool("track_prices", **ROUTE)["should_notify"])
        self.assertEqual([r["price_amount"] for r in _history()], [345, 350])

    @patch("flights_skill.tracking.search_itineraries")
    def test_regions_share_airport_history_and_isolate_incomplete_routes(self, search):
        search.side_effect = [
            _fare(450), _fare(560), _fare(430), _fare(600),
            _fare(460), _fare(530), ResponseError("bad page"), RequestLimitError("limit"),
        ]
        region = {"origin": "NYC", "destination": "north_america", "date": ARGS[2]}
        run_tool("track_prices", **region)
        result = run_tool("track_prices", **region)
        self.assertTrue(result["partial"])
        self.assertTrue(result["should_notify"])
        self.assertEqual([check["destination"] for check in result["checks"]],
                         ["LAX", "YYZ", "MEX", "MIA"])
        self.assertEqual([item["should_notify"] for item in result["checks"]],
                         [False, True, False, False])
        self.assertEqual(_history(origin="NYC", destination="YYZ")[0]["price_amount"], 530)
        self.assertEqual(len(_history(origin="NYC", destination="MEX")), 1)

    @patch("flights_skill.tracking.search_itineraries")
    def test_overlapping_direct_check_precedes_later_airport_in_region(self, search):
        direct = {"origin": "NYC", "destination": "YYZ", "date": ARGS[2]}
        prices = iter([500, 450, 400])

        def check(request, *, top_n):
            self.assertIsNone(top_n)
            if request.destination == "LAX":
                run_tool("track_prices", **direct)
            return _fare(next(prices) if request.destination == "YYZ" else 550)

        search.side_effect = check
        run_tool("track_prices", **direct)
        region = run_tool("track_prices", **{**direct, "destination": "NORTH_AMERICA"})
        toronto = region["checks"][1]
        self.assertEqual(toronto["destination"], "YYZ")
        self.assertEqual(toronto["status"], "price_drop")
        self.assertEqual(toronto["previous_amount"], 450)

    @patch("flights_skill.tracking.search_itineraries")
    def test_refusal_aborts_batch_and_history_is_available_during_cooldown(self, search):
        session = LookupSession()
        region = {**ROUTE, "destination": "EUROPE"}
        search.side_effect = [_fare(400), AccessError("blocked")]
        for _ in range(2):
            reply = server.handle_request(tool_request("track_prices", **region), session)
            self.assertIn("error", reply)
        self.assertEqual(search.call_count, 2)
        request = tool_request("get_price_history", **region)
        data = tool_result(server.handle_request(request, session))
        self.assertTrue(all(not item["observations"] for item in data["checks"]))
        self.assertFalse(history_path().exists())

    @patch("flights_skill.tracking.search_itineraries")
    def test_reject_invalid_thresholds_and_paths_before_search(self, search):
        for opts in ({"min_drop": True}, {"min_drop": 0}, {"min_drop": 1.5},
                     {"max_price": -2}, {"top_n": 1}, {"refresh": True}, {"path": "/tmp"}):
            with self.subTest(options=opts):
                request = tool_request("track_prices", **ROUTE, **opts)
                self.assertIn("error", server.handle_request(request))
        self.assertIn("error", run_cli("history", *ARGS, "--limit", "101"))
        search.assert_not_called()
        self.assertFalse(history_path().exists())
