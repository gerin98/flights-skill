"""Opt-in live MCP round trip. This file stays outside offline unittest discovery."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from io import StringIO
import json
import logging
import os
import unittest

from flight_search import SEARCH_LOG
from mcp_server import handle_request
from request_controls import LookupSession


@contextmanager
def _search_trace():
    """Capture only our structured diagnostics. Client logs can contain full URLs."""
    output = StringIO()
    handler = logging.StreamHandler(output)
    level = SEARCH_LOG.level
    SEARCH_LOG.addHandler(handler)
    SEARCH_LOG.setLevel(logging.DEBUG)
    try:
        yield output
    finally:
        SEARCH_LOG.setLevel(level)
        SEARCH_LOG.removeHandler(handler)
        handler.close()


class LiveFlightsTest(unittest.TestCase):
    """Follow Google's current inventory through the three public tool calls."""

    def call_tool(self, session, name, **arguments):
        """Report which stage failed without printing tokens or entire responses."""
        print(f"Calling {name}", flush=True)
        with _search_trace() as trace:
            reply = handle_request({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }, session)
        lines = trace.getvalue().splitlines()
        for line in lines:
            print(f"[search] {line}", flush=True)
        if "error" in reply:
            if os.environ.get("GITHUB_ACTIONS") == "true":
                # Keep the check annotation on one line. Exclude arbitrary exception text.
                detail = " | ".join(dict.fromkeys(lines)).replace("%", "%25")
                detail = detail or "See the live test log."
                print(f"::error title=Live test failed at {name}::{detail}", flush=True)
            self.fail(f"{name}: {reply['error']['message']}")
        data = json.loads(reply["result"]["content"][0]["text"])
        self.assertEqual(data["currency"], "USD")
        self.assertEqual(data["price_scope"], "round-trip_all_passengers")
        return data

    def choose(self, data, token):
        """Prefer priced nonstops without depending on one carrier or flight number."""
        options = [item for item in data["flights"] if item.get(token) and item.get("price")]
        self.assertTrue(options, f"No priced itinerary with {token}")
        return min(options, key=lambda item: item["stops"])

    def test_round_trip_fares(self):
        """Fail if search, matching returns, or detailed fares stop working."""
        session = LookupSession()
        date = datetime.now(UTC).date() + timedelta(days=56)
        returning = date + timedelta(days=7)
        print(f"JFK to LAX, {date} to {returning}", flush=True)
        search = self.call_tool(
            session, "search_flights", origin="JFK", destination="LAX",
            date=date.isoformat(), return_date=returning.isoformat(),
        )
        outbound = self.choose(search, "return_search_token")
        returns = self.call_tool(
            session, "search_return_flights", selection_token=outbound["return_search_token"],
        )
        self.assertEqual(returns["selected_outbound"]["segments"], outbound["segments"])
        inbound = self.choose(returns, "booking_token")
        fares = self.call_tool(
            session, "get_booking_details", booking_token=inbound["booking_token"],
        )
        # A normal string comparison failure would include both itinerary URLs in CI.
        self.assertTrue(
            fares["booking_url"] == inbound["booking_url"],
            "The fare lookup returned a different itinerary URL",
        )
        self.assertTrue(any(
            fare["price"] and fare["book_with"] and fare["details_available"]
            and fare["fare_type"] and (fare["baggage"] or fare["seat_selection"])
            for fare in fares["booking_options"]
        ), "No priced fare tier with published baggage or seat terms")


if __name__ == "__main__":
    unittest.main()
