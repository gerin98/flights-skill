"""Serve Google Flights searches over the MCP stdio JSON-RPC transport."""

import json
import logging
import sys

from .version import NAME, VERSION, get_version
from . import carousel
from .search import search_dates, search_explore, search_flights, search_return_flights
from .search.explore import EXPLORE_SCHEMA
from .search.trips import DATES_SCHEMA, FLIGHTS_SCHEMA
from .tracking import HISTORY_SCHEMA, TRACK_SCHEMA, get_price_history, track_prices
from .session import CACHE_SECONDS, LookupSession

_LOG = logging.getLogger(__name__)


_RETURN_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["selection_token"],
    "properties": {
        "selection_token": {"type": "string", "description": "An outbound's return_search_token"},
    },
}


def _tool(name, schema, description):
    refresh = {
        "type": "boolean", "default": False,
        "description": f"Fetch fresh data even if a result is cached for {CACHE_SECONDS} seconds.",
    }
    return {
        "name": name, "description": description,
        "inputSchema": {**schema, "properties": {**schema["properties"], "refresh": refresh}},
    }


TOOLS = {tool["name"]: tool for tool in (
    _tool(
        "search_flights", FLIGHTS_SCHEMA,
        "Search Google Flights by route, passengers, cabin, baggage, airlines, alliances, "
        "stops, local departure times, layovers, duration and total price. Defaults to one "
        "adult, one way, economy, USD. Returns up to ten flights. With return_date the prices "
        "are round-trip totals for all passengers. Set top_n to also find matching pairs or "
        "pass a return_search_token to search_return_flights. For economy seat selection, "
        "set exclude_basic_economy=true. Seat fees remain unverified. "
        "Compare deals with sort_by=price. Open booking_url for a complete itinerary.",
    ),
    {
        **_tool(
            "show_flights", carousel.SHOW_SCHEMA,
            "Show an interactive carousel of up to ten selectable flight itineraries. "
            "Use this directly for visual route comparisons. Accepts search_flights options. "
            "Round trips check returns for two cheapest selectable outbounds by default. "
            "Each price covers the entire party. Does not record tracking history.",
        ),
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
        "outputSchema": carousel.OUTPUT_SCHEMA,
        "_meta": {"ui": {"resourceUri": carousel.URI}, "openai/outputTemplate": carousel.URI},
    },
    _tool(
        "search_return_flights", _RETURN_SCHEMA,
        "Get matching return flights for a selected outbound with the original filters. "
        "Each price covers both directions for all passengers. Use booking_url to review "
        "the full itinerary and fare terms on Google Flights.",
    ),
    _tool(
        "search_dates", DATES_SCHEMA,
        "Compare up to 14 consecutive departure dates, cheapest selectable fare per day first. "
        "Set trip_duration in nights for round trips. Check partial and failed_dates before "
        "comparing. Use return_search_token for matching returns or booking_url for one-way trips.",
    ),
    _tool(
        "search_explore", EXPLORE_SCHEMA,
        "Compare fares for a region's fixed airport list or up to five supplied airports. "
        "Check airports, failed_candidates and partial_candidates before ranking fares. "
        "Use a destination's search_arguments with search_flights to confirm the fare.",
    ),
    {
        "name": "track_prices",
        "description": (
            "Check fresh quotes for a fixed trip or each airport in a region. Saves local "
            "price history. First check establishes a silent baseline. Notify only for checks "
            "with should_notify=true, a new low meeting min_drop and max_price. Round trips "
            "use confirmed pairs. Never sends a message itself."
        ),
        "inputSchema": TRACK_SCHEMA,
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True},
        "_meta": {"ui": {"visibility": ["model", "app"]}, "openai/widgetAccessible": True},
    },
    {
        "name": "get_price_history",
        "description": (
            "Read local price observations newest first for the same dates, travelers, "
            "currency, filters and top_n. Offline. Historical drops are not new alerts."
        ),
        "inputSchema": HISTORY_SCHEMA,
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
        "_meta": {"ui": {"visibility": ["model", "app"]}, "openai/widgetAccessible": True},
    },
    {
        "name": "get_version",
        "description": (
            "Show the running Flights MCP version, source revision and whether local changes "
            "require a restart. Works offline even when flight lookups are unavailable."
        ),
        "inputSchema": {
            "type": "object", "properties": {}, "additionalProperties": False, "required": [],
        },
    },
)}


def _call_tool(name, arguments, session):
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object")
    schema = TOOLS[name]["inputSchema"]
    unknown = set(arguments) - schema["properties"].keys()
    if unknown:
        raise ValueError(f"Unsupported {name} options: {', '.join(sorted(unknown))}")
    for key in schema["required"]:
        if key not in arguments:
            raise ValueError(f"{key} is required")
    for key, value in arguments.items():
        if value is None:
            raise ValueError(f"{key} cannot be null")
    if name == "get_version":
        # This must stay available during a Google cooldown and never use cached file state.
        return get_version()
    if name == "get_price_history":
        return get_price_history(**arguments)
    if name == "track_prices":
        return session.run(name, arguments, lambda: track_prices(**arguments), cacheable=False)
    options = dict(arguments)
    refresh = options.pop("refresh", False)
    actions = {
        "show_flights": carousel.show_flights,
        "search_flights": search_flights,
        "search_return_flights": search_return_flights,
        "search_dates": search_dates,
        "search_explore": search_explore,
    }
    if name in {"search_flights", "search_return_flights"}:
        options["limit"] = 10
    return session.run(name, options, lambda: actions[name](**options), refresh=refresh)


def _error(msg_id, code, message):
    """Preserve the error contract and attach the build that handled the request."""
    return {
        "jsonrpc": "2.0", "id": msg_id,
        "error": {"code": code, "message": message, "data": {"server_version": VERSION}},
    }


def _resource(method, msg_id, params):
    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"resources": [carousel.RESOURCE]}}

    if method == "resources/templates/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"resourceTemplates": []}}

    if not isinstance(params, dict) or not isinstance(params.get("uri"), str):
        return _error(msg_id, -32602, "Expected a resource URI")
    if params["uri"] != carousel.URI:
        return _error(msg_id, -32002, "Resource not found")
    resource = {"uri": carousel.URI, "mimeType": carousel.RESOURCE["mimeType"],
                "text": carousel.HTML, "_meta": carousel.RESOURCE_META}
    return {"jsonrpc": "2.0", "id": msg_id, "result": {"contents": [resource]}}


# Each supported JSON-RPC method returns its own protocol response.
# pylint: disable-next=too-many-return-statements
def handle_request(req, session=None):
    """Dispatch one request, returning no response for initialization notifications."""
    method = req.get("method")
    msg_id = req.get("id")

    if method == "initialize":
        params = req.get("params")
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        supported = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": requested if requested in supported else supported[0],
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": NAME, "version": VERSION},
            }
        }

    if method == "notifications/initialized":
        # Client confirming initialization. No response needed.
        return None

    if method == "ping" and msg_id is not None:
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method in ("resources/list", "resources/templates/list", "resources/read"):
        return _resource(method, msg_id, req.get("params"))

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": list(TOOLS.values())}}

    if method == "tools/call":
        params = req.get("params")
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return _error(msg_id, -32602, "Expected params with a tool name")
        name = params["name"]
        if name not in TOOLS:
            return _error(msg_id, -32601, "Method not found")
        try:
            data = _call_tool(name, params.get("arguments", {}), session or LookupSession())
            return {
                "jsonrpc": "2.0", "id": msg_id,
                "result": {
                    "_meta": {"server_version": VERSION},
                    **({"structuredContent": data} if name == "show_flights" else {}),
                    "content": [{"type": "text", "text": json.dumps(data, indent=2)}],
                },
            }
        # Convert upstream failures to JSON-RPC errors at the transport boundary.
        except Exception as error:  # pylint: disable=broad-exception-caught
            _LOG.error("%s failed: %s", name, error)
            return _error(msg_id, -32000, str(error))

    # MCP requires ignoring notifications, but replying error to requests
    if msg_id is not None:
        return _error(msg_id, -32601, "Method not found or not implemented")
    return None


def serve():
    """Read requests until EOF, keeping stdout reserved for protocol responses."""
    session = LookupSession()
    while True:
        try:
            line = sys.stdin.readline()
            if not line:
                break

            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                continue

            res = handle_request(req, session)
            if res:
                print(json.dumps(res))
                sys.stdout.flush()

        # A malformed request must not terminate the long-running MCP transport.
        except Exception as e:  # pylint: disable=broad-exception-caught
            _LOG.critical("Critical Loop Error: %s", e)


def main():
    """Set up file logging only when starting the MCP process."""
    logging.basicConfig(
        filename="mcp_server.log", level=logging.INFO,
        format=f"%(asctime)s {NAME} {VERSION} [%(process)d] %(levelname)s %(name)s %(message)s",
    )
    # The HTTP client logs full search URLs and redirect parameters at INFO.
    logging.getLogger("primp").setLevel(logging.WARNING)
    _LOG.info("MCP server started")
    serve()


if __name__ == "__main__":
    main()
