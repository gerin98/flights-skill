"""Compare fresh, selectable fares with previous checks for the same trip."""

from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
import json

from .google import ResponseError
from .history import read_history, record_prices
from .search.explore import REGIONS, region_airports
from .search.filters import window_minutes
from .search.options import SEARCH_SCHEMA, SEARCH_PROPERTIES, SearchRequest
from .search.trips import TOP_N_PROPERTY, has_price, search_itineraries, validate_top_n
from .session import RequestLimitError


_TRIP = {
    **{k: v for k, v in SEARCH_PROPERTIES.items() if k not in {"max_price", "sort_by"}},
    "destination": {
        "type": "string",
        "description": "Airport, metro code or fixed airport list. Regions: " + ", ".join(REGIONS),
    },
    "top_n": {
        **TOP_N_PROPERTY,
        "description": TOP_N_PROPERTY["description"] + " Defaults to 2 for round trips.",
    },
}
TRACK_SCHEMA = {
    **SEARCH_SCHEMA, "properties": {
        **_TRIP,
        "max_price": {
            **SEARCH_PROPERTIES["max_price"],
            "description": "Only alert at or below this total. Track higher fares too.",
        },
        "min_drop": {
            "type": "integer", "minimum": 1, "default": 1,
            "description": "Minimum decrease from the baseline or last alert in currency units.",
        },
    },
}
HISTORY_SCHEMA = {
    **SEARCH_SCHEMA, "properties": {
        **_TRIP,
        "limit": {
            "type": "integer", "minimum": 1, "maximum": 100, "default": 30,
            "description": "How many recent checks to show per destination.",
        },
    },
}


def _key(request, top_n):
    # Hash only normalized trip criteria. Never persist itinerary links or tokens.
    criteria = {**request.metadata(), "top_n": top_n}
    for name, value in criteria.items():
        if isinstance(value, list):
            criteria[name] = sorted(value)
        elif name.endswith("_window"):
            criteria[name] = window_minutes(value)
    return sha256(json.dumps(criteria, sort_keys=True).encode()).hexdigest()


def _watches(origin, destination, date, *, top_n=None, **options):
    if isinstance(destination, str) and destination.upper() in REGIONS:
        if not isinstance(origin, str):
            raise ValueError("origin must be an airport or metro code")
        airports = region_airports(origin.upper(), destination.upper())
    else:
        airports = [destination]
    request = SearchRequest(origin=origin, destination=airports[0], date=date, **options)
    if top_n is None and request.return_date:
        top_n = 2
    if top_n is not None:
        validate_top_n(top_n, request.return_date)
    # Record offers above the alert ceiling so a drop into budget can be detected.
    requests = [replace(request, destination=code, max_price=None, sort_by="price")
                for code in airports]
    return {_key(route, top_n): route for route in requests}, top_n


def _check(request, top_n):
    result = search_itineraries(request, top_n=top_n)
    if result["currency"] != request.currency:
        raise ResponseError("Returned prices use another currency")
    if result["partial"] or "cache_age_seconds" in result:
        return {"status": "incomplete", "partial": True}
    # An outbound estimate is never a confirmed round trip.
    fares = result["pairs"] if request.return_date else result["flights"]
    if not fares:
        return {"status": "no_match"}
    if any(not has_price(f) or f["price_amount"] <= 0 or not f.get("booking_url")
           or not f.get("booking_token") for f in fares):
        return {"status": "incomplete", "partial": True}
    best = min(fares, key=lambda f: f["price_amount"])
    return {k: v for k, v in best.items() if k != "booking_token"}


def _lookup(watches, top_n):
    checks = {}
    exhausted = False
    for key, request in watches.items():
        # Direct searches can overlap a regional check of the same airport.
        checked_at = datetime.now(UTC).isoformat(timespec="microseconds")
        try:
            if exhausted:
                raise RequestLimitError("Request limit reached. Narrow the search and try again.")
            quote = _check(request, top_n)
        except ResponseError as error:
            exhausted = isinstance(error, RequestLimitError)
            quote = {"partial": True, "status": "failed", "error": str(error)}
        checks[key] = {"destination": request.destination, "should_notify": False,
                       "partial": False, "checked_at": checked_at, **quote}
    if all(item.get("status") == "failed" for item in checks.values()):
        raise ResponseError(next(iter(checks.values()))["error"])
    return checks


def _result(watches, top_n, checks):
    request = next(iter(watches.values()))
    search = request.metadata()
    del search["destination"], search["sort_by"]
    return {
        "search": {**search, "top_n": top_n}, "currency": request.currency,
        "price_scope": f"{request.trip_type}_all_passengers", "checks": list(checks.values()),
    }


def track_prices(origin, destination, date, *, min_drop=1, **options):
    """Fetch live quotes and return a one-time decision for each complete route."""
    if isinstance(min_drop, bool) or not isinstance(min_drop, int) or min_drop < 1:
        raise ValueError("min_drop must be a positive integer")
    watches, top_n = _watches(origin, destination, date, **options)
    checks = _lookup(watches, top_n)
    quotes = {key: (check["checked_at"], check["price_amount"])
              for key, check in checks.items() if "price_amount" in check}
    policy = {"min_drop": min_drop, "max_price": options.get("max_price")}
    for key, decision in record_prices(quotes, **policy).items():
        checks[key].update(decision)
    return {
        **_result(watches, top_n, checks), **policy,
        "partial": any(item["partial"] for item in checks.values()),
        "should_notify": any(item["should_notify"] for item in checks.values()),
    }


def get_price_history(origin, destination, date, *, limit=30, **options):
    """Inspect observations for the same filters without fetching or changing prices."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError("limit must be an integer between 1 and 100")
    watches, top_n = _watches(origin, destination, date, **options)
    history = read_history(watches, limit)
    checks = {key: {"destination": request.destination, "observations": history[key]}
              for key, request in watches.items()}
    return _result(watches, top_n, checks)
