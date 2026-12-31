"""Synthetic Google Flights responses shared by offline tests."""

import json
from unittest.mock import patch

from flights_skill.search import transport


def mock_search_pages(test):
    """Inject a page fetch mock without initializing the native HTTP client."""
    with_fetch = patch.object(transport, "fetch_flights_html")(test)
    return patch.object(transport, "_search_client", new=lambda: None)(with_fetch)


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


def fare_html(name="Basic", price=830, seat="No seat selection", bag=None):
    """A small representative fare card including its accessibility-only bag price."""
    baggage = bag or (
        '<span class="HeMQ4">First checked bag costs 150 US dollars</span>'
        '<span aria-hidden="true">1st checked bag: $150</span>'
    )
    return f'''<div><div><h3 class="DllrY">{name}</h3></div>
        <span class="hEkLUb">{seat}</span><span class="hEkLUb">No refunds</span>
        <ul jsname="vNB5le"><li>1 free carry-on</li><li>{baggage}</li></ul>
        <button aria-label="Continue to book with Delta, {name} for {price} US dollars">
        Continue</button></div>'''
