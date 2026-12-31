"""Look up outbound and return flights, including fallback to individual airports."""

from dataclasses import replace
from itertools import product

from ..google import ResponseError
from ..session import RequestLimitError
from .filters import filter_flights
from .options import METRO_AIRPORTS, SearchRequest
from .results import result_with_selection
from .selection import decode_selection, flight_url, selected_query
from .transport import fetch_page


def _search_route(request):
    parser, _, results = fetch_page(request.query())
    # The v3 model omits Google's search-wide price assessment in the HTML.
    price_node = parser.css_first("span.gOatQ")
    current_price = price_node.text(strip=True).lower() if price_node else None
    if current_price not in {"low", "typical", "high"}:
        current_price = None
    flights = [result_with_selection(flight, raw, request) for flight, raw in results]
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


def search_outbounds(request: SearchRequest) -> dict:
    """Return all matching outbound options before pairing or display limits."""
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
    return {
        "currency": request.currency,
        "current_price": current_price,
        "search": request.metadata(),
        "search_url": flight_url(request.query()),
        "price_scope": f"{request.trip_type}_all_passengers",
        "result_scope": "outbound_options" if request.return_date else "one_way_itineraries",
        "notes": notes, "flights": flights, "partial": partial,
    }


def search_return_flights(selection_token: str, *, limit: int | None = None) -> dict:
    """Retrieve return options priced together with one specific outbound selection."""
    request, selections = decode_selection(selection_token)
    if not request.return_date or len(selections) != 1:
        raise ValueError("Use a return_search_token from a round-trip outbound result")
    query = selected_query(request, selections)
    _, selected_outbound, results = fetch_page(query, selections[0])
    flights = [
        result_with_selection(flight, raw, request, selections)
        for flight, raw in results
    ]
    return {
        "currency": request.currency, "search": request.metadata(), "search_url": flight_url(query),
        "price_scope": "round-trip_all_passengers", "result_scope": "return_options",
        "selected_outbound": selected_outbound,
        "flights": filter_flights(flights, request, returning=True)[:limit],
        "notes": request.notes(return_options=True),
    }
