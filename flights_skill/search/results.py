"""Decode Google's flight records and format itineraries with continuation tokens."""

from datetime import datetime
import json
import logging
import re

from fast_flights.model import Flights, SimpleDatetime
from fast_flights.parser import parse_js

from ..currency import check_quote_currency, format_price
from ..google import SEARCH_LOG, ResponseError, callback_data, payload_shape
from .options import METRO_AIRPORTS
from .selection import encode_selection, flight_url, raw_selection, selected_query


def read_results(parser, selected, currency):
    """Validate the callback and pair upstream flights with their raw identifiers."""
    payload = callback_data(parser)
    if not isinstance(payload, list) or len(payload) < 8:
        raise ResponseError(
            "Google Flights returned an incomplete ds:1 payload. "
            f"Expected a list with at least 8 fields, got {payload_shape(payload)}"
        )
    if SEARCH_LOG.isEnabledFor(logging.DEBUG):
        SEARCH_LOG.debug("ds:1 %s", payload_shape(payload))
    if not any(payload[2:4]):
        raise ResponseError("Google Flights response contains no flight data (missing groups)")
    try:
        outbound = _selected_outbound(payload, selected) if selected else None
        return outbound, _parse_results(payload, currency)
    except ResponseError:
        raise
    except (IndexError, KeyError, TypeError, ValueError, OverflowError) as error:
        raise ResponseError("Google Flights returned incomplete itinerary data") from error


def _parse_results(payload: list, currency: str) -> list[tuple[Flights, list]]:
    # Preserve total duration and selectable flight identities omitted by the v3 model.
    raw_flights = []
    for section in payload[2:4]:
        if not section:
            continue
        for entry in section[0] or []:
            raw_flights.append(entry[0])
            fare = entry[1]
            if fare and len(fare) > 1:
                check_quote_currency(fare[1], currency)
    if not raw_flights:
        return []
    return list(zip(_parse_payload(payload), raw_flights, strict=True))


def _parse_payload(payload):
    # Give the upstream parser a consistent callback wrapper around the decoded JSON.
    return parse_js("data:" + json.dumps(payload) + ", sideChannel: {}")


def _local_datetime(value: SimpleDatetime) -> str:
    # v3 supplies airport-local dates and times, without a timezone or UTC offset.
    return datetime(*value.date, *value.time).isoformat(timespec="minutes")


def _duration(minutes: int) -> str:
    hours, remainder = divmod(minutes, 60)
    return f"{hours} hr {remainder} min" if hours else f"{remainder} min"


def _serialize_flight(flight: Flights, total_minutes: int) -> dict:
    if not flight.flights:
        raise ResponseError("Flight itinerary has no segments")
    # Exact type checking also rejects bool, which is an int subclass.
    if (
        type(total_minutes) is not int  # pylint: disable=unidiomatic-typecheck
        or total_minutes < sum(leg.duration for leg in flight.flights)
    ):
        raise ResponseError("Google Flights itinerary has an invalid total duration")

    segments = [
        {
            "origin": leg.from_airport.code,
            "destination": leg.to_airport.code,
            "departure": _local_datetime(leg.departure),
            "arrival": _local_datetime(leg.arrival),
            "duration_minutes": leg.duration,
        }
        for leg in flight.flights
    ]
    return {
        "name": ", ".join(flight.airlines),
        "duration": _duration(total_minutes),
        "duration_minutes": total_minutes,
        "departure": segments[0]["departure"],
        "arrival": segments[-1]["arrival"],
        "stops": len(segments) - 1,
        "segments": segments,
    }


def _serialize_result(flight, raw):
    try:
        result = _serialize_flight(flight, raw[9])
    except ResponseError:
        raise
    except (IndexError, TypeError, ValueError, OverflowError) as error:
        raise ResponseError("Google Flights returned invalid segment data") from error
    try:
        for segment, identity in zip(result["segments"], raw_selection(raw), strict=True):
            segment.update({
                "airline": identity["airline"], "flight_number": identity["flight_number"],
            })
    except ValueError:
        pass  # The basic result can still be shown when Google omits selectable identifiers.
    return result


def _add_selection(result, raw, request, selected=None):
    selections = [*(selected or []), raw_selection(raw)]
    token = encode_selection(request, selections)
    complete = len(selections) == (2 if request.return_date else 1)
    result["booking_token" if complete else "return_search_token"] = token
    result["booking_url" if complete else "return_search_url"] = (
        flight_url(selected_query(request, selections))
    )


def route_results(results, request, selected=None):
    """Exclude alternate routes and dates even when flight identifiers are missing."""
    origin, destination, date = request.origin, request.destination, request.date
    if selected:
        origin, destination, date = destination, origin, request.return_date
    origins = METRO_AIRPORTS.get(origin, {origin})
    destinations = METRO_AIRPORTS.get(destination, {destination})
    for flight, raw in results:
        result = _serialize_result(flight, raw)
        segments = result["segments"]
        start, end = segments[0]["origin"], segments[-1]["destination"]
        if not all(isinstance(code, str) and re.fullmatch("[A-Z]{3}", code)
                   for code in (start, end)):
            raise ResponseError("Google Flights returned an invalid airport code")
        if start not in origins or end not in destinations or result["departure"][:10] != date:
            continue
        result["price"] = format_price(flight.price, request.currency)
        result["price_amount"] = flight.price
        try:
            _add_selection(result, raw, request, selected)
        except ValueError:
            result["selection_unavailable"] = True
        yield result


def _selected_outbound(payload, expected_selection):
    try:
        outbound_raw = payload[1][0][2]
        if raw_selection(outbound_raw) != expected_selection:
            raise ValueError("Outbound selection did not match")
    except (IndexError, TypeError, ValueError) as error:
        raise ResponseError(
            "Google did not confirm the selected outbound; run a new search"
        ) from error
    # Reuse upstream's parser for the selected outbound with no independent fare attached.
    selected_payload = [None] * 8
    selected_payload[2] = [[[outbound_raw, None]]]
    selected_payload[7] = payload[7]
    outbound = _parse_payload(selected_payload)[0]
    return _serialize_result(outbound, outbound_raw)
