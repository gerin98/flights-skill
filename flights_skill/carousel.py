"""Build the MCP Apps flight comparison resource and its text fallback."""

from hashlib import sha256
from pathlib import Path

from .search.options import SearchRequest
from .search.trips import FLIGHTS_SCHEMA, has_price, search_itineraries


_ASSETS = Path(__file__).with_name("ui")


def _bundle():
    html = (_ASSETS / "carousel.html").read_text(encoding="utf-8")
    for name in ("carousel.css", "bridge.js", "carousel.js"):
        html = html.replace(f"<!-- {name} -->", (_ASSETS / name).read_text(encoding="utf-8"))
    return html


# Hosts cache templates by URI. Snapshot exactly the bytes served by this process.
HTML = _bundle()
URI = f"ui://flights/carousel-{sha256(HTML.encode()).hexdigest()[:12]}.html"
RESOURCE = {
    "uri": URI, "name": "Flight comparison", "mimeType": "text/html;profile=mcp-app",
    "description": "Compare flight times, stops and total fares for the traveling party.",
}
RESOURCE_META = {
    "ui": {"prefersBorder": False, "csp": {
        "connectDomains": [], "resourceDomains": ["https://www.gstatic.com"],
    }},
    "openai/widgetCSP": {"connect_domains": [], "resource_domains": ["https://www.gstatic.com"]},
    "openai/widgetDescription": (
        "A scrollable comparison of selectable flights with expandable legs, fare history "
        "and Google Flights links. Avoid repeating the cards in prose."
    ),
}
_PROPERTIES = FLIGHTS_SCHEMA["properties"]
SHOW_SCHEMA = {
    **FLIGHTS_SCHEMA, "properties": {
        **_PROPERTIES,
        "top_n": {**_PROPERTIES["top_n"], "description": (
            "Round trips only. Check returns for up to this many cheapest outbounds "
            "(default 2). Only confirmed pairs appear in the carousel."
        )},
        "sort_by": {**_PROPERTIES["sort_by"], "default": "price"},
    },
}
OUTPUT_SCHEMA = {
    "type": "object", "required": [
        "search", "currency", "price_scope", "partial", "notes", "itineraries",
    ],
    "properties": {
        "search": {"type": "object"}, "currency": {"type": "string"},
        "price_scope": {"type": "string"}, "partial": {"type": "boolean"},
        "notes": {"type": "array", "items": {"type": "string"}},
        "cache_age_seconds": {"type": "integer"}, "top_n": {"type": "integer"},
        "outbounds_checked": {"type": "integer"},
        "itineraries": {"type": "array", "maxItems": 10, "items": {
            "type": "object", "required": ["price", "price_amount", "booking_url", "outbound"],
            "properties": {
                "price": {"type": "string"}, "price_amount": {"type": "number"},
                "booking_url": {"type": "string"}, "outbound": {"type": "object"},
                "inbound": {"type": "object"},
            },
        }},
    },
}


def _itinerary(fare):
    card = {name: fare[name] for name in ("price", "price_amount", "booking_url")}
    if "inbound" in fare:
        return {**card, "outbound": fare["outbound"], "inbound": fare["inbound"]}
    return {**card, "outbound": {k: v for k, v in fare.items()
                                 if k not in card and k != "booking_token"}}


def _rank(cards, sort_by):
    """Order complete trips before limiting, including the return in journey times."""
    def duration(card):
        return (card["outbound"]["duration_minutes"]
                + card.get("inbound", {}).get("duration_minutes", 0))

    if sort_by == "price":
        cards.sort(key=lambda c: (c["price_amount"], duration(c)))
    elif sort_by == "duration":
        cards.sort(key=lambda c: (duration(c), c["price_amount"]))
    elif sort_by in ("arrival", "departure"):
        cards.sort(key=lambda c: (c["outbound"][sort_by], c["price_amount"]))
    return cards[:10]


def show_flights(*, top_n=None, **options):
    """Offer complete itineraries only, with no history reads or writes."""
    options.setdefault("sort_by", "price")
    request = SearchRequest(**options)
    if request.return_date and top_n is None:
        top_n = 2
    result = search_itineraries(request, top_n=top_n)
    fares = result["pairs"] if "pairs" in result else result["flights"]
    cards = [_itinerary(f) for f in fares if has_price(f) and f["price_amount"] > 0
             and f.get("booking_url") and f.get("booking_token")]
    data = {name: result[name] for name in ("search", "currency", "price_scope", "partial")}
    # The normal search metadata omits the default "recommended" order. The
    # widget defaults to price and needs the explicit choice to preserve it.
    data["search"] = {**data["search"], "sort_by": request.sort_by}
    data["partial"] |= len(cards) != len(fares)
    data["notes"] = request.notes(paired=True)
    if "pairing" in result:
        checked = result["pairing"]["outbounds_checked"]
        data.update(top_n=top_n, outbounds_checked=checked)
        data["notes"].append(
            f"Checked returns for {checked} outbound options. Each total includes both journeys."
        )
    if data["partial"]:
        data["notes"].append("Some prices, flight details or matching returns were unavailable.")
    data["itineraries"] = _rank(cards, request.sort_by)
    return data
