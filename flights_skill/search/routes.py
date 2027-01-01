"""Look up outbound and return flights, including fallback to individual airports."""

from dataclasses import replace
from itertools import product

from ..google import ResponseError
from ..session import RequestLimitError
from .filters import filter_flights, filter_quotes
from .options import METRO_AIRPORTS, SearchRequest
from .results import route_results
from .selection import decode_selection, flight_url, selected_query
from .transport import fetch_page


def _search_route(request):
    parser, _, results = fetch_page(request.query())
    # The v3 model omits Google's search-wide price assessment in the HTML.
    price_node = parser.css_first("span.gOatQ")
    current_price = price_node.text(strip=True).lower() if price_node else None
    if current_price not in {"low", "typical", "high"}:
        current_price = None
    return list(route_results(results, request)), current_price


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
    return flights, bool(failures)


def _quotes(flights, request, *, returning=False, partial=False, limit=None):
    matches, unpriced, unverified = filter_quotes(flights, request, returning=returning)
    notes = request.notes(return_options=returning)
    if unverified:
        partial = True
        notes.append("Some flights lacked the carrier or layover data needed to check filters.")
    if unpriced:
        notes.append("Google did not quote a price for every matching flight.")
    if any(f.get("selection_unavailable") for f in matches):
        partial = True
        notes.append("Some matching flights lacked the details needed to select an itinerary.")
    return {
        "flights": matches[:limit], "notes": notes, "unpriced_count": unpriced,
        "partial": partial or bool(unpriced),
    }


def search_outbounds(request: SearchRequest) -> dict:
    """Return all matching outbound options before pairing or display limits."""
    try:
        flights, current_price = _search_route(request)
        quotes = _quotes(flights, request)
    except RequestLimitError:
        raise
    except ResponseError:
        if request.origin not in METRO_AIRPORTS and request.destination not in METRO_AIRPORTS:
            raise
        flights, partial = _search_metro_airports(request)
        current_price = None
        # There is no cross-airport Google recommendation order.
        order = request if request.sort_by != "recommended" else replace(request, sort_by="price")
        quotes = _quotes(flights, order, partial=partial)
        notes = quotes["notes"]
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
        **quotes,
    }


def search_return_flights(selection_token: str, *, limit: int | None = None) -> dict:
    """Retrieve return options priced together with one specific outbound selection."""
    request, selections = decode_selection(selection_token)
    if not request.return_date or len(selections) != 1:
        raise ValueError("Use a return_search_token from a round-trip outbound result")
    query = selected_query(request, selections)
    _, selected_outbound, results = fetch_page(query, selections[0])
    # The confirmed outbound has no standalone price. The return quotes below
    # are the totals to compare to the budget.
    if not filter_flights([selected_outbound], replace(request, max_price=None)):
        raise ResponseError("The confirmed outbound no longer matches the filters. Search again.")
    flights = route_results(results, request, selections)
    return {
        "currency": request.currency, "search": request.metadata(), "search_url": flight_url(query),
        "price_scope": "round-trip_all_passengers", "result_scope": "return_options",
        "selected_outbound": selected_outbound,
        **_quotes(flights, request, returning=True, limit=limit),
    }
