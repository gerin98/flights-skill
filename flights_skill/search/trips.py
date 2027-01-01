"""Compare nearby departure dates and optionally match returns to specific outbounds."""

from datetime import date as Date, timedelta
from math import isfinite

from ..google import ResponseError
from ..session import RequestLimitError
from .options import SEARCH_PROPERTIES, SEARCH_SCHEMA, SearchRequest, parse_date
from .routes import search_outbounds, search_return_flights


MAX_SEARCH_DAYS = 14
TOP_N_PROPERTY = {
    "type": "integer", "minimum": 1, "maximum": 10,
    "description": (
        "For round trips, look up matching returns for up to this many of the cheapest "
        "selectable outbounds and rank the resulting pairs by total price."
    ),
}
FLIGHTS_SCHEMA = {
    **SEARCH_SCHEMA,
    "properties": {**SEARCH_PROPERTIES, "top_n": TOP_N_PROPERTY},
}
DATES_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["origin", "destination", "start_date", "end_date"],
    "properties": {
        **{name: prop for name, prop in SEARCH_PROPERTIES.items()
           if name not in {"date", "return_date"}},
        "return_departure_window": {
            **SEARCH_PROPERTIES["return_departure_window"],
            "description": "Local departure window for returns. Requires trip_duration.",
        },
        "start_date": {"type": "string", "description": "First departure date (YYYY-MM-DD)"},
        "end_date": {
            "type": "string",
            "description": (
                f"Last departure date (YYYY-MM-DD), up to {MAX_SEARCH_DAYS} days inclusive"
            ),
        },
        "trip_duration": {
            "type": "integer", "minimum": 1,
            "description": "Number of nights until the return flight. Omit for a one-way trip.",
        },
    },
}


def search_flights(
    origin: str, destination: str, date: str, *, limit: int | None = None, top_n=None, **options,
) -> dict:
    """Return filtered journeys and optionally expand specific round-trip pairs."""
    request = SearchRequest(origin=origin, destination=destination, date=date, **options)
    return search_itineraries(request, top_n=top_n, limit=limit)


def search_itineraries(request, *, top_n=None, limit=None):
    """Run a validated route search and expand returns before any display limit."""
    if top_n is not None:
        validate_top_n(top_n, request.return_date)
    result = search_outbounds(request)
    if top_n is not None:
        result = pair_round_trip(result, top_n, limit=limit)
    result["flights"] = result["flights"][:limit]
    return result


def _departure_dates(start_date, end_date, duration):
    start = parse_date(start_date, "start_date")
    end = parse_date(end_date, "end_date")
    count = (end - start).days + 1
    if count <= 0:
        raise ValueError("end_date must be on or after start_date")
    if count > MAX_SEARCH_DAYS:
        raise ValueError(f"Compare at most {MAX_SEARCH_DAYS} departure dates at a time")
    if duration is not None:
        if isinstance(duration, bool) or not isinstance(duration, int) or duration < 1:
            raise ValueError("trip_duration must be a positive integer number of nights")
        if duration > (Date.max - end).days:
            raise ValueError("trip_duration would produce an invalid return date")
    days = (start + timedelta(days=offset) for offset in range(count))
    return [
        (day.isoformat(), (day + timedelta(days=duration)).isoformat() if duration else None)
        for day in days
    ]


def has_price(flight):
    """Check for a usable numeric fare before ranking an itinerary."""
    amount = flight.get("price_amount")
    return (
        isinstance(amount, int) and not isinstance(amount, bool) and amount >= 0
        or isinstance(amount, float) and isfinite(amount) and amount >= 0
    )


def _usable(flight, stage):
    return has_price(flight) and bool(flight.get(f"{stage}_token") and flight.get(f"{stage}_url"))


def _date_results(request, departures, options):
    results = {"dates": [], "failed_dates": [], "empty_dates": [],
               "unavailable_dates": [], "partial_dates": []}
    stage = "return_search" if request.return_date else "booking"
    for index, (date, returning) in enumerate(departures):
        try:
            data = search_flights(
                request.origin, request.destination, date, return_date=returning, **options,
            )
            if data["currency"] != request.currency:
                raise ResponseError("Returned prices use another currency")
        except RequestLimitError as error:
            results["failed_dates"].extend(
                {"date": day, "return_date": end, "error": str(error)}
                for day, end in departures[index:]
            )
            break
        except ResponseError as error:
            results["failed_dates"].append({"date": date, "return_date": returning,
                                            "error": str(error)})
            continue
        if not data["flights"] and not data.get("unpriced_count"):
            key = "partial_dates" if data.get("partial") else "empty_dates"
            results[key].append(date)
            continue
        best = min(
            (f for f in data["flights"] if _usable(f, stage)),
            key=lambda f: f["price_amount"], default=None,
        )
        if best is None:
            results["unavailable_dates"].append(date)
            continue
        if data.get("partial"):
            results["partial_dates"].append(date)
        results["dates"].append({
            **best, "date": date, "return_date": returning,
            "currency": data["currency"], "search_url": data["search_url"],
        })
    results["dates"].sort(key=lambda item: item["price_amount"])
    return results


def search_dates(origin, destination, start_date, end_date, *, trip_duration=None, **options):
    """Return the cheapest selectable fare per departure day in an inclusive range."""
    unknown = set(options) - DATES_SCHEMA["properties"].keys()
    if unknown:
        raise ValueError(f"Unsupported date search options: {', '.join(sorted(unknown))}")
    if options.get("return_departure_window") is not None and trip_duration is None:
        raise ValueError("return_departure_window requires trip_duration")
    departures = _departure_dates(start_date, end_date, trip_duration)
    request = SearchRequest(
        origin=origin, destination=destination, date=start_date, return_date=departures[0][1],
        **options,
    )
    search = request.metadata()
    del search["date"], search["return_date"]
    search.update(start_date=start_date, end_date=end_date, trip_duration=trip_duration)
    results = _date_results(request, departures, options)
    if len(results["failed_dates"]) == len(departures):
        raise ResponseError("All departure dates failed. " + results["failed_dates"][0]["error"])
    notes = request.notes()
    notes.append("Each date shows the cheapest selectable fare found, ranked by price.")
    partial = any(results[key] for key in ("failed_dates", "unavailable_dates", "partial_dates"))
    if partial:
        notes.append("Some dates have incomplete data. Empty dates had no matching flights.")
    return {
        "search": search, "currency": request.currency,
        "price_scope": f"{request.trip_type}_all_passengers",
        "result_scope": "departure_dates", "notes": notes, "partial": partial, **results,
    }


def validate_top_n(value, return_date):
    """Check explicit return expansion requests before any search."""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10:
        raise ValueError("top_n must be an integer between 1 and 10")
    if not return_date:
        raise ValueError("top_n requires a return_date")


def _cheapest_outbounds(flights, top_n):
    candidates = (f for f in flights if has_price(f) and f.get("return_search_token"))
    distinct = {}
    for flight in sorted(candidates, key=lambda f: f["price_amount"]):
        distinct.setdefault(flight["return_search_token"], flight)
        if len(distinct) == top_n:
            break
    return distinct


def _journey(flight):
    # Keep the combined fare and booking identifiers only at the pair level.
    return {key: value for key, value in flight.items()
            if key not in {"price", "price_amount", "booking_token", "booking_url"}}


def _return_pairs(returns):
    for inbound in returns["flights"]:
        if _usable(inbound, "booking"):
            yield {
                "outbound": _journey(returns["selected_outbound"]), "inbound": _journey(inbound),
                "price": inbound["price"], "price_amount": inbound["price_amount"],
                "currency": returns["currency"], "booking_token": inbound["booking_token"],
                "booking_url": inbound["booking_url"],
            }


def pair_round_trip(result, top_n, *, limit=None):
    """Add bookable pairs while keeping the original outbound search options."""
    validate_top_n(top_n, result["search"].get("return_date"))
    outbounds = _cheapest_outbounds(result["flights"], top_n)
    pairs = []
    failed = []
    checked = 0
    partial_returns = False
    for token, outbound in outbounds.items():
        checked += 1
        try:
            returns = search_return_flights(token)
            if returns["currency"] != result["currency"]:
                raise ResponseError("Returned prices use another currency")
        except ResponseError as error:
            failed.append({"return_search_url": outbound.get("return_search_url"),
                           "error": str(error)})
            if isinstance(error, RequestLimitError):
                break
            continue
        partial_returns |= bool(returns.get("partial"))
        pairs.extend(_return_pairs(returns))
    # The same selection can occur at more than one price. Keep its lowest fare.
    distinct = {}
    for pair in sorted(pairs, key=lambda p: p["price_amount"]):
        distinct.setdefault(pair["booking_token"], pair)
    notes = [*result["notes"], (
        "The flights list shows outbound options. Each price in pairs covers both journeys "
        "for all passengers. Only the cheapest selectable outbound options were checked."
    )]
    if failed:
        notes.append(
            f"Return lookups failed for {len(failed)} of {checked} outbound options checked."
        )
    if partial_returns:
        notes.append("Some matching returns lacked a price or a complete itinerary link.")
    if checked < len(outbounds):
        notes.append("Request limit reached before all selected outbounds could be checked.")
    if not pairs:
        notes.append("No priced pair with a complete booking link was available.")
    return {
        **result, "notes": notes, "pairs": list(distinct.values())[:limit],
        "partial": bool(failed or partial_returns or result.get("partial")),
        "pairing": {"top_n": top_n, "outbounds_checked": checked,
                    "failed_outbounds": failed},
    }
