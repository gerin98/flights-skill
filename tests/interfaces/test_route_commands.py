"""Compare the CLI and MCP contracts for route queries."""

# pylint: disable=missing-function-docstring

import unittest

from flights_skill import server
from tests.fixtures import itinerary, leg, mock_search_pages, response
from tests.interfaces.helpers import run_cli, run_tool, tool_request, tool_result


class RouteCommandTests(unittest.TestCase):
    """Both interfaces report the same fares and use their own display limits."""

    @mock_search_pages
    def test_mcp_limits_results_but_cli_returns_all(self, fetch):
        fetch.return_value = (
            response(best=[itinerary() for _ in range(12)])
            + '<span class="gOatQ">typical</span>'
        )
        request = tool_request(
            "search_flights", request_id=42, origin="JFK", destination="SFO", date="2026-12-01",
        )
        reply = server.handle_request(request)
        self.assertEqual(reply["id"], 42)
        data = tool_result(reply)
        self.assertEqual(data["current_price"], "typical")
        self.assertEqual(data["currency"], "USD")
        self.assertEqual(len(data["flights"]), 10)
        self.assertEqual(data["flights"][0]["duration_minutes"], 407)
        cli_data = run_cli("JFK", "SFO", "2026-12-01")
        self.assertEqual(cli_data["current_price"], "typical")
        self.assertEqual(len(cli_data["flights"]), 12)

    @mock_search_pages
    def test_round_trip_options_reach_mcp_and_cli_without_multiplying_prices(self, fetch):
        outbound = leg(destination="CDG", departure_date=[2027, 5, 1], arrival_date=[2027, 5, 2])
        fetch.return_value = response(best=[itinerary([outbound], price=1980)])
        options = {
            "origin": "jfk", "destination": "cdg", "date": "2027-05-01",
            "return_date": "2027-05-10", "cabin": "business", "adults": 2, "children": 1,
            "infants_in_seat": 1, "infants_on_lap": 1, "carry_on_bags": 1, "checked_bags": 2,
        }
        mcp_data = run_tool("search_flights", **options)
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
        argv = ["jfk", "cdg", "2027-05-01"]
        for name, value in options.items():
            if name not in ("origin", "destination", "date"):
                argv.extend(["--" + name.replace("_", "-"), str(value)])
        self.assertEqual(run_cli(*argv), mcp_data)

    @mock_search_pages
    def test_excluding_basic_economy_is_opt_in_for_routes_and_dates(self, fetch):
        fetch.return_value = response(best=[itinerary()])
        date = "2026-12-01"
        for name, dates, argv in (
            ("search_flights", {"date": date}, ["JFK", "SFO", date]),
            ("search_dates", {"start_date": date, "end_date": date},
             ["dates", "JFK", "SFO", date, date]),
        ):
            with self.subTest(name=name):
                args = {"origin": "JFK", "destination": "SFO", **dates}
                default = run_cli(*argv)
                self.assertNotIn("exclude_basic_economy", default["search"])
                self.assertEqual(default, run_tool(name, **args, exclude_basic_economy=False))
                filtered = run_tool(name, **args, exclude_basic_economy=True)
                self.assertIs(filtered["search"]["exclude_basic_economy"], True)
                self.assertTrue(fetch.call_args.args[0].pb().exclude_basic_economy)
                self.assertEqual(filtered, run_cli(*argv, "--exclude-basic-economy"))

    @mock_search_pages
    def test_invalid_mcp_inputs_fail_before_fetching(self, fetch):
        for options in (
            {"adults": 0}, {"children": -1}, {"adults": True}, {"infants_in_seat": 0.5},
            {"adults": 9, "children": 1}, {"infants_on_lap": 2}, {"cabin": "12A"},
            {"return_date": "2026-11-30"}, {"carry_on_bags": 2}, {"checked_bags": 3},
            {"exclude_basic_economy": "false"}, {"exclude_basic_economy": 1},
            {"exclude_basic_economy": True, "cabin": "business"},
            {"limit": 100}, {"seat_selection": "12A"}, {"origin": None},
        ):
            with self.subTest(options=options):
                route = {"origin": "JFK", "destination": "SFO", "date": "2026-12-01"}
                request = tool_request("search_flights", **{**route, **options})
                reply = server.handle_request(request)
                self.assertIn("error", reply)
                fetch.assert_not_called()

    @mock_search_pages
    def test_mcp_reports_upstream_errors(self, fetch):
        fetch.side_effect = RuntimeError("Search unavailable")
        request = tool_request(
            "search_flights", origin="JFK", destination="SFO", date="2026-12-01",
        )
        reply = server.handle_request(request)
        self.assertEqual(reply["error"]["message"], "Search unavailable")
        self.assertNotIn("result", reply)
