"""Find priced Google Flights destinations or compare a short airport list."""

import json
import math
import re
from urllib.parse import urlencode

from fast_flights.querying import SEAT_LOOKUP, TRIP_LOOKUP
import primp

from fare_currency import CURRENCIES, check_quote_currency, format_price
from flight_search import search_flights
from google_flights import AccessError, ResponseError
from request_controls import RequestLimitError, wait_for_request
from search_options import CABINS, SEARCH_PROPERTIES, _date


_URL = (
    "https://www.google.com/_/FlightsFrontendUi/data/"
    "travel.frontend.flights.FlightsFrontendService/GetExploreDestinations"
)
# Google place IDs. The two supported metro codes match the selected-flight form.
# https://github.com/punitarani/fli/blob/main/fli/models/google_flights/explore.py
_METROS = {"NYC": "/m/02_286", "PAR": "/m/05qtj"}
REGIONS = {
    "ANYWHERE": "/m/02j71", "AFRICA": "/m/0dg3n1", "ASIA": "/m/0j0k",
    "EUROPE": "/m/02j9z", "NORTH_AMERICA": "/m/059g4", "OCEANIA": "/m/05nrg",
    "SOUTH_AMERICA": "/m/06n3y", "SOUTHERN_EUROPE": "/m/0250wj",
}
_FILTERS = ("return_date", "adults", "cabin", "currency", "max_stops",
            "max_price", "max_duration_minutes")
EXPLORE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["origin", "date"],
    "properties": {
        **{name: SEARCH_PROPERTIES[name] for name in ("origin", "date", *_FILTERS)},
        "destination": {
            "type": "string", "enum": list(REGIONS), "default": "ANYWHERE",
            "description": "Destination region. Regional round trips require 1 to 23 nights.",
        },
        "candidates": {
            "type": "array", "items": {"type": "string", "pattern": "^[A-Za-z]{3}$"},
            "minItems": 1, "maxItems": 5, "uniqueItems": True,
            "description": "Compare only these airport codes instead of exploring a region.",
        },
        "limit": {
            "type": "integer", "minimum": 1, "maximum": 50, "default": 10,
            "description": "Maximum number of destinations, cheapest first.",
        },
    },
}


def _airport(code):
    if not isinstance(code, str) or not re.fullmatch("[A-Za-z]{3}", code):
        raise ValueError("Explore requires three-letter airport or metro codes")
    return code.upper()


def _validate(search, limit):
    departure = _date(search["date"], "date")
    returning = search.get("return_date")
    nights = (_date(returning, "return_date") - departure).days if returning is not None else None
    if nights is not None and nights < 0:
        raise ValueError("return_date must be on or after date")
    if search["cabin"] not in CABINS:
        raise ValueError("Unknown cabin class")
    currency = search["currency"]
    if not isinstance(currency, str) or currency.upper() not in CURRENCIES:
        raise ValueError("Unsupported currency")
    search["currency"] = currency.upper()
    for name, value in {**search, "limit": limit}.items():
        field = EXPLORE_SCHEMA["properties"][name]
        if field["type"] != "integer":
            continue
        if value is None and name.startswith("max_"):
            continue
        if (isinstance(value, bool) or not isinstance(value, int)
                or not field["minimum"] <= value <= field["maximum"]):
            raise ValueError(f"Invalid {name} for Explore")
    return nights


def _explore_body(search, region, nights):
    # The Explore filter has one geographic slice. Pin the trip length so a
    # round-trip request cannot silently become a flexible one-way quote.
    origin = search["origin"]
    place = [_METROS[origin], 4] if origin in _METROS else [origin, 0]
    stops = search.get("max_stops")
    # The map offers three stop limits. Apply larger limits only after decoding.
    stop_filter = stops + 1 if stops in (0, 1, 2) else 0
    duration = search.get("max_duration_minutes")
    route = [
        [[place]], [[[REGIONS[region], 6]]], [4, 23, nights, nights] if nights else None,
        stop_filter, None, None, search["date"],
        [duration] if duration else None,
    ]
    filters = [None] * 26
    filters[2] = TRIP_LOOKUP["round-trip" if nights else "one-way"]
    filters[4:7] = [[], SEAT_LOOKUP[search["cabin"]], [search["adults"], 0, 0, 0]]
    if search.get("max_price") is not None:
        filters[7] = [None, search["max_price"]]
    filters[13] = [route]
    filters[17] = filters[24] = filters[25] = 1
    # The final pair specifies a map viewport and a filter change.
    message = [[], None, None, filters, None, 1, None, 0, None, 0, [447, 712], 3]
    encoded = json.dumps(message, separators=(",", ":"))
    return urlencode({"f.req": json.dumps([None, encoded], separators=(",", ":"))}).encode()


def _fetch_explore(search, region, nights):
    body = _explore_body(search, region, nights)
    wait_for_request()
    try:
        response = primp.Client(timeout=15).post(
            _URL, params={"hl": "en", "curr": search["currency"]}, content=body,
            headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
            follow_redirects=False,
        )
        status = response.status_code
        if 300 <= status < 400 or status in (403, 429):
            raise AccessError(f"Google Explore redirected or blocked the request (HTTP {status}).")
        if status != 200:
            raise ResponseError(f"Google Explore returned HTTP {status}")
        return response.text
    except primp.PrimpError as error:
        raise ResponseError(f"Explore request failed ({type(error).__name__})") from error


def _at(row, *indexes):
    for index in indexes:
        if not isinstance(row, list) or index >= len(row):
            return None
        row = row[index]
    return row


def _chunks(text):
    # A response can have multiple newline-delimited JSON arrays, interleaved
    # with length headers. Only the wrb.fr rows carry Explore data.
    if "unusual traffic" in text.lower() or "consent.google.com" in text[:1024]:
        raise AccessError("Google Explore access blocked. Retry later.")
    try:
        for line in text.split("\n"):
            if not line.lstrip().startswith("["):
                continue
            for row in json.loads(line):
                if _at(row, 0) != "wrb.fr":
                    continue
                data = _at(row, 2)
                if not isinstance(data, str):
                    status = _at(row, 5, 0)
                    code = f" (code {status})" if isinstance(status, int) else ""
                    raise ResponseError(f"Google Explore returned an error{code}")
                yield json.loads(data)
    except json.JSONDecodeError as error:
        raise ResponseError("Malformed Google Explore data") from error


def _matches(row, search):
    """Use None to distinguish incomplete quotes from a known filter mismatch."""
    if row is None:
        return None
    for name, key in (("price_amount", "max_price"), ("stops", "max_stops"),
                      ("duration_minutes", "max_duration_minutes")):
        maximum = search.get(key)
        if maximum is None:
            continue
        if row[name] is None:
            return None
        if row[name] > maximum:
            return False
    return True


def _records(chunk, field):
    rows = _at(chunk, field, 0)
    if rows is not None and not isinstance(rows, list):
        raise ResponseError("Invalid Explore records")
    return rows or []


def _place_id(record):
    key = _at(record, 0)
    return key if isinstance(key, str) and key.startswith(("/m/", "/g/")) else None


def _number(value, minimum=0):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if value >= minimum else None


def _count(value, minimum=0):
    return value if isinstance(value, int) and _number(value, minimum) is not None else None


def _quote_row(quote, place, search):
    code = _at(quote, 6, 5)
    amount = _number(_at(quote, 1, 0, 1))
    if not isinstance(code, str) or not re.fullmatch("[A-Z]{3}", code) or code == search["origin"]:
        return None
    if amount is None or not place or _at(place, 11) != search["date"]:
        return None
    check_quote_currency(_at(quote, 1, 1), search["currency"])
    return {
        "name": place[2], "country": _at(place, 4), "destination": code,
        "price_amount": amount, "price": format_price(amount, search["currency"]),
        "airline": _at(quote, 6, 0), "airline_name": _at(quote, 6, 1),
        "stops": _count(_at(quote, 6, 2)), "duration_minutes": _count(_at(quote, 6, 3), 1),
    }


def _decode_explore(text, search):
    # Name and price records may arrive separately, in either order. Match
    # them by Google's place identifier rather than position or city name.
    places, quotes = {}, []
    for chunk in _chunks(text):
        for place in _records(chunk, 3):
            if _place_id(place) and isinstance(_at(place, 2), str):
                places[place[0]] = place
        quotes.extend(_records(chunk, 4))
    if not any(_place_id(quote) in places for quote in quotes):
        raise ResponseError("Missing Google Explore destinations or matching price data")
    best, partial = {}, False
    for quote in quotes:
        if _at(quote, 1, 0, 1) is None:
            continue  # Unpriced suggestions are normal. Never infer a zero fare.
        key = _place_id(quote)
        row = _quote_row(quote, places.get(key), search)
        matches = _matches(row, search)
        if matches is None:
            partial = True
        elif matches and (key not in best or row["price_amount"] < best[key]["price_amount"]):
            best[key] = row
    return list(best.values()), partial


def _explore_region(search, region, nights):
    if nights is not None and not 1 <= nights <= 23:
        raise ValueError("Explore regions require a return date 1 to 23 nights after departure")
    try:
        rows, partial = _decode_explore(_fetch_explore(search, region, nights), search)
    except ResponseError as error:
        hint = "Supply candidates to compare up to five airports."
        raise ResponseError(f"{error}. {hint}") from error
    return {
        "source": "Google Flights Explore", "result_scope": "region", "partial": partial,
        "destinations": rows, "search": {**search, "destination": region},
        "notes": ["Explore shows indicative fares for priced destinations with an airport code."],
    }


def _compare_candidates(search, candidates, region):
    if region != "ANYWHERE" or not isinstance(candidates, list) or not 1 <= len(candidates) <= 5:
        raise ValueError("Supply 1 to 5 candidate airports without a destination region")
    candidates = [_airport(code) for code in candidates]
    if len(set(candidates)) != len(candidates) or search["origin"] in candidates:
        raise ValueError("Choose unique candidates different from the origin")
    rows = []
    failed = []
    partial = False
    for index, code in enumerate(candidates):
        try:
            result = search_flights(destination=code, **search)
        except RequestLimitError:
            if len(failed) == index:
                raise
            failed.extend(candidates[index:])
            break
        except ResponseError:
            failed.append(code)
            continue
        partial |= bool(result.get("partial"))
        fares = [
            f for f in result["flights"]
            if _number(f.get("price_amount")) is not None and not f.get("selection_unavailable")
        ]
        if result["flights"] and not fares:
            partial = True
        if fares:
            best = min(fares, key=lambda f: f["price_amount"])
            rows.append({
                "destination": code, "airline_name": best["name"], "price": best["price"],
                "price_amount": best["price_amount"], "stops": best["stops"],
                "duration_minutes": best["duration_minutes"], "search_url": result["search_url"],
            })
    if len(failed) == len(candidates):
        raise ResponseError("All candidate searches failed")
    return {
        "source": "Google Flights", "result_scope": "candidates", "failed_candidates": failed,
        "partial": partial or bool(failed), "destinations": rows,
        "search": {**search, "candidates": candidates},
        "notes": ["Only the supplied candidate airports were compared."],
    }


def search_explore(origin, date, *, destination="ANYWHERE", candidates=None, limit=10, **options):
    """Discover destinations in a region or compare only the supplied airports."""
    unknown = set(options).difference(_FILTERS)
    if unknown:
        raise ValueError(f"Unsupported Explore options: {', '.join(sorted(unknown))}")
    if not isinstance(destination, str) or destination.upper() not in REGIONS:
        raise ValueError(f"Choose an Explore region: {', '.join(REGIONS)}")
    region = destination.upper()
    search = {"origin": _airport(origin), "date": date, "currency": "USD",
              "adults": 1, "cabin": "economy", **options}
    nights = _validate(search, limit)
    if candidates is None:
        result = _explore_region(search, region, nights)
    else:
        result = _compare_candidates(search, candidates, region)
    rows = sorted(result["destinations"], key=lambda row: (row["price_amount"], row["destination"]))
    for row in rows[:limit]:
        row["search_arguments"] = {**search, "destination": row["destination"]}
    result["notes"].append(
        "Use search_arguments with search_flights to confirm the fare and itinerary."
    )
    if nights is not None:
        result["notes"].append(
            "These are round-trip estimates. Stop and duration details describe "
            "the outbound. Select a return to verify its terms."
        )
    if result["partial"]:
        result["notes"].append("Some destinations could not be priced reliably.")
    return {**result, "currency": search["currency"], "destinations": rows[:limit]}
