"""Shared search inputs, validation, and Google Flights query construction."""

from dataclasses import asdict, dataclass
from datetime import date as Date
import re

from fast_flights import FlightQuery, Passengers, create_query

from ..currency import CURRENCIES
from .filters import (
    ALLIANCES, FILTER_MINIMUMS, MAX_AIRLINES, MAX_INT32, SORT_FIELDS, WINDOW_PATTERN,
    journey_filters, validate_filters,
)


CABINS = ("economy", "premium-economy", "business", "first")
METRO_AIRPORTS = {
    "NYC": frozenset({"JFK", "EWR", "LGA"}),
    "PAR": frozenset({"CDG", "ORY", "BVA"}),
}
COUNT_LIMITS = {
    "adults": (1, 9),
    "children": (0, 8),
    "infants_in_seat": (0, 8),
    "infants_on_lap": (0, 4),
    "carry_on_bags": (0, 1),
    "checked_bags": (0, 2),
}
PASSENGER_FIELDS = ("adults", "children", "infants_in_seat", "infants_on_lap")


def parse_date(value, name):
    """Validate a calendar date and identify its input field in errors."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"{name} must be a date in YYYY-MM-DD format")
    try:
        return Date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{name} must be a valid calendar date") from error


# These fields are the independent user-facing search options.
@dataclass(kw_only=True)
class SearchRequest:  # pylint: disable=too-many-instance-attributes
    """A validated one-way or round-trip search for an accompanied passenger group."""

    origin: str
    destination: str
    date: str
    return_date: str | None = None
    cabin: str = "economy"
    exclude_basic_economy: bool = False
    adults: int = 1
    children: int = 0
    infants_in_seat: int = 0
    infants_on_lap: int = 0
    carry_on_bags: int = 0
    checked_bags: int = 0
    airlines: list[str] | None = None
    exclude_airlines: list[str] | None = None
    alliances: list[str] | None = None
    exclude_alliances: list[str] | None = None
    max_stops: int | None = None
    departure_window: str | None = None
    return_departure_window: str | None = None
    min_layover_minutes: int | None = None
    max_layover_minutes: int | None = None
    max_duration_minutes: int | None = None
    max_price: int | None = None
    currency: str = "USD"
    sort_by: str = "recommended"

    def __post_init__(self):
        for name in ("origin", "destination"):
            value = getattr(self, name)
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z]{3}", value):
                raise ValueError(f"{name} must be a three-letter airport or metro code")
            setattr(self, name, value.upper())
        if self.origin == self.destination:
            raise ValueError("origin and destination must be different airports")
        departure = parse_date(self.date, "date")
        if self.return_date is not None and parse_date(self.return_date, "return_date") < departure:
            raise ValueError("return_date must be on or after date")
        if self.cabin not in CABINS:
            raise ValueError(f"cabin must be one of: {', '.join(CABINS)}")
        for name, (minimum, maximum) in COUNT_LIMITS.items():
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer between {minimum} and {maximum}")
            if not minimum <= value <= maximum:
                raise ValueError(f"{name} must be between {minimum} and {maximum}")
        if sum(getattr(self, name) for name in PASSENGER_FIELDS) > 9:
            raise ValueError("At most 9 passengers are supported, including infants")
        if self.infants_on_lap > self.adults:
            raise ValueError("Each infant on lap must have an accompanying adult")
        if not isinstance(self.currency, str) or self.currency.upper() not in CURRENCIES:
            raise ValueError("currency must be a supported three-letter currency code")
        self.currency = self.currency.upper()
        validate_filters(self)

    @property
    def trip_type(self):
        """Infer trip type from the presence of a return date."""
        return "round-trip" if self.return_date is not None else "one-way"

    def query(self):
        """Build the upstream query with every requested passenger and baggage option."""
        flights = [FlightQuery(
            date=self.date, from_airport=self.origin, to_airport=self.destination,
            **journey_filters(self),
        )]
        if self.return_date is not None:
            flights.append(FlightQuery(
                date=self.return_date, from_airport=self.destination, to_airport=self.origin,
                **journey_filters(self, returning=True),
            ))
        return create_query(
            flights=flights,
            trip=self.trip_type,
            seat=self.cabin,
            exclude_basic_economy=self.exclude_basic_economy,
            passengers=Passengers(**{name: getattr(self, name) for name in PASSENGER_FIELDS}),
            carry_on_bags=self.carry_on_bags,
            checked_bags=self.checked_bags,
            language="en",
            currency=self.currency,
            max_stops=self.max_stops,
            max_price=self.max_price,
        )

    def metadata(self):
        """Echo the search so fares cannot be confused with another party or trip type."""
        # Preserve the existing metadata shape when no extra filters were supplied.
        data = asdict(self)
        for name in FILTER_PROPERTIES:
            if data[name] == getattr(SearchRequest, name):
                del data[name]
        return {**data, "trip_type": self.trip_type}

    def notes(self, *, return_options=False, paired=False):
        """Explain the scope of Google's fares and the initial flight selection."""
        notes = [
            f"Prices are Google's quoted totals for all requested passengers in {self.currency}."
        ]
        if self.airlines or self.exclude_airlines or self.alliances or self.exclude_alliances:
            notes.append(
                "Carrier filters use the marketing airline of each segment. "
                "Codeshare flights can be operated by another airline."
            )
        if self.min_layover_minutes is not None or self.max_layover_minutes is not None:
            notes.append(
                "Layover limits apply to each connection. Nonstops qualify automatically. "
                "Connections without verifiable layover times are omitted."
            )
        if return_options:
            notes.append(
                "Each return option is priced with selected_outbound as one round trip. "
                "The price covers both directions for all requested passengers. "
                "Open booking_url to review the itinerary and fare terms on Google Flights."
            )
        elif self.return_date is not None and not paired:
            notes.append(
                "Outbound options show round-trip fares. "
                "Durations and segments describe the outbound journey. Select a return flight "
                "using search_return_flights with its return_search_token, or open "
                "return_search_url to choose manually."
            )
        if self.carry_on_bags or self.checked_bags:
            notes.append(
                "Baggage filters were requested, but the response does not verify bag allowances "
                "or all bag fees. Confirm them with the airline before booking."
            )
        if self.exclude_basic_economy:
            notes.append(
                "We asked Google to exclude basic economy. Some routes may ignore this filter. "
                "The quote does not confirm seat selection or its cost."
            )
        if self.cabin != "economy":
            notes.append(
                "Cabin is a search preference. Google may include mixed-cabin connections; "
                "confirm the cabin of each segment before booking."
            )
        return notes


def _list_filter(description, *, alliance=False):
    items = {"type": "string"}
    if alliance:
        items["enum"] = list(ALLIANCES)
    else:
        items["pattern"] = "^[A-Za-z0-9]{2}$"
    return {
        "type": "array", "items": items, "minItems": 1,
        "maxItems": len(ALLIANCES) if alliance else MAX_AIRLINES, "description": description,
    }


FILTER_PROPERTIES = {
    "exclude_basic_economy": {
        "type": "boolean", "default": False,
        "description": (
            "Set true for economy searches when the traveler wants seat selection. "
            "Asks Google to exclude basic economy where supported. "
            "Seat availability and fees remain unverified."
        ),
    },
    "airlines": _list_filter(
        "Allowed marketing airline IATA codes, e.g. AA and B6. "
        "Each segment must match an included airline or alliance."
    ),
    "exclude_airlines": _list_filter("Exclude any segment marketed by these IATA airlines."),
    "alliances": _list_filter(
        "Allowed alliances, combined with airlines. Matches full members.", alliance=True,
    ),
    "exclude_alliances": _list_filter(
        "Exclude segments marketed by members of these alliances.", alliance=True,
    ),
    "max_stops": {"description": "Maximum stops per direction. Use 0 for nonstop."},
    "departure_window": {
        "type": "string", "pattern": WINDOW_PATTERN,
        "description": (
            "Outbound departure in airport-local time, HH-HH or HH:MM-HH:MM. "
            "Includes the start, excludes the end. 22-06 spans midnight."
        ),
    },
    "return_departure_window": {
        "type": "string", "pattern": WINDOW_PATTERN,
        "description": "Independent departure window for the return flight. Requires return_date.",
    },
    "min_layover_minutes": {"description": "Minimum minutes per connection."},
    "max_layover_minutes": {"description": "Maximum minutes per connection."},
    "max_duration_minutes": {"description": "Maximum minutes per direction including layovers."},
    "max_price": {"description": "Maximum trip price for all passengers in this currency."},
    "currency": {
        "type": "string", "enum": list(CURRENCIES), "default": "USD",
        "description": "Currency Google should use for quotes and max_price.",
    },
    "sort_by": {
        "type": "string", "enum": list(SORT_FIELDS), "default": "recommended",
        "description": "Keep Google order or sort ascending before limiting results.",
    },
}
for _name, _minimum in FILTER_MINIMUMS.items():
    FILTER_PROPERTIES[_name].update({"type": "integer", "minimum": _minimum, "maximum": MAX_INT32})


SEARCH_PROPERTIES = {
    "origin": {"type": "string", "description": "Origin airport code or NYC or PAR metro code"},
    "destination": {
        "type": "string", "description": "Destination airport code or NYC or PAR metro code",
    },
    "date": {"type": "string", "description": "Departure date in YYYY-MM-DD format"},
    "return_date": {
        "type": "string",
        "description": "Return date (YYYY-MM-DD). Omit for one-way; include for round-trip.",
    },
    "cabin": {
        "type": "string", "enum": list(CABINS), "default": "economy",
        "description": "Cabin class preference, not selection of a specific seat.",
    },
    "adults": {"description": "Adults. At least one; at most 9 passengers total."},
    "children": {"description": "Children aged 2–11."},
    "infants_in_seat": {"description": "Infants under 2 occupying their own seats."},
    "infants_on_lap": {"description": "Infants under 2 on laps. At most one per adult."},
    "carry_on_bags": {
        "description": "Requested carry-on bag filter (0 or 1). Fee inclusion is not verified.",
    },
    "checked_bags": {
        "description": "Requested checked-bag filter (0–2). Fee inclusion is not verified.",
    },
    **FILTER_PROPERTIES,
}
for _name, (_minimum, _maximum) in COUNT_LIMITS.items():
    SEARCH_PROPERTIES[_name].update({
        "type": "integer", "minimum": _minimum, "maximum": _maximum,
        "default": getattr(SearchRequest, _name),
    })

SEARCH_SCHEMA = {
    "type": "object",
    "properties": SEARCH_PROPERTIES,
    "required": ["origin", "destination", "date"],
    "additionalProperties": False,
}
