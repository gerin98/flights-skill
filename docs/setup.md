# Set up Flights MCP

[Flights MCP](../README.md) · [Filter reference](filters.md) · [Development](development.md)

Start with the [installation commands](../README.md#quick-start). Run the commands below from the `flights-skill` directory.

## Codex

Register the MCP server and restart Codex.

```sh
codex mcp add flights --env "UV_BIN=$(command -v uv)" -- /bin/sh "$PWD/launch-mcp.sh"
```

## Claude Desktop

Run `pwd` and `command -v uv` to find the project directory and uv executable. Add the server to `claude_desktop_config.json`, replace the example paths with your absolute paths, and restart Claude Desktop.

```json
{
  "mcpServers": {
    "flights": {
      "command": "/bin/sh",
      "args": ["/absolute/path/to/flights-skill/launch-mcp.sh"],
      "env": {
        "UV_BIN": "/absolute/path/to/uv"
      }
    }
  }
}
```

## Command line

From another directory, add `--directory /absolute/path/to/flights-skill` after `uv run`. Use airport codes and future dates in `YYYY-MM-DD` format.

```sh
uv run --locked --managed-python python -m flights_skill JFK SFO 2027-05-01
```

Find nonstop American Airlines flights from New York to Paris. Ask for CAD and check matching returns for the two cheapest eligible outbounds.

```sh
uv run --locked --managed-python python -m flights_skill JFK CDG 2027-04-19 \
  --return-date 2027-04-27 --airlines AA --max-stops 0 --currency CAD --top-n 2
```

For economy travelers who want to choose a seat, ask Google to exclude basic economy. This example compares American Airlines quotes with one carry-on and one checked bag, cheapest first.

```sh
uv run --locked --managed-python python -m flights_skill JFK LAX 2027-05-01 \
  --airlines AA --carry-on-bags 1 --checked-bags 1 --exclude-basic-economy --sort-by price
```

Basic economy stays included by default. Google may ignore the exclusion on some routes. Bag counts request estimated fees. Search results alone cannot confirm every bag fee or whether you can choose a seat for free.

Compare departure dates for an eight-night trip, then search the [Europe airport list](filters.md#explore-destinations) or compare specific airports.

```sh
uv run --locked --managed-python python -m flights_skill dates JFK CDG 2027-04-19 2027-04-21 \
  --trip-duration 8 --alliances oneworld --max-layover-minutes 150
uv run --locked --managed-python python -m flights_skill explore JFK 2027-04-19 --destination EUROPE
uv run --locked --managed-python python -m flights_skill explore JFK 2027-04-19 --candidates CDG LHR MAD
```

Use `--help` with any command to see its options. To select a return yourself, replace `RETURN_SEARCH_TOKEN` with an outbound's `return_search_token`.

```sh
uv run --locked --managed-python python -m flights_skill returns 'RETURN_SEARCH_TOKEN'
```

The CLI prints JSON to standard output. It exits with status 1 on invalid search arguments or a failed lookup. Successful searches, including partial results, exit with status 0. Check `partial` before using an empty result to suppress a travel reminder.

See the [filter reference](filters.md) for the New York to Paris example, including the equivalent MCP arguments.

## Upgrading from 1.x

Version 2 removes the `get_booking_details` tool and the `fares` command. Restart the MCP after updating so your client refreshes its tool list. Use `booking_url` on one-way flights, matching returns and complete pairs to check fare tiers, sellers and seat fees on Google Flights. Existing search fields and return tokens still work.

## Check which version ran

Ask the connected MCP to call `get_version` with `{}`. It works offline, including during a Google cooldown. Save the full `version` string with any bug report. It includes the release, the Git commit when available, a `dirty` marker for uncommitted runtime changes, and a short fingerprint that distinguishes edits between commits.

The running process keeps its startup version. If `restart_required` is `true`, the Python sources, launcher, Python version file, project metadata or lockfile have changed since startup. Restart the Flights MCP in your client. A `null` value means the files could not be compared. To check the version a new process would load, run this command in the checkout.

```sh
uv run --locked --managed-python python -m flights_skill --version
```

The MCP reports its version in `initialize` under `serverInfo.version`, in tool responses under `result._meta.server_version`, and in errors under `error.data.server_version`. The server also writes the build, timestamp and process ID to `mcp_server.log` so you can trace a failure after a restart.
