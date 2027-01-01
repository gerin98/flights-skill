"""Compare fares from regular route searches for a region or an explicit airport list."""

import re

from ..google import ResponseError
from ..session import RequestLimitError
from .options import METRO_AIRPORTS, SEARCH_PROPERTIES, SearchRequest
from .trips import has_price, search_flights


# Each airport costs a separate route search. Keep the lists short and predictable.
REGIONS = {
    "ANYWHERE": ("JFK", "LHR", "HND", "GRU", "SYD"),
    "AFRICA": ("CAI", "CMN", "NBO", "JNB", "ACC"),
    "ASIA": ("HND", "SIN", "BKK", "DEL", "ICN"),
    "EUROPE": ("LHR", "CDG", "MAD", "FCO", "AMS"),
    "NORTH_AMERICA": ("JFK", "LAX", "YYZ", "MEX", "MIA"),
    "OCEANIA": ("SYD", "MEL", "AKL", "BNE", "NAN"),
    "SOUTH_AMERICA": ("GRU", "BOG", "LIM", "SCL", "EZE"),
    "SOUTHERN_EUROPE": ("LIS", "MAD", "BCN", "FCO", "ATH"),
}
_FILTERS = ("return_date", "adults", "cabin", "currency", "max_stops",
            "max_price", "max_duration_minutes")
EXPLORE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["origin", "date"],
    "properties": {
        **{name: SEARCH_PROPERTIES[name] for name in ("origin", "date", *_FILTERS)},
        "destination": {
            "type": "string", "enum": list(REGIONS), "default": "ANYWHERE",
            "description": "Compare a fixed list of airports. " + " ".join(
                f"{region} covers {', '.join(codes)}." for region, codes in REGIONS.items()
            ),
        },
        "candidates": {
            "type": "array", "items": {"type": "string", "pattern": "^[A-Za-z]{3}$"},
            "minItems": 1, "maxItems": 5, "uniqueItems": True,
            "description": "Compare only these airport codes instead of a regional list.",
        },
        "limit": {
            "type": "integer", "minimum": 1, "maximum": 50, "default": 10,
            "description": "Maximum destinations to display after comparing all airports.",
        },
    },
}


def _airport(code):
    if not isinstance(code, str) or not re.fullmatch("[A-Za-z]{3}", code):
        raise ValueError("Explore requires three-letter airport or metro codes")
    return code.upper()


def region_airports(origin, region):
    """Expand a region, skipping any airport included in the origin."""
    excluded = METRO_AIRPORTS.get(origin, {origin})
    airports = [code for code in REGIONS[region] if code not in excluded]
    if not airports:
        raise ValueError("Choose a region with an airport outside the origin")
    return airports


def _airports(origin, region, candidates):
    if candidates is None:
        return region_airports(origin, region)
    if region != "ANYWHERE" or not isinstance(candidates, list) or not 1 <= len(candidates) <= 5:
        raise ValueError("Supply 1 to 5 candidate airports without a destination region")
    airports = [_airport(code) for code in candidates]
    if len(set(airports)) != len(airports) or origin in airports:
        raise ValueError("Choose unique candidates different from the origin")
    return airports


def _compare_airports(search, airports):
    rows = []
    failed = []
    incomplete = []
    for index, code in enumerate(airports):
        # A follow-up MCP search displays only ten options. Show low fares first.
        arguments = {**search, "destination": code, "sort_by": "price"}
        try:
            result = search_flights(**arguments)
        except RequestLimitError:
            if len(failed) == index:
                raise
            failed.extend(airports[index:])
            break
        except ResponseError:
            failed.append(code)
            continue
        fares = [
            f for f in result["flights"] if has_price(f) and not f.get("selection_unavailable")
        ]
        if result.get("partial") or (result["flights"] and not fares):
            incomplete.append(code)
        if fares:
            best = min(fares, key=lambda f: f["price_amount"])
            rows.append({
                "destination": code, "airline_name": best["name"], "price": best["price"],
                "price_amount": best["price_amount"], "stops": best["stops"],
                "duration_minutes": best["duration_minutes"], "search_url": result["search_url"],
                "search_arguments": arguments,
            })
    if len(failed) == len(airports):
        raise ResponseError("All candidate searches failed")
    rows.sort(key=lambda row: (row["price_amount"], row["destination"]))
    return rows, failed, incomplete


def search_explore(origin, date, *, destination="ANYWHERE", candidates=None, limit=10, **options):
    """Rank the cheapest selectable quote from each airport in the comparison."""
    unknown = set(options).difference(_FILTERS)
    if unknown:
        raise ValueError(f"Unsupported Explore options: {', '.join(sorted(unknown))}")
    if not isinstance(destination, str) or destination.upper() not in REGIONS:
        raise ValueError(f"Choose an Explore region: {', '.join(REGIONS)}")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        raise ValueError("Invalid limit for Explore")
    region = destination.upper()
    airports = _airports(_airport(origin), region, candidates)
    # The common route options are identical for every destination.
    request = SearchRequest(origin=origin, destination=airports[0], date=date, **options)
    search = {key: getattr(request, key) for key in ("origin", "date", *_FILTERS)
              if getattr(request, key) is not None}
    rows, failed, incomplete = _compare_airports(search, airports)
    notes = [
        f"The comparison covers only {', '.join(airports)}.",
        "Use search_arguments with search_flights to confirm the fare and itinerary.",
    ]
    if request.return_date:
        notes.append(
            "These are round-trip estimates. Stop and duration details describe "
            "the outbound. Select a return to verify its terms."
        )
    if failed:
        notes.append(f"Searches failed or could not finish for {', '.join(failed)}.")
    if incomplete:
        notes.append(f"Some fares or itinerary details were missing for {', '.join(incomplete)}.")
    return {
        "source": "Google Flights", "currency": request.currency, "notes": notes,
        "result_scope": "region_airports" if candidates is None else "candidates",
        "search": {**search, "destination": region} if candidates is None
                  else {**search, "candidates": airports},
        "airports": airports, "failed_candidates": failed, "partial_candidates": incomplete,
        "partial": bool(failed or incomplete),
        "destinations": rows[:limit],
    }
