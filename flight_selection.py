"""Carry selected flight identities between search, returns, and booking details."""

from base64 import b64decode, urlsafe_b64encode
from datetime import date as Date
import json
import re

from search_options import METRO_AIRPORTS, SearchRequest


def raw_selection(flight):
    """Read flight numbers and local dates omitted by the upstream typed model."""
    try:
        return [{
            "origin": leg[3], "destination": leg[6],
            "date": Date(*leg[20]).isoformat(),
            "airline": leg[22][0], "flight_number": leg[22][1],
        } for leg in flight[2]]
    except (IndexError, TypeError, ValueError) as error:
        raise ValueError("Google did not provide selectable flight identifiers") from error


def _validate_selection(segments, origin, destination, date):
    if not isinstance(segments, list) or not 1 <= len(segments) <= 8:
        raise ValueError("A selection must contain between 1 and 8 flight segments")
    expected_origins = METRO_AIRPORTS.get(origin, {origin})
    latest_date = Date.fromisoformat(date)
    for index, segment in enumerate(segments):
        patterns = {
            "origin": r"[A-Z]{3}", "destination": r"[A-Z]{3}", "date": r"\d{4}-\d{2}-\d{2}",
            "airline": r"[A-Z0-9]{2,3}", "flight_number": r"[A-Z0-9]{1,6}",
        }
        if not isinstance(segment, dict) or set(segment) != set(patterns):
            raise ValueError("Invalid selected flight fields")
        for name, pattern in patterns.items():
            if not isinstance(segment[name], str) or not re.fullmatch(pattern, segment[name]):
                raise ValueError(f"Invalid selected flight {name}")
        # An eastbound crossing of the date line can land on the previous local day.
        departure = Date.fromisoformat(segment["date"])
        if segment["origin"] not in expected_origins or (latest_date - departure).days > 1:
            raise ValueError("Selected flight segments do not form the requested journey")
        if index == 0 and segment["date"] != date:
            raise ValueError("Selected flight date does not match the search")
        expected_origins = {segment["destination"]}
        latest_date = max(latest_date, departure)
    if expected_origins.isdisjoint(METRO_AIRPORTS.get(destination, {destination})):
        raise ValueError("Selected flight destination does not match the search")


def validate_selections(request, selections):
    """Reject malformed or unrelated selections before making network requests."""
    maximum = 2 if request.return_date else 1
    if not isinstance(selections, list) or not 1 <= len(selections) <= maximum:
        raise ValueError("Invalid number of selected journeys")
    _validate_selection(selections[0], request.origin, request.destination, request.date)
    if len(selections) == 2:
        _validate_selection(selections[1], request.destination, request.origin, request.return_date)


def encode_selection(request, selections):
    """Create a stateless continuation token containing only search and flight identifiers."""
    validate_selections(request, selections)
    # Preserve compact version-1 tokens even as more optional filters are added.
    search = request.metadata()
    del search["trip_type"]
    data = {"version": 1, "search": search, "selections": selections}
    return urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode()


def decode_selection(token):
    """Decode untrusted input without accepting arbitrary URLs or executable data."""
    if not isinstance(token, str) or len(token) > 24000:
        raise ValueError("Invalid flight selection token")
    try:
        data = json.loads(b64decode(token, altchars=b"-_", validate=True))
        if not isinstance(data, dict) or set(data) != {"version", "search", "selections"}:
            raise ValueError("Invalid token fields")
        version = data["version"]
        if isinstance(version, bool) or not isinstance(version, int) or version != 1:
            raise ValueError("Unsupported token version")
        request = SearchRequest(**data["search"])
        validate_selections(request, data["selections"])
        return request, data["selections"]
    except (ValueError, TypeError, KeyError, UnicodeError) as error:
        raise ValueError("Invalid flight selection token; run a new search") from error


def decode_booking_token(booking_token):
    """Validate an entire itinerary before preparing any fare lookup."""
    request, selections = decode_selection(booking_token)
    if len(selections) != (2 if request.return_date else 1):
        raise ValueError("Select a return flight first, then use its booking_token")
    return request, selections


def flight_url(query):
    """Keep literal plus signs in fast-flights' Base64 tfs value through URL decoding."""
    # Query.url() interpolates standard Base64 directly into the query string.
    return query.url().replace("+", "%2B")


def _varint(value):
    result = bytearray()
    while value > 127:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def _field(number, value):
    return _varint(number * 8 + 2) + _varint(len(value)) + value


def selected_segment_fields(segment):
    """Use the same field order in the selected-flight protobuf and booking form."""
    return [
        segment["origin"], segment["date"], segment["destination"], None,
        segment["airline"], segment["flight_number"],
    ]


def selected_query(request, selections):
    """Add Google's selected-flight field, which upstream's protobuf does not expose."""
    validate_selections(request, selections)
    query = request.query()
    for index, segments in enumerate(selections):
        for segment in segments:
            # FlightData field 4 is a selected segment. Protobuf preserves unknown fields.
            # Unset fields are omitted on the wire and stay null in the JSON array.
            encoded = b"".join(
                _field(number, value.encode())
                for number, value in enumerate(selected_segment_fields(segment), start=1)
                if value is not None
            )
            query.flight_data[index].MergeFromString(_field(4, encoded))
    return query
