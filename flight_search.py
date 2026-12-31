"""Shared fast-flights v3 query and JSON conversion for the CLI and MCP server."""

from dataclasses import dataclass, replace
from datetime import datetime
from itertools import product
import json
import logging
from urllib.parse import urlsplit

import primp
from fast_flights.fetcher import URL
from fast_flights.model import Flights, SimpleDatetime
from fast_flights.parser import parse_js
from fast_flights.querying import Query
from selectolax.lexbor import LexborHTMLParser

from fare_currency import check_quote_currency, format_price
from flight_filters import filter_flights
from google_flights import (
    AccessError, ResponseError, callback_data, check_response, page_signals, payload_shape,
)
from request_controls import RequestLimitError, wait_for_request
from trip_search import pair_round_trip, validate_top_n
from search_options import METRO_AIRPORTS, SearchRequest
from flight_selection import (
    decode_selection, encode_selection, flight_url, raw_selection, selected_query,
)


# Only the opt-in smoke test streams these diagnostics to its console.
SEARCH_LOG = logging.getLogger("flights.search.diagnostics")


@dataclass
class _AlternateResultsQuery(Query):
    """Retry a query with a different Google Flights result view."""

    view: str | None = None

    def params(self):
        """Change the result view while keeping the selected flight and filters."""
        params = super().params()
        if self.view is None:
            del params["tfu"]
        else:
            params["tfu"] = self.view
        return params


def fetch_flights_html(query, client):
    """Check status before parsing the HTML."""
    wait_for_request()
    response = client.get(URL, params=query.params())
    if SEARCH_LOG.isEnabledFor(logging.DEBUG):
        path = urlsplit(response.url).path
        if path not in {"/travel/flights", "/travel/flights/search", "/sgsync"}:
            path = "other"
        SEARCH_LOG.debug("HTTP %d path=%s", response.status_code, path)
    check_response(response.url, response.status_code)
    return response.text


def _read_results(parser, selected, currency):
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


def _parse_page(html, selected, currency):
    parser = LexborHTMLParser(html)
    try:
        outbound, results = _read_results(parser, selected, currency)
    except ResponseError as error:
        signals = page_signals(parser)
        if SEARCH_LOG.isEnabledFor(logging.DEBUG):
            scripts = parser.css(r"script.ds\:1")
            SEARCH_LOG.debug(
                "html_bytes=%d ds:1_scripts=%d signals=%s",
                len(html.encode("utf-8")), len(scripts), ", ".join(signals) or "none",
            )
        if "unusual traffic" in signals or "captcha" in signals:
            raise AccessError(
                "Google reported unusual traffic or a CAPTCHA. Retry later."
            ) from error
        if "consent" in signals:
            raise AccessError("Google requested consent. Open Google Flights manually.") from error
        raise
    SEARCH_LOG.debug("Itineraries before filtering=%d", len(results))
    return parser, outbound, results


def _search_client():
    return primp.Client(
        impersonate="chrome_145", impersonate_os="macos", cookie_store=True,
        referer=True, timeout=12,
    )


def _fetch_page(query, selected=None):
    client = _search_client()
    attempts = (query, _AlternateResultsQuery(**vars(query), view="CgIIAA"),
                _AlternateResultsQuery(**vars(query)))
    failures = []
    for candidate in attempts:
        # Google sometimes keeps returning /sgsync on the same connection.
        # Give the session one retry, then use a fresh client for the last view.
        if len(failures) == 2:
            client = _search_client()
        view = candidate.params().get("tfu", "default")
        SEARCH_LOG.debug("Attempt %d/%d view=%s", len(failures) + 1, len(attempts), view)
        try:
            html = fetch_flights_html(candidate, client)
            return _parse_page(html, selected, candidate.currency)
        except AccessError as error:
            SEARCH_LOG.debug("Stopped: %s", error)
            raise
        except RequestLimitError:
            raise
        except ResponseError as error:
            reason = str(error)
        except (primp.RequestError, primp.DecodeError, primp.BodyError) as error:
            reason = f"transport failure ({type(error).__name__})"
        SEARCH_LOG.debug("Attempt failed: %s", reason)
        failures.append(f"{view}: {reason}")
        logging.warning("Flights response failed for view %s: %s", view, reason)
    raise ResponseError("Google Flights search failed after 3 attempts. " + " | ".join(failures))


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


def _result_with_selection(flight, raw, request, selected=None):
    result = _serialize_result(flight, raw)
    result["price"] = format_price(flight.price, request.currency)
    result["price_amount"] = flight.price
    try:
        _add_selection(result, raw, request, selected)
    except ValueError:
        result["selection_unavailable"] = True
    return result


def _search_route(request):
    parser, _, results = _fetch_page(request.query())
    # The v3 model omits Google's search-wide price assessment in the HTML.
    price_node = parser.css_first("span.gOatQ")
    current_price = price_node.text(strip=True).lower() if price_node else None
    if current_price not in {"low", "typical", "high"}:
        current_price = None
    flights = [_result_with_selection(flight, raw, request) for flight, raw in results]
    return filter_flights(flights, request), current_price


def _search_metro_airports(request):
    origins = sorted(METRO_AIRPORTS.get(request.origin, {request.origin}))
    destinations = sorted(METRO_AIRPORTS.get(request.destination, {request.destination}))
    flights = []
    successes = failures = 0
    # Keep fallback sequential so an access refusal stops the remaining requests.
    for origin, destination in product(origins, destinations):
        if origin == destination:
            continue
        try:
            route = replace(request, origin=origin, destination=destination)
            flights.extend(_search_route(route)[0])
            successes += 1
        except RequestLimitError:
            if not successes:
                raise
            failures += 1
            break
        except ResponseError:
            failures += 1
    if not successes:
        raise ResponseError("Google Flights returned errors for the metro airports.")
    # There is no cross-airport Google recommendation order.
    order = request if request.sort_by != "recommended" else replace(request, sort_by="price")
    return filter_flights(flights, order), bool(failures)


def search_flights(
    origin: str, destination: str, date: str, *, limit: int | None = None, top_n=None, **options,
) -> dict:
    """Return filtered journeys and optionally expand specific round-trip pairs."""
    request = SearchRequest(origin=origin, destination=destination, date=date, **options)
    if top_n is not None:
        validate_top_n(top_n, request.return_date)
    notes = request.notes()
    partial = False
    try:
        flights, current_price = _search_route(request)
    except RequestLimitError:
        raise
    except ResponseError:
        if request.origin not in METRO_AIRPORTS and request.destination not in METRO_AIRPORTS:
            raise
        flights, partial = _search_metro_airports(request)
        current_price = None
        notes.append("Google returned fares from individual airport pairs for this metro search.")
        if partial:
            notes.append("Google did not return flight data for every airport pair.")
    result = {
        "currency": request.currency,
        "current_price": current_price,
        "search": request.metadata(),
        "search_url": flight_url(request.query()),
        "price_scope": f"{request.trip_type}_all_passengers",
        "result_scope": "outbound_options" if request.return_date else "one_way_itineraries",
        "notes": notes, "flights": flights, "partial": partial,
    }
    if top_n is not None:
        result = pair_round_trip(result, top_n, limit=limit)
    result["flights"] = flights[:limit]
    return result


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


def search_return_flights(selection_token: str, *, limit: int | None = None) -> dict:
    """Retrieve return options priced together with one specific outbound selection."""
    request, selections = decode_selection(selection_token)
    if not request.return_date or len(selections) != 1:
        raise ValueError("Use a return_search_token from a round-trip outbound result")
    query = selected_query(request, selections)
    _, selected_outbound, results = _fetch_page(query, selections[0])
    flights = [
        _result_with_selection(flight, raw, request, selections)
        for flight, raw in results
    ]
    return {
        "currency": request.currency, "search": request.metadata(), "search_url": flight_url(query),
        "price_scope": "round-trip_all_passengers", "result_scope": "return_options",
        "selected_outbound": selected_outbound,
        "flights": filter_flights(flights, request, returning=True)[:limit],
        "notes": request.notes(return_options=True),
    }
