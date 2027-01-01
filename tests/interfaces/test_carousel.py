"""Test the flight carousel's MCP resource and fallback data with offline flight pages."""

# pylint: disable=missing-function-docstring

import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flights_skill import server
from flights_skill.history import history_path
from flights_skill.session import LookupSession
from tests.fixtures import itinerary, leg, mock_search_pages, response
from tests.interfaces.helpers import tool_request, tool_result


ROUTE = {"origin": "JFK", "destination": "SFO", "date": "2026-12-01"}
MIME_TYPE = "text/html;profile=mcp-app"


def _outbound(amount):
    # Give each quote a distinct flight number so it can be selected independently.
    segment = leg()
    segment[22] = ["AA", str(amount), None, "American"]
    return itinerary([segment], price=amount)


def _return_page(outbound, total):
    inbound = leg(origin="SFO", destination="JFK", departure_date=[2026, 12, 10],
                  arrival_date=[2026, 12, 11])
    return response(best=[itinerary([inbound], price=total)], selected=outbound[0])


class CarouselTests(unittest.TestCase):
    """Only an explicit show_flights call should attach the interactive display."""

    def setUp(self):
        # pylint: disable-next=consider-using-with
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_STATE_HOME=root))
        self.session = LookupSession()

    def tearDown(self):
        self.assertFalse(history_path().exists(), "Browsing must not create price history")

    def show(self, **options):
        request = tool_request("show_flights", **ROUTE, **options)
        reply = server.handle_request(request, self.session)
        self.assertNotIn("error", reply)
        result = reply["result"]
        self.assertEqual(result["content"][0]["type"], "text")
        self.assertEqual(result["structuredContent"], tool_result(reply))
        self.assertNotIn("_token", result["content"][0]["text"])
        return result["structuredContent"]

    def test_carousel_accepts_search_options_and_only_it_declares_a_template(self):
        listing = server.handle_request({"id": 2, "method": "tools/list"})["result"]
        tools = {tool["name"]: tool for tool in listing["tools"]}
        show = tools.pop("show_flights")
        props = show["inputSchema"]["properties"]
        search = tools["search_flights"]["inputSchema"]["properties"]
        self.assertEqual(set(props), set(search))
        self.assertEqual(props["sort_by"]["default"], "price")
        self.assertEqual(search["sort_by"]["default"], "recommended")
        self.assertTrue(show["annotations"]["readOnlyHint"])
        self.assertIn("itineraries", show["outputSchema"]["required"])
        for tool in tools.values():
            meta = tool.get("_meta", {})
            self.assertNotIn("resourceUri", meta.get("ui", {}))
            self.assertNotIn("openai/outputTemplate", meta)
        for name in ("track_prices", "get_price_history"):
            self.assertIn("app", tools[name]["_meta"]["ui"]["visibility"])
        self.assertFalse(tools["track_prices"]["annotations"]["readOnlyHint"])

    def test_advertised_template_matches_listed_and_served_html(self):
        info = server.handle_request({"id": 1, "method": "initialize",
                                      "params": {"protocolVersion": "2025-11-25"}})["result"]
        self.assertEqual(info["protocolVersion"], "2025-11-25")
        self.assertIn("resources", info["capabilities"])
        listing = server.handle_request({"id": 2, "method": "tools/list"})["result"]
        show = next(tool for tool in listing["tools"] if tool["name"] == "show_flights")
        uri = show["_meta"]["ui"]["resourceUri"]
        self.assertTrue(uri.startswith("ui://"))
        self.assertEqual(show["_meta"]["openai/outputTemplate"], uri)
        listing = server.handle_request({"id": 3, "method": "resources/list"})["result"]
        resources = {item["uri"]: item for item in listing["resources"]}
        self.assertEqual(resources[uri]["mimeType"], MIME_TYPE)
        request = {"id": 4, "method": "resources/read", "params": {"uri": uri}}
        page, = server.handle_request(request)["result"]["contents"]
        self.assertEqual((page["uri"], page["mimeType"]), (uri, MIME_TYPE))
        self.assertIn("<html", page["text"].lower())
        self.assertIn("<script", page["text"].lower())

    def test_unknown_and_missing_uris_are_json_rpc_errors(self):
        for params, code in (({"uri": "ui://unknown"}, -32002), ({}, -32602)):
            with self.subTest(params=params):
                request = {"id": 5, "method": "resources/read", "params": params}
                reply = server.handle_request(request)
                self.assertEqual(reply["id"], 5)
                self.assertEqual(reply["error"]["code"], code)
                self.assertNotIn("result", reply)

    @mock_search_pages
    def test_one_way_preserves_booking_link_and_search_stays_text_only(self, fetch):
        fetch.return_value = response(best=[itinerary(price=415), itinerary(price=375)])
        options = {"currency": "CAD", "max_price": 400, "adults": 2}
        request = tool_request("search_flights", **ROUTE, **options)
        plain = server.handle_request(request, self.session)
        self.assertNotIn("structuredContent", plain["result"])
        original, = tool_result(plain)["flights"]
        self.assertIn("booking_token", original)
        data = self.show(**options)
        self.assertEqual(data["price_scope"], "one-way_all_passengers")
        self.assertEqual(data["search"]["adults"], 2)
        self.assertEqual(data["currency"], "CAD")
        self.assertFalse(data["partial"])
        card, = data["itineraries"]
        self.assertEqual((card["price"], card["price_amount"]), ("CAD 375", 375))
        self.assertEqual(card["booking_url"], original["booking_url"])
        self.assertEqual(card["outbound"]["segments"], original["segments"])
        self.assertNotIn("inbound", card)

    @mock_search_pages
    def test_price_sort_and_selection_filter_apply_before_ten_card_limit(self, fetch):
        missing = leg()
        missing[22] = None
        fares = [_outbound(amount) for amount in range(211, 200, -1)]
        fetch.return_value = response(best=[itinerary([missing], price=100), *fares])
        data = self.show()
        self.assertTrue(data["partial"])
        self.assertEqual([card["price_amount"] for card in data["itineraries"]],
                         list(range(201, 211)))

    @mock_search_pages
    def test_round_trip_checks_two_outbounds_and_ranks_by_confirmed_total(self, fetch):
        outbounds = [_outbound(amount) for amount in (101, 102, 103)]
        fetch.side_effect = [
            response(best=outbounds), _return_page(outbounds[0], 520),
            _return_page(outbounds[1], 470),
        ]
        data = self.show(return_date="2026-12-10")
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(data["top_n"], 2)
        self.assertEqual(data["outbounds_checked"], 2)
        self.assertEqual(data["price_scope"], "round-trip_all_passengers")
        self.assertFalse(data["partial"])
        self.assertNotIn("flights", data)
        cards = data["itineraries"]
        self.assertEqual([card["price_amount"] for card in cards], [470, 520])
        self.assertEqual(cards[0]["outbound"]["segments"][0]["flight_number"], "102")
        for card in cards:
            self.assertEqual(card["inbound"]["segments"][0]["origin"], "SFO")
            self.assertTrue(card["booking_url"].startswith("https://www.google.com/travel/"))
            self.assertNotIn("price_amount", card["outbound"])
            self.assertNotIn("price_amount", card["inbound"])

    @mock_search_pages
    def test_return_duration_breaks_price_ties_before_the_card_limit(self, fetch):
        outbound = _outbound(100)
        inbound = leg(origin="SFO", destination="JFK", departure_date=[2026, 12, 10],
                      arrival_date=[2026, 12, 11])
        fares = []
        for number in range(12):
            segment = list(inbound)
            segment[22] = ["AA", str(100 + number), None, "American"]
            segment[11] = 500 - number
            fares.append(itinerary([segment], price=410 if number == 11 else 400,
                                   duration=segment[11]))
        for sort_by, best in (("price", 490), ("duration", 489)):
            with self.subTest(sort_by=sort_by):
                fetch.side_effect = [
                    response(best=[outbound]), response(best=fares, selected=outbound[0]),
                ]
                data = self.show(return_date="2026-12-10", sort_by=sort_by)
                self.assertEqual(len(data["itineraries"]), 10)
                self.assertEqual(data["itineraries"][0]["inbound"]["duration_minutes"], best)

    @mock_search_pages
    def test_partial_round_trip_never_displays_or_caches_a_standalone_estimate(self, fetch):
        outbound = itinerary(price=150)
        page = response(best=[outbound])
        fetch.side_effect = [page, _return_page(outbound, None), page, _return_page(outbound, 400)]
        options = {"return_date": "2026-12-10", "top_n": 1}
        partial = self.show(**options)
        self.assertTrue(partial["partial"])
        self.assertTrue(partial["notes"])
        self.assertEqual(partial["itineraries"], [])
        complete = self.show(**options)
        self.assertFalse(complete["partial"])
        self.assertEqual(complete["top_n"], 1)
        self.assertEqual(complete["itineraries"][0]["price_amount"], 400)

    @mock_search_pages
    def test_explicit_recommended_order_survives_in_widget_data(self, fetch):
        fetch.return_value = response(best=[_outbound(450), _outbound(300)])
        data = self.show(sort_by="recommended")
        self.assertEqual(data["search"]["sort_by"], "recommended")
        self.assertEqual([card["price_amount"] for card in data["itineraries"]], [450, 300])

    @mock_search_pages
    def test_refresh_replaces_the_cached_carousel(self, fetch):
        fetch.side_effect = [response(best=[itinerary(price=price)]) for price in (350, 300)]
        data = [self.show(), self.show(refresh=False), self.show(refresh=True), self.show()]
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual([item["itineraries"][0]["price_amount"] for item in data],
                         [350, 350, 300, 300])
        self.assertEqual(["cache_age_seconds" in item for item in data], [False, True, False, True])

    @mock_search_pages
    def test_invalid_options_fail_before_lookup(self, fetch):
        for options in ({"refresh": 1}, {"top_n": 1}, {"currency": "XYZ"}, {"min_drop": 1},
                        {"return_date": "2026-12-10", "top_n": 0}):
            with self.subTest(options=options):
                request = tool_request("show_flights", **ROUTE, **options)
                self.assertIn("error", server.handle_request(request, self.session))
        fetch.assert_not_called()
