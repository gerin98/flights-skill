"""Translate search filters to fast-flights and enforce them on returned journeys."""

from datetime import datetime
from itertools import pairwise
import re


# Full members as of December 2026. Suspended members and affiliates are excluded.
# https://www.oneworld.com/news/oneworld-welcomes-hawaiian-airlines
# https://www.tarom.ro/en/skyteam
# https://www.aircanada.com/media/asiana-airlines-to-exit-star-alliance/
ALLIANCES = {
    "oneworld": frozenset("AA AS AT AY BA CX FJ HA IB JL MH QF QR RJ UL WY".split()),
    "skyteam": frozenset("AF AM AR CI DL GA KE KL KQ ME MF MU RO SK SV UX VN VS".split()),
    "star_alliance": frozenset(
        "A3 AC AI AV AZ BR CA CM ET LH LO LX MS NH NZ OS OU SA SN SQ TG TK TP UA ZH".split()
    ),
}
SORT_FIELDS = {
    "recommended": None, "price": "price_amount", "duration": "duration_minutes",
    "departure": "departure", "arrival": "arrival",
}
FILTER_MINIMUMS = {
    "max_stops": 0, "min_layover_minutes": 0, "max_layover_minutes": 0,
    "max_duration_minutes": 1, "max_price": 1,
}
MAX_INT32 = 2**31 - 1
MAX_AIRLINES = 50
_HOUR = r"(?:[01][0-9]|2[0-3])(?::[0-5][0-9])?"
WINDOW_PATTERN = rf"^{_HOUR}-(?:{_HOUR}|24(?::00)?)$"


def _minutes(clock):
    hour, _, minutes = clock.partition(":")
    return int(hour) * 60 + int(minutes or 0)


def window_minutes(value):
    """Normalize an airport-local departure window to start and end minutes."""
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(WINDOW_PATTERN, value):
        raise ValueError("Use airport-local HH-HH or HH:MM-HH:MM for the departure window")
    start, end = map(_minutes, value.split("-"))
    if start == end:
        raise ValueError("Departure window start and end must differ")
    return start, end


def _normalize_codes(name, values):
    if values is None:
        return None
    airline = name.endswith("airlines")
    maximum = MAX_AIRLINES if airline else len(ALLIANCES)
    if not isinstance(values, list) or not 1 <= len(values) <= maximum:
        raise ValueError(f"{name} must be a list of 1 to {maximum} entries")
    if not all(isinstance(value, str) for value in values):
        raise ValueError(f"{name} values must be strings")
    if airline:
        if not all(re.fullmatch("[A-Za-z0-9]{2}", value) for value in values):
            raise ValueError(f"{name} must contain two-character IATA airline codes")
        return list(dict.fromkeys(value.upper() for value in values))
    if not all(value.lower() in ALLIANCES for value in values):
        raise ValueError(f"{name} must contain only {', '.join(ALLIANCES)}")
    return list(dict.fromkeys(value.lower() for value in values))


def _carriers(airlines, alliances):
    return set(airlines or []).union(*(ALLIANCES[name] for name in alliances or []))


def validate_filters(request):
    """Normalize carrier lists and reject inconsistent filters before fetching."""
    if not isinstance(request.exclude_basic_economy, bool):
        raise ValueError("exclude_basic_economy must be a boolean")
    if request.exclude_basic_economy and request.cabin != "economy":
        raise ValueError("exclude_basic_economy requires the economy cabin")
    for name in ("airlines", "exclude_airlines", "alliances", "exclude_alliances"):
        setattr(request, name, _normalize_codes(name, getattr(request, name)))
    included = _carriers(request.airlines, request.alliances)
    excluded = _carriers(request.exclude_airlines, request.exclude_alliances)
    if included and included <= excluded:
        raise ValueError("Airline and alliance exclusions remove all included airlines")
    for name, minimum in FILTER_MINIMUMS.items():
        value = getattr(request, name)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int)
            or not minimum <= value <= MAX_INT32
        ):
            raise ValueError(f"{name} must be an integer between {minimum} and {MAX_INT32}")
    low, high = request.min_layover_minutes, request.max_layover_minutes
    if low is not None and high is not None and low > high:
        raise ValueError("min_layover_minutes must not exceed max_layover_minutes")
    if request.return_departure_window is not None and not request.return_date:
        raise ValueError("return_departure_window requires return_date")
    window_minutes(request.departure_window)
    window_minutes(request.return_departure_window)
    if not isinstance(request.sort_by, str) or request.sort_by not in SORT_FIELDS:
        raise ValueError(f"sort_by must be one of {', '.join(SORT_FIELDS)}")


def journey_filters(request, *, returning=False):
    """Provide native filters broad enough to preserve valid minute-level results."""
    include = list(request.airlines or []) + [name.upper() for name in request.alliances or []]
    options = {
        "airlines": include or None, "max_duration_minutes": request.max_duration_minutes,
        "min_layover_minutes": request.min_layover_minutes,
        "max_layover_minutes": request.max_layover_minutes,
    }
    window = window_minutes(
        request.return_departure_window if returning else request.departure_window
    )
    # The native hour range cannot represent a window spanning midnight.
    if window and window[0] < window[1]:
        start, end = window
        options["earliest_departure_hour"] = start // 60
        # tfs field 9 is the last included hour. E.g., 06-10 becomes 6 through 9.
        options["latest_departure_hour"] = (end - 1) // 60
    return options


def _layovers_match(flight, minimum, maximum):
    if minimum is None and maximum is None:
        return True
    segments = flight["segments"]
    if len(segments) < 2:
        return True
    # For a single connection the elapsed journey total also handles DST and
    # airport transfers. For several, verify local gaps against that total.
    elapsed = flight["duration_minutes"] - sum(s["duration_minutes"] for s in segments)
    gaps = [elapsed]
    if len(segments) > 2:
        gaps = []
        for before, after in pairwise(segments):
            if before["destination"] != after["origin"]:
                return None
            gap = datetime.fromisoformat(after["departure"]) - datetime.fromisoformat(
                before["arrival"]
            )
            gaps.append(gap.total_seconds() / 60)
        if sum(gaps) != elapsed:
            return None
    return all(gap >= (minimum or 0) and (maximum is None or gap <= maximum) for gap in gaps)


def _matches(flight, request, window, included, excluded):
    if request.max_stops is not None and flight["stops"] > request.max_stops:
        return False
    if request.max_duration_minutes is not None and (
        flight["duration_minutes"] > request.max_duration_minutes
    ):
        return False
    if window:
        start, end = window
        clock = _minutes(flight["departure"][11:16])
        in_window = start <= clock < end if start < end else clock >= start or clock < end
        if not in_window:
            return False
    eligible = _layovers_match(flight, request.min_layover_minutes, request.max_layover_minutes)
    if included or excluded:
        for segment in flight["segments"]:
            code = segment.get("airline")
            if not isinstance(code, str) or not re.fullmatch("[A-Z0-9]{2,3}", code):
                # A known exclusion still disqualifies the journey on another leg.
                if eligible:
                    eligible = None
            elif code in excluded or (included and code not in included):
                return False
    return eligible


def filter_quotes(flights, request, *, returning=False):
    """Return eligible quotes, missing fare count and whether eligibility was unclear."""
    window = window_minutes(
        request.return_departure_window if returning else request.departure_window
    )
    included = _carriers(request.airlines, request.alliances)
    excluded = _carriers(request.exclude_airlines, request.exclude_alliances)
    matches = []
    unpriced = 0
    unverified = False
    for flight in flights:
        price = flight.get("price_amount")
        if request.max_price is not None and price is not None and price > request.max_price:
            continue
        eligible = _matches(flight, request, window, included, excluded)
        if not eligible:
            unverified |= eligible is None
            continue
        if price is None:
            unpriced += 1
        if request.max_price is None or price is not None:
            matches.append(flight)
    field = SORT_FIELDS[request.sort_by]
    if field:
        matches.sort(key=lambda flight: (flight.get(field) is None, flight.get(field)))
    return matches, unpriced, unverified


def filter_flights(flights, request, *, returning=False):
    """Return only the flights satisfying the requested filters, in display order."""
    return filter_quotes(flights, request, returning=returning)[0]
