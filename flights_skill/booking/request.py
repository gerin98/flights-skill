"""Reconstruct the public selected-itinerary URL and GetBookingResults form offline."""

from dataclasses import dataclass
import json
from urllib.parse import urlencode

from ..google import location_filter
from ..search.options import PASSENGER_FIELDS
from ..search.selection import (
    decode_booking_token, flight_url, selected_query, selected_segment_fields,
)


@dataclass(frozen=True, repr=False)
class BookingRequest:
    """The itinerary-specific parts of a fare lookup, without browser session data."""

    itinerary_url: str
    body: bytes
    rpc_path = (
        "/_/FlightsFrontendUi/data/travel.frontend.flights.FlightsFrontendService/GetBookingResults"
    )


def _journey(leg, segments):
    selected = [selected_segment_fields(segment) for segment in segments]
    return [
        location_filter(leg.from_airport.airport), location_filter(leg.to_airport.airport),
        None, 0, None, None, leg.date, None, selected, None, None, None, None, None, 3,
    ]


def _compact(value):
    return json.dumps(value, separators=(",", ":"))


def prepare_booking_request(booking_token: str) -> BookingRequest:
    """Model selected flights, passengers, cabin and bags in the captured fare form.

    The URL retains native search filters. Their form fields have not been verified,
    so the offline body omits the basic economy exclusion and the price, time,
    carrier, stop and duration limits.
    """
    request, selections = decode_booking_token(booking_token)
    query = selected_query(request, selections)
    info = query.pb()
    passengers = [getattr(request, field) for field in PASSENGER_FIELDS]
    bags = None
    if info.HasField("baggage"):
        bags = [info.baggage.carry_on_bags, info.baggage.checked_bags]
    journeys = [
        _journey(leg, segments)
        for leg, segments in zip(info.data, selections, strict=True)
    ]
    # The URL carries the binary Info protobuf. The RPC uses a different,
    # positional message encoded as a JSON string inside a second JSON array.
    filters = [
        None, None, info.trip, None, [], info.seat, passengers, None, None,
        None, bags, None, None, journeys, None, None, None, 1,
    ]
    # A selected URL starts with empty context. The local MCP token stays local.
    payload = _compact([[], filters, None, 0])
    form = urlencode({"f.req": _compact([None, payload])}) + "&"
    return BookingRequest(flight_url(query), form.encode("ascii"))
