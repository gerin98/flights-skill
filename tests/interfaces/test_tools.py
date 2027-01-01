"""Verify the MCP tools and their CLI equivalents against the same offline data."""

# pylint: disable=missing-function-docstring

from contextlib import redirect_stdout
from io import StringIO
import json
import sys
import unittest
from unittest.mock import patch

from flights_skill import server
from flights_skill.currency import format_price
from flights_skill.google import ResponseError
from flights_skill.search.selection import decode_booking_token
from flights_skill.session import LookupSession
from flights_skill.version import VERSION
from tests.fixtures import itinerary, leg, mock_search_pages, response
from tests.interfaces.helpers import run_cli, run_tool, tool_request, tool_result


ROUTE = {"origin": "JFK", "destination": "SFO", "date": "2026-12-01"}


class SearchToolTests(unittest.TestCase):
    """Cover the public tool contracts from call dispatch through itinerary selection."""

    def test_tools_advertise_their_own_required_fields_and_refresh(self):
        listing = server.handle_request({"id": 1, "method": "tools/list"})
        tools = {item["name"]: item["inputSchema"] for item in listing["result"]["tools"]}
        self.assertEqual({key: item["required"] for key, item in tools.items()}, {
            "search_flights": list(ROUTE),
            "show_flights": list(ROUTE),
            "search_dates": ["origin", "destination", "start_date", "end_date"],
            "search_explore": ["origin", "date"],
            "search_return_flights": ["selection_token"],
            "track_prices": list(ROUTE),
            "get_price_history": list(ROUTE),
            "get_version": [],
        })
        self.assertEqual(tools.pop("get_version")["properties"], {})
        for name in ("track_prices", "get_price_history"):
            self.assertNotIn("refresh", tools.pop(name)["properties"])
        for schema in tools.values():
            self.assertFalse(schema["additionalProperties"])
            self.assertFalse(schema["properties"]["refresh"]["default"])
        self.assertNotIn("top_n", tools["search_dates"]["properties"])
        self.assertNotIn("return_date", tools["search_dates"]["properties"])

    def test_version_is_available_without_arguments_or_a_google_session(self):
        info = server.handle_request({"id": 1, "method": "initialize"})["result"]
        self.assertEqual(info["protocolVersion"], "2024-11-05")
        self.assertEqual(info["serverInfo"], {"name": "flights-skill", "version": VERSION})
        request = tool_request("get_version")
        del request["params"]["arguments"]
        with patch.object(LookupSession, "run") as lookup:
            reply = server.handle_request(request)
            data = tool_result(reply)
            self.assertEqual(data["version"], VERSION)
            self.assertEqual(reply["result"]["_meta"]["server_version"], VERSION)
            self.assertEqual(data, run_tool("get_version"))
            self.assertIs(data["restart_required"], False)
            lookup.assert_not_called()

    def test_errors_include_the_same_build_without_changing_error_codes(self):
        for request, code in (
            ({"method": "missing", "id": 12}, -32601),
            (tool_request("unknown_tool"), -32601),
            ({"method": "tools/call", "id": 12}, -32602),
            (tool_request("get_version", refresh=True), -32000),
            (tool_request("search_return_flights", selection_token="invalid"), -32000),
            (tool_request("get_booking_details", booking_token="invalid"), -32601),
        ):
            with self.subTest(request=request):
                reply = server.handle_request(request)
                self.assertEqual(reply["id"], 12)
                self.assertEqual(reply["error"]["code"], code)
                self.assertEqual(reply["error"]["data"]["server_version"], VERSION)

    @mock_search_pages
    def test_invalid_arguments_fail_before_fetch(self, fetch):
        for params in ([], None, {"name": []}, {"name": None}):
            reply = server.handle_request({"id": 1, "method": "tools/call", "params": params})
            self.assertEqual(reply["error"]["code"], -32602)
        for name, args in [
            ("search_flights", {**ROUTE, "refresh": 1}),
            ("search_flights", {**ROUTE, "top_n": None}),
            ("search_flights", {**ROUTE, "airlines": "AA"}),
            ("search_flights", {**ROUTE, "currency": "XYZ"}),
            ("search_dates", ROUTE),
            ("search_explore", {"origin": "JFK"}),
            ("search_return_flights", {"selection_token": "ignore", "currency": "EUR"}),
        ]:
            with self.subTest(name=name, args=args):
                self.assertIn("error", server.handle_request(tool_request(name, **args)))
        fetch.assert_not_called()

    @mock_search_pages
    def test_stdio_session_reuses_then_refreshes_identical_requests(self, fetch):
        fetch.side_effect = [response(best=[itinerary(price=p)]) for p in (225, 249)]
        stream = "".join(
            json.dumps(tool_request("search_flights", **ROUTE, **options)) + "\n"
            for options in ({}, {"refresh": False}, {"refresh": True}, {})
        )
        output = StringIO()
        with patch.object(sys, "stdin", StringIO(stream)), redirect_stdout(output):
            server.serve()
        replies = [json.loads(row) for row in output.getvalue().splitlines()]
        self.assertEqual({r["result"]["_meta"]["server_version"] for r in replies}, {VERSION})
        data = [tool_result(reply) for reply in replies]
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual([d["flights"][0]["price_amount"] for d in data], [225, 225, 249, 249])
        self.assertEqual(["cache_age_seconds" in d for d in data], [False, True, False, True])

    @mock_search_pages
    def test_airlines_before_limit_and_matching_return_with_cad_link(self, fetch):
        other = leg()
        other[22] = ["B6", "144", None, "JetBlue"]
        aa = itinerary(price=990)
        outbound = response(best=[itinerary([other])] * 10, remaining=[aa])
        inbound = leg(origin="SFO", destination="JFK", departure_date=[2026, 12, 10],
                      arrival_date=[2026, 12, 11], departure_time=[6, 30])
        late = list(inbound)
        late[8] = [9]
        returning = response(best=[itinerary([late], price=801), itinerary([inbound], price=994)],
                             selected=aa[0])
        fetch.side_effect = [outbound, returning] * 2
        args = {**ROUTE, "airlines": ["AA", "BA"], "max_stops": 0, "currency": "CAD",
                "return_date": "2026-12-10", "return_departure_window": "06:30-09:00", "top_n": 1}
        data = run_tool("search_flights", **args)
        self.assertEqual(data, run_cli("JFK", "SFO", "2026-12-01", "--airlines", "AA", "BA",
                                    "--max-stops", "0", "--currency", "cad", "--top-n", "1",
                                    "--return-date", "2026-12-10",
                                    "--return-departure-window", "06:30-09:00"))
        self.assertEqual(len(data["flights"]), 1)
        pair, = data["pairs"]
        self.assertEqual(pair["price_amount"], 994)
        token = pair["booking_token"]
        self.assertEqual(decode_booking_token(token)[0].airlines, ["AA", "BA"])
        self.assertEqual(pair["price"], "CAD 994")
        self.assertIn("curr=CAD", pair["booking_url"])
        self.assertTrue(pair["booking_url"].startswith("https://www.google.com/travel/flights/"))

    @mock_search_pages
    def test_date_and_candidate_lookups_match_cli(self, fetch):
        fetch.return_value = response(best=[itinerary()])
        data = run_tool("search_dates", origin="JFK", destination="SFO", currency="EUR",
                     start_date="2026-12-01", end_date="2026-12-01", trip_duration=9)
        self.assertEqual(data, run_cli("dates", "JFK", "SFO", "2026-12-01", "2026-12-01",
                                    "--trip-duration", "9", "--currency", "EUR"))
        self.assertIn("return_search_token", data["dates"][0])
        discover = run_tool("search_explore", origin="JFK", date="2026-12-01", candidates=["SFO"])
        self.assertEqual(discover, run_cli("explore", "JFK", "2026-12-01", "--candidates", "SFO"))
        self.assertEqual(discover["destinations"][0]["search_arguments"]["destination"], "SFO")

    @mock_search_pages
    def test_region_uses_the_same_airport_searches_in_mcp_and_cli(self, fetch):
        amounts = {"LHR": 510, "CDG": 410, "MAD": 399, "FCO": None, "AMS": 350}

        def route(query, _client):
            destination = query.flight_data[0].to_airport.airport
            segment = leg(destination=destination)
            recommended = [itinerary([segment], price=395)] * 10 if destination == "AMS" else []
            return response(best=recommended,
                            remaining=[itinerary([segment], price=amounts[destination])])

        fetch.side_effect = route
        search = tool_request("search_explore", origin="JFK", date="2026-12-01",
                              destination="EUROPE", max_price=400, limit=1)
        session = LookupSession()
        result = tool_result(server.handle_request(search, session))
        self.assertEqual(result["airports"], list(amounts))
        self.assertTrue(result["partial"])
        self.assertEqual(result["partial_candidates"], ["FCO"])
        self.assertEqual(result["failed_candidates"], [])
        best, = result["destinations"]
        self.assertEqual((best["destination"], best["price_amount"]), ("AMS", 350))
        self.assertEqual(result, tool_result(server.handle_request(search, session)))
        self.assertEqual(fetch.call_count, 2 * len(amounts))  # Partial results were not cached.
        self.assertEqual(result, run_cli("explore", "JFK", "2026-12-01", "--destination",
                                        "europe", "--max-price", "400", "--limit", "1"))
        follow_up = run_tool("search_flights", **best["search_arguments"])
        self.assertEqual(follow_up["flights"][0]["price_amount"], best["price_amount"])

    @mock_search_pages
    def test_report_currency_conflicts_in_flight_data(self, fetch):
        flight = itinerary()
        flight[1].append("GgUaA0NBRA==")  # ItinerarySummary.price.currency is CAD.
        fetch.return_value = response(best=[flight])
        data = run_tool("search_flights", **ROUTE, currency="CAD")
        self.assertEqual(data["flights"][0]["price"], "CAD 364")
        reply = server.handle_request(tool_request("search_flights", **ROUTE, currency="EUR"))
        self.assertIn("different currency", reply["error"]["message"])

    def test_invalid_price_amounts(self):
        for amount in (False, -1, float("nan"), float("inf"), "125"):
            with self.subTest(amount=amount), self.assertRaises(ResponseError):
                format_price(amount, "CAD")
