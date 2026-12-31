"""Exercise flight parsing and both interfaces using synthetic Google responses."""

# Test method names describe the behavior without repetitive docstrings.
# pylint: disable=missing-function-docstring
# Each CLI test keeps its short stdout/argv setup visible in the test itself.
# pylint: disable=duplicate-code

from contextlib import redirect_stdout
from io import StringIO
import json
import sys
import unittest
from unittest.mock import Mock, patch

import primp

import flight_search
import mcp_server
import search


# The fixture mirrors the independent fields of a Google flight leg.
# pylint: disable-next=too-many-arguments
def leg(*, origin="JFK", destination="SFO", departure_date=None, departure_time=None,
        arrival_date=None, arrival_time=None, duration=407):
    """A synthetic Google flight leg in the format consumed by fast-flights."""
    segment = [None] * 23
    segment[3:7] = [origin, origin, destination, destination]
    segment[8] = [21] if departure_time is None else departure_time
    segment[10] = [None, 47] if arrival_time is None else arrival_time
    segment[11] = duration
    segment[17] = "Airbus A321"
    segment[20] = departure_date or [2026, 12, 1]
    segment[21] = arrival_date or [2026, 12, 2]
    segment[22] = ["AA", "100", None, "American"]
    return segment


def itinerary(segments=None, price=364, duration=407):
    """Build an itinerary with an optional fare and total journey duration."""
    flight = [None] * 23
    flight[0:3] = ["AA", ["American"], [leg()] if segments is None else segments]
    flight[9] = duration
    flight[22] = [None] * 7 + [383000, 371000]
    return [flight, [[None, price]] if price is not None else None]


def response(best=None, remaining=None, selected=None):
    """Wrap the two result groups in Google's structured response script."""
    payload = [None] * 8
    payload[1] = [[None, None, selected]] if selected is not None else None
    payload[2] = [best] if best is not None else None
    payload[3] = [remaining] if remaining is not None else None
    payload[7] = [None, [[], [["AA", "American"]]]]
    return (
        '<script class="ds:1">AF_initDataCallback({data:'
        + json.dumps(payload)
        + ', sideChannel: {}});</script>'
    )


class FlightSearchTests(unittest.TestCase):
    """Check query parameters, parsing, and CLI/MCP result serialization."""
    @patch("flight_search.fetch_flights_html")
    def test_traffic_challenge_in_http_200_html_stops_metro_fallback(self, fetch):
        fetch.return_value = "<html>Our systems have detected unusual traffic.</html>"
        with self.assertRaisesRegex(RuntimeError, "unusual traffic"):
            flight_search.search_flights("NYC", "PAR", "2027-04-19")
        fetch.assert_called_once()

    @patch("flight_search.fetch_flights_html")
    def test_usd_query_and_overnight_flight(self, fetch):
        fetch.return_value = response(best=[itinerary()])
        result = flight_search.search_flights("JFK", "SFO", "2026-12-01")
        query = fetch.call_args.args[0]
        self.assertEqual(query.params()["curr"], "USD")
        self.assertEqual(query.params()["hl"], "en")
        self.assertEqual(query.params()["tfu"], "EgQIABABIgA")
        self.assertEqual(query.get_trip_type(), "one-way")
        self.assertEqual(query.get_seat_type(), "economy")
        self.assertEqual(len(query.passengers), 1)
        self.assertEqual(query.flight_data[0].from_airport.airport, "JFK")
        self.assertEqual(query.flight_data[0].to_airport.airport, "SFO")
        self.assertEqual(query.flight_data[0].date, "2026-12-01")
        self.assertEqual(result["currency"], "USD")
        self.assertEqual(result["search"]["trip_type"], "one-way")
        self.assertEqual(result["search"]["adults"], 1)
        self.assertEqual(result["search"]["cabin"], "economy")
        self.assertEqual(result["result_scope"], "one_way_itineraries")
        self.assertEqual(result["price_scope"], "one-way_all_passengers")
        flight = result["flights"][0]
        self.assertEqual(flight["name"], "American")
        self.assertEqual(flight["price"], "$364")
        self.assertEqual(flight["duration"], "6 hr 47 min")
        self.assertEqual(flight["duration_minutes"], 407)
        self.assertEqual(flight["departure"], "2026-12-01T21:00")
        self.assertEqual(flight["arrival"], "2026-12-02T00:47")
        self.assertEqual(flight["stops"], 0)
        self.assertEqual(flight["segments"][0]["duration_minutes"], 407)

    @patch("flight_search.fetch_flights_html")
    def test_total_includes_overnight_layover_and_time_zone_difference(self, fetch):
        fetch.return_value = response(remaining=[itinerary(duration=1165, price=314, segments=[
            leg(destination="PDX", departure_time=[16, 35], arrival_date=[2026, 12, 1],
                arrival_time=[20, 8], duration=393),
            leg(origin="PDX", departure_date=[2026, 12, 2], departure_time=[7],
                arrival_time=[9], duration=120),
        ])])
        flight = flight_search.search_flights("JFK", "SFO", "2026-12-01")["flights"][0]
        self.assertEqual(flight["stops"], 1)
        self.assertEqual(flight["duration"], "19 hr 25 min")
        self.assertEqual(flight["duration_minutes"], 1165)
        self.assertEqual(flight["arrival"], "2026-12-02T09:00")
        self.assertEqual([s["duration_minutes"] for s in flight["segments"]], [393, 120])
        self.assertEqual(flight["segments"][1]["origin"], "PDX")

    @patch("flight_search.fetch_flights_html")
    def test_best_and_remaining_groups_keep_matching_durations_and_missing_fares(self, fetch):
        fetch.return_value = response(
            best=[itinerary(price=364, duration=407)],
            remaining=[itinerary(price=379, duration=415), itinerary(price=None, duration=420)],
        )
        flights = flight_search.search_flights("JFK", "SFO", "2026-12-01")["flights"]
        self.assertEqual([f["price"] for f in flights], ["$364", "$379", None])
        self.assertEqual([f["duration_minutes"] for f in flights], [407, 415, 420])

    @patch("flight_search.fetch_flights_html")
    def test_empty_results_without_airline_metadata(self, fetch):
        fetch.return_value = response(best=[], remaining=[]).replace(
            '[[], [["AA", "American"]]]', '[[]]',
        )
        result = flight_search.search_flights("JFK", "SFO", "2026-12-01")
        self.assertEqual(result["flights"], [])
        self.assertEqual(result["currency"], "USD")
        self.assertIsNone(result["current_price"])

    @patch("flight_search.fetch_flights_html")
    def test_price_assessment_from_same_page(self, fetch):
        for markup, expected in (
            ('<span class="gOatQ">low</span>', "low"),
            ('<span class="gOatQ"> Typical </span>', "typical"),
            ('<span class="gOatQ">high</span>', "high"),
            ('', None),
            ('<span class="gOatQ"></span>', None),
            ('<span class="gOatQ">unknown</span>', None),
            ('<span class="changed">typical</span>', None),
        ):
            with self.subTest(markup=markup):
                fetch.reset_mock()
                fetch.return_value = response(best=[itinerary()]) + markup
                result = flight_search.search_flights("JFK", "SFO", "2026-12-01")
                self.assertEqual(result["current_price"], expected)
                self.assertEqual(len(result["flights"]), 1)
                fetch.assert_called_once()

    @patch("flight_search.fetch_flights_html")
    def test_invalid_total_is_not_replaced_with_flying_time(self, fetch):
        for duration in (None, -1, 100, "407", True):
            with self.subTest(duration=duration):
                fetch.return_value = response(best=[itinerary(duration=duration)])
                with self.assertRaisesRegex(ValueError, "invalid total duration"):
                    flight_search.search_flights("JFK", "SFO", "2026-12-01")

    @patch("flight_search.fetch_flights_html", return_value="<html>No flight data</html>")
    def test_unexpected_page_has_a_clear_error(self, _fetch):
        with self.assertRaisesRegex(ValueError, "contains no flight data"):
            flight_search.search_flights("JFK", "SFO", "2026-12-01")

    @patch("flight_search.fetch_flights_html")
    def test_google_error_callback_has_a_clear_error(self, fetch):
        fetch.return_value = (
            '<script class="ds:1">AF_initDataCallback({data:[13,null,[]],'
            'errorHasStatus: true,});</script>'
        )
        with self.assertRaisesRegex(ValueError, "Google Flights returned an error"):
            flight_search.search_flights("JFK", "SFO", "2026-12-01")

    @patch("flight_search.primp.Client")
    def test_session_page_and_connection_reset_recover_with_fresh_client(self, client):
        get = client.return_value.get
        get.side_effect = [
            Mock(url="https://www.google.com/sgsync?private", status_code=200),
            primp.DecodeError("connection reset"),
            Mock(url="https://www.google.com/travel/flights", status_code=200,
                 text=response(best=[itinerary()])),
        ]
        result = flight_search.search_flights("JFK", "SFO", "2026-12-01", checked_bags=1)
        self.assertEqual(result["flights"][0]["price"], "$364")
        self.assertEqual(client.call_count, 2)
        params = [call.kwargs["params"] for call in get.call_args_list]
        self.assertEqual(len({p["tfs"] for p in params}), 1)
        self.assertEqual([p.get("tfu") for p in params], ["EgQIABABIgA", "CgIIAA", None])

    @patch("flight_search.fetch_flights_html")
    def test_missing_groups_and_malformed_json_retry_but_empty_results_stop(self, fetch):
        fetch.side_effect = [
            response(), '<script class="ds:1">callback({data: [</script>',
            response(best=[], remaining=[]),
        ]
        self.assertEqual(flight_search.search_flights("JFK", "SFO", "2026-12-01")["flights"], [])
        self.assertEqual(fetch.call_count, 3)

    @patch("flight_search.primp.Client")
    def test_access_denial_does_not_trigger_metro_fan_out(self, client):
        get = client.return_value.get
        get.return_value = Mock(url="https://www.google.com/sorry/index?secret", status_code=429)
        with self.assertRaisesRegex(RuntimeError, "HTTP 429"):
            flight_search.search_flights("NYC", "PAR", "2026-12-01")
        get.assert_called_once()

    @patch("flight_search.fetch_flights_html")
    def test_all_attempts_report_distinct_safe_failure_reasons(self, fetch):
        fetch.side_effect = [
            '<script class="ds:1">callback({data: [13,null,[]],errorHasStatus:true})</script>',
            "<html>private</html>", primp.TimeoutError("private"),
        ]
        with self.assertRaises(ValueError) as failure:
            flight_search.search_flights("JFK", "SFO", "2026-12-01")
        message = str(failure.exception)
        self.assertRegex(message, "3 attempts.*code 13.*missing ds:1.*TimeoutError")
        self.assertNotIn("private", message)

    @patch("flight_search.fetch_flights_html")
    def test_metro_search_falls_back_to_airport_pairs(self, fetch):
        def route_response(query, _client):
            origin = query.flight_data[0].from_airport.airport
            if origin == "JFK":
                return response(best=[itinerary()])
            return '<html>No flight data</html>'

        fetch.side_effect = route_response
        result = flight_search.search_flights("NYC", "SFO", "2026-12-01")
        self.assertEqual(result["search"]["origin"], "NYC")
        self.assertEqual(result["flights"][0]["segments"][0]["origin"], "JFK")
        self.assertIn("booking_token", result["flights"][0])
        self.assertIsNone(result["current_price"])
        self.assertIn("Google did not return flight data for every airport pair.", result["notes"])

    @patch("flight_search.fetch_flights_html")
    def test_mcp_limits_results_but_cli_returns_all(self, fetch):
        fetch.return_value = (
            response(best=[itinerary() for _ in range(12)])
            + '<span class="gOatQ">typical</span>'
        )
        request = {"jsonrpc": "2.0", "id": 42, "method": "tools/call", "params": {
            "name": "search_flights", "arguments": {
                "origin": "JFK", "destination": "SFO", "date": "2026-12-01",
            },
        }}
        reply = mcp_server.handle_request(request)
        self.assertEqual(reply["id"], 42)
        data = json.loads(reply["result"]["content"][0]["text"])
        self.assertEqual(data["current_price"], "typical")
        self.assertEqual(data["currency"], "USD")
        self.assertEqual(len(data["flights"]), 10)
        self.assertEqual(data["flights"][0]["duration_minutes"], 407)
        output = StringIO()
        with (
            patch.object(sys, "argv", ["search.py", "JFK", "SFO", "2026-12-01"]),
            redirect_stdout(output),
        ):
            search.main()
        cli_data = json.loads(output.getvalue())
        self.assertEqual(cli_data["current_price"], "typical")
        self.assertEqual(len(cli_data["flights"]), 12)

    @patch("flight_search.fetch_flights_html")
    def test_round_trip_options_reach_mcp_and_cli_without_multiplying_prices(self, fetch):
        fetch.return_value = response(best=[itinerary(price=1980)])
        options = {
            "origin": "jfk", "destination": "cdg", "date": "2027-05-01",
            "return_date": "2027-05-10", "cabin": "business", "adults": 2, "children": 1,
            "infants_in_seat": 1, "infants_on_lap": 1, "carry_on_bags": 1, "checked_bags": 2,
        }
        reply = mcp_server.handle_request({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "search_flights", "arguments": options,
            },
        })
        mcp_data = json.loads(reply["result"]["content"][0]["text"])
        query = fetch.call_args.args[0]
        self.assertEqual(query.get_trip_type(), "round-trip")
        self.assertEqual(query.get_seat_type(), "business")
        self.assertEqual(query.passengers, [1, 1, 2, 3, 4])
        self.assertEqual(query.flight_data[1].from_airport.airport, "CDG")
        self.assertEqual(query.flight_data[1].to_airport.airport, "JFK")
        self.assertEqual(query.flight_data[1].date, "2027-05-10")
        self.assertEqual(query.pb().baggage.carry_on_bags, 1)
        self.assertEqual(query.pb().baggage.checked_bags, 2)
        self.assertEqual(mcp_data["flights"][0]["price"], "$1,980")
        self.assertEqual(mcp_data["result_scope"], "outbound_options")
        self.assertEqual(mcp_data["price_scope"], "round-trip_all_passengers")
        self.assertEqual(mcp_data["search_url"], query.url())
        self.assertIn("outbound journey", " ".join(mcp_data["notes"]))
        self.assertIn("does not verify bag", " ".join(mcp_data["notes"]))
        self.assertIn("mixed-cabin", " ".join(mcp_data["notes"]))
        self.assertEqual(mcp_data["search"], {
            **options, "origin": "JFK", "destination": "CDG", "trip_type": "round-trip",
        })
        argv = ["search.py", "jfk", "cdg", "2027-05-01"]
        for name, value in options.items():
            if name not in ("origin", "destination", "date"):
                argv.extend(["--" + name.replace("_", "-"), str(value)])
        output = StringIO()
        with patch.object(sys, "argv", argv), redirect_stdout(output):
            search.main()
        self.assertEqual(json.loads(output.getvalue()), mcp_data)

    @patch("flight_search.fetch_flights_html")
    def test_invalid_mcp_inputs_fail_before_fetching(self, fetch):
        for options in (
            {"adults": 0}, {"children": -1}, {"adults": True}, {"infants_in_seat": 0.5},
            {"adults": 9, "children": 1}, {"infants_on_lap": 2}, {"cabin": "12A"},
            {"return_date": "2026-11-30"}, {"carry_on_bags": 2}, {"checked_bags": 3},
            {"limit": 100}, {"seat_selection": "12A"}, {"origin": None},
        ):
            with self.subTest(options=options):
                reply = mcp_server.handle_request({
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                        "name": "search_flights", "arguments": {
                            "origin": "JFK", "destination": "SFO", "date": "2026-12-01",
                            **options,
                        },
                    },
                })
                self.assertIn("error", reply)
                fetch.assert_not_called()

    @patch("flight_search.fetch_flights_html", side_effect=RuntimeError("Search unavailable"))
    def test_mcp_reports_upstream_errors(self, _fetch):
        reply = mcp_server.handle_request({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "search_flights", "arguments": {
                    "origin": "JFK", "destination": "SFO", "date": "2026-12-01",
                },
            },
        })
        self.assertEqual(reply["error"]["message"], "Search unavailable")
        self.assertNotIn("result", reply)


if __name__ == "__main__":
    unittest.main()
