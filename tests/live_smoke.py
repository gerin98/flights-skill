"""Opt-in live MCP round trip. This file stays outside offline unittest discovery."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import json
import logging
import sys
import unittest
from urllib.parse import parse_qs, urlsplit

from flights_skill.google import SEARCH_LOG
from flights_skill.search.selection import decode_booking_token, selected_query
from flights_skill.server import handle_request
from flights_skill.session import LookupSession
from flights_skill.version import NAME, VERSION


@contextmanager
def _search_trace():
    """Print only our structured diagnostics. Client logs can contain full URLs."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("[search] %(message)s"))
    level = SEARCH_LOG.level
    SEARCH_LOG.addHandler(handler)
    SEARCH_LOG.setLevel(logging.DEBUG)
    try:
        yield
    finally:
        SEARCH_LOG.setLevel(level)
        SEARCH_LOG.removeHandler(handler)
        handler.close()


class LiveFlightsTest(unittest.TestCase):
    """Check a priced round trip and its Google Flights link without opening it."""

    def call_tool(self, session, name, **arguments):
        """Report which stage failed without printing tokens or entire responses."""
        print(f"Calling {name}", flush=True)
        with _search_trace():
            reply = handle_request({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }, session)
        if "error" in reply:
            self.fail(f"{name}: {reply['error']['message']}")
        data = json.loads(reply["result"]["content"][0]["text"])
        self.assertEqual(data["currency"], "USD")
        self.assertEqual(data["price_scope"], "round-trip_all_passengers")
        return data

    def choose(self, data, token):
        """Prefer priced nonstops without depending on one carrier or flight number."""
        options = [
            item for item in data["flights"]
            if item.get(token) and item.get("price") and item.get("price_amount") is not None
        ]
        self.assertTrue(options, f"No priced itinerary with {token}")
        return min(options, key=lambda item: (item["stops"], item["price_amount"]))

    def test_round_trip_fares(self):
        """Check that a selected outbound has a priced return and complete itinerary link."""
        session = LookupSession()
        date = datetime.now(UTC).date() + timedelta(days=56)
        returning = date + timedelta(days=7)
        print(f"{NAME} {VERSION} | JFK to LAX, {date} to {returning}", flush=True)
        search = self.call_tool(
            session, "search_flights", origin="JFK", destination="LAX",
            date=date.isoformat(), return_date=returning.isoformat(), sort_by="price",
        )
        outbound = self.choose(search, "return_search_token")
        returns = self.call_tool(
            session, "search_return_flights", selection_token=outbound["return_search_token"],
        )
        self.assertTrue(returns["selected_outbound"]["segments"] == outbound["segments"],
                        "Return search changed the selected outbound")
        inbound = self.choose(returns, "booking_token")
        request, journeys = decode_booking_token(inbound["booking_token"])
        self.assertEqual(request.metadata(), search["search"])
        for journey, flight in zip(journeys, (outbound, inbound), strict=True):
            displayed = [{
                "origin": s["origin"], "destination": s["destination"], "date": s["departure"][:10],
                "airline": s["airline"], "flight_number": s["flight_number"],
            } for s in flight["segments"]]
            self.assertTrue(journey == displayed, "Itinerary changed the selected segments")
        # Check the public link independently without echoing it on failure.
        url = urlsplit(inbound.get("booking_url") or "")
        params = parse_qs(url.query)
        self.assertTrue(
            url.scheme == "https" and url.netloc == "www.google.com"
            and url.path == "/travel/flights/search" and params.get("curr") == ["USD"]
            and params.get("tfs") == [selected_query(request, journeys).to_str()],
            "The return search supplied a missing or different itinerary URL",
        )


if __name__ == "__main__":
    unittest.main()
