"""Launch the Flights MCP server from a checkout."""

from flights_skill.server import TOOLS, handle_request, main

__all__ = ["TOOLS", "handle_request", "main"]


if __name__ == "__main__":
    main()
