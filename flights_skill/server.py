"""Serve Google Flights searches over the MCP stdio JSON-RPC transport."""

import json
import logging
import sys

from .booking import get_booking_details
from .search import search_dates, search_explore, search_flights, search_return_flights
from .search.explore import EXPLORE_SCHEMA
from .search.trips import DATES_SCHEMA, FLIGHTS_SCHEMA
from .session import CACHE_SECONDS, LookupSession

_LOG = logging.getLogger(__name__)


def _token_schema(name, description):
    return {
        "type": "object", "additionalProperties": False, "required": [name],
        "properties": {name: {"type": "string", "description": description}},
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
        "pass a return_search_token to search_return_flights. Use a booking_token from a "
        "one-way flight or complete pair for get_booking_details.",
    ),
    _tool(
        "search_return_flights",
        _token_schema("selection_token", "An outbound's return_search_token"),
        "Get matching return flights for a selected outbound with the original filters. "
        "Each price covers both directions for all passengers. Use a return's booking_token "
        "with get_booking_details for fare options, or its booking_url to book manually.",
    ),
    _tool(
        "get_booking_details",
        _token_schema("booking_token", "A booking_token from a one-way flight or complete pair"),
        "Read fare tiers, baggage charges and seat-selection terms in an isolated browser. "
        "Missing fees are unknown. Exact seat prices may require the airline seat map. "
        "Returns a link for manual booking. Never books or enters checkout.",
    ),
    _tool(
        "search_dates", DATES_SCHEMA,
        "Compare up to 14 consecutive departure dates, cheapest selectable fare per day first. "
        "Set trip_duration in nights for round trips. Check partial and failed_dates before "
        "comparing. Continue with a return_search_token or booking_token from dates.",
    ),
    _tool(
        "search_explore", EXPLORE_SCHEMA,
        "Explore destinations by region or compare up to five candidate airports on fixed "
        "dates. Use a destination's search_arguments with search_flights to confirm the fare.",
    ),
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
    options = dict(arguments)
    refresh = options.pop("refresh", False)
    actions = {
        "search_flights": search_flights,
        "search_return_flights": search_return_flights,
        "get_booking_details": get_booking_details,
        "search_dates": search_dates,
        "search_explore": search_explore,
    }
    if name in {"search_flights", "search_return_flights"}:
        options["limit"] = 10
    return session.run(name, options, lambda: actions[name](**options), refresh=refresh)


# Each supported JSON-RPC method returns its own protocol response.
# pylint: disable-next=too-many-return-statements
def handle_request(req, session=None):
    """Dispatch one request, returning no response for initialization notifications."""
    method = req.get("method")
    msg_id = req.get("id")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": { "tools": {} },
                "serverInfo": { "name": "flights-skill", "version": "1.0.0" }
            }
        }

    if method == "notifications/initialized":
        # Client confirming initialization. No response needed.
        return None

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": list(TOOLS.values())}}

    if method == "tools/call":
        params = req.get("params")
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return {
                "jsonrpc": "2.0", "id": msg_id,
                "error": {"code": -32602, "message": "Expected params with a tool name"},
            }
        name = params["name"]
        if name not in TOOLS:
            return {
                "jsonrpc": "2.0", "id": msg_id,
                "error": {"code": -32601, "message": "Method not found"},
            }
        try:
            data = _call_tool(name, params.get("arguments", {}), session or LookupSession())
            return {
                "jsonrpc": "2.0", "id": msg_id,
                "result": {"content": [{"type": "text", "text": json.dumps(data, indent=2)}]},
            }
        # Convert upstream failures to JSON-RPC errors at the transport boundary.
        except Exception as error:  # pylint: disable=broad-exception-caught
            _LOG.error("%s failed: %s", name, error)
            return {
                "jsonrpc": "2.0", "id": msg_id,
                "error": {"code": -32000, "message": str(error)},
            }

    # Default for unknown methods (ping etc)
    # MCP requires ignoring notifications, but replying error to requests
    if msg_id is not None:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": { "code": -32601, "message": "Method not found or not implemented" }
        }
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
    logging.basicConfig(filename="mcp_server.log", level=logging.INFO)
    # The HTTP client logs full search URLs and redirect parameters at INFO.
    logging.getLogger("primp").setLevel(logging.WARNING)
    serve()


if __name__ == "__main__":
    main()
