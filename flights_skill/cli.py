"""Search Google Flights by route, compare dates or explore destinations as JSON."""

import argparse
import json
import logging
import sys

from .version import NAME, VERSION
from .search import search_dates, search_explore, search_flights, search_return_flights
from .search.explore import EXPLORE_SCHEMA
from .search.trips import DATES_SCHEMA, FLIGHTS_SCHEMA
from .tracking import HISTORY_SCHEMA, TRACK_SCHEMA, get_price_history, track_prices
from .session import LookupSession


_PROGRAM = "python -m flights_skill"


class JsonArgumentParser(argparse.ArgumentParser):
    """Keep invalid CLI arguments in the same JSON error format as search failures."""

    def error(self, message):
        raise ValueError(f"Usage: {self.format_usage().removeprefix('usage: ').strip()}; {message}")


def _arguments(command, argv, schema):
    parser = JsonArgumentParser(
        prog=f"{_PROGRAM} {command}".rstrip(), description=__doc__, allow_abbrev=False,
        argument_default=argparse.SUPPRESS,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Other commands\n"
            f"  {_PROGRAM} dates ORIGIN DESTINATION START END\n"
            f"  {_PROGRAM} explore ORIGIN DATE\n"
            f"  {_PROGRAM} track ORIGIN DESTINATION DATE\n"
            f"  {_PROGRAM} history ORIGIN DESTINATION DATE\n"
            f"  {_PROGRAM} returns TOKEN"
        ),
    )
    parser.add_argument("--version", action="version", version=f"{NAME} {VERSION}")
    for name in schema["required"]:
        parser.add_argument(name, help=schema["properties"][name]["description"])
    for name, spec in schema["properties"].items():
        if name in schema["required"]:
            continue
        settings = {"help": spec["description"]}
        if spec["type"] == "array":
            settings.update(action="extend", nargs="+")
        elif spec["type"] == "boolean":
            settings["action"] = "store_true"
        elif spec["type"] == "integer":
            settings["type"] = int
        elif "enum" in spec:
            settings["choices"] = spec["enum"]
            if name in {"currency", "destination"}:
                settings.update(type=str.upper, metavar=name.upper())
        parser.add_argument("--" + name.replace("_", "-"), **settings)
    return vars(parser.parse_args(argv))


def _command(argv):
    if argv and argv[0] == "track":
        return track_prices, _arguments("track", argv[1:], TRACK_SCHEMA)
    if argv and argv[0] == "history":
        return get_price_history, _arguments("history", argv[1:], HISTORY_SCHEMA)
    if argv and argv[0] == "returns":
        parser = JsonArgumentParser(prog=f"{_PROGRAM} returns")
        parser.add_argument("selection_token", help="An outbound's return_search_token")
        return search_return_flights, vars(parser.parse_args(argv[1:]))
    if argv and argv[0] == "dates":
        return search_dates, _arguments("dates", argv[1:], DATES_SCHEMA)
    if argv and argv[0] == "explore":
        return search_explore, _arguments("explore", argv[1:], EXPLORE_SCHEMA)
    return search_flights, _arguments("", argv, FLIGHTS_SCHEMA)


def run(argv) -> int:
    """Print one JSON result and return the process exit status."""
    try:
        action, args = _command(argv)
        output = LookupSession().run("cli", args, lambda: action(**args), cacheable=False)
        print(json.dumps(output, indent=2))
        return 0

    # Preserve machine-readable output for any upstream error at the CLI boundary.
    except Exception as e:  # pylint: disable=broad-exception-caught
        print(json.dumps({"error": str(e)}))
        return 1


def main():
    """Keep diagnostic warnings on stderr and JSON results on stdout."""
    logging.basicConfig(level=logging.WARNING)
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
