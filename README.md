# Flights MCP

[![CI](https://github.com/gerin98/flights-skill/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/gerin98/flights-skill/actions/workflows/ci.yml)

Search Google Flights from the command line or an MCP client such as Codex or Claude Desktop.

## Features

- Search one-way and round-trip flights by airline, alliance, stops, departure time, layovers, duration, budget, cabin, baggage and passenger counts.
- Compare up to 14 departure dates, explore a region or compare up to five destination airports.
- Choose an outbound yourself or ask for automatic round-trip pairs. Each quote covers all requested passengers in your chosen currency. USD is the default.
- Look up fare tiers, baggage fees and seat-selection terms for a selected itinerary. Open the Google Flights link to book manually.

Search uses the unofficial [fast-flights](https://github.com/AWeirdDev/flights) library. Regional Explore reads Google's destination suggestions directly. Only fare details require a browser. No API key is needed. Google can change these interfaces or block requests.

## Setup

Install Git and [uv](https://docs.astral.sh/uv/getting-started/installation/), then run the following. uv installs Python 3.15 and the locked dependencies.

```sh
git clone https://github.com/gerin98/flights-skill.git
cd flights-skill
uv sync --locked --managed-python
```

Fare details use Google Chrome if installed. If you need Playwright Chromium, install it with this command.

```sh
uv run --locked --managed-python playwright install chromium
```

### Command line

Run these commands from the checkout. From another directory, add `--directory /absolute/path/to/flights-skill` after `uv run`. Use airport codes and future dates in `YYYY-MM-DD` format.

```sh
uv run --locked --managed-python python -m flights_skill JFK SFO 2027-05-01
```

Find nonstop American Airlines flights from New York to Paris. Ask for CAD and check matching returns for the two cheapest eligible outbounds.

```sh
uv run --locked --managed-python python -m flights_skill JFK CDG 2027-04-19 \
  --return-date 2027-04-27 --airlines AA --max-stops 0 --currency CAD --top-n 2
```

Compare departure dates for an eight-night trip, then explore Europe or compare specific airports.

```sh
uv run --locked --managed-python python -m flights_skill dates JFK CDG 2027-04-19 2027-04-21 \
  --trip-duration 8 --alliances oneworld --max-layover-minutes 150
uv run --locked --managed-python python -m flights_skill explore JFK 2027-04-19 --destination EUROPE
uv run --locked --managed-python python -m flights_skill explore JFK 2027-04-19 --candidates CDG LHR MAD
```

Use `--help` with any command to see its options. To select a return yourself, replace `RETURN_SEARCH_TOKEN` with an outbound's `return_search_token`. For fare details, use the `booking_token` from a one-way flight, a selected return or a complete pair.

```sh
uv run --locked --managed-python python -m flights_skill returns 'RETURN_SEARCH_TOKEN'
uv run --locked --managed-python python -m flights_skill fares 'BOOKING_TOKEN'
```

### Codex

From the checkout, register the MCP server and restart Codex.

```sh
codex mcp add flights --env "UV_BIN=$(command -v uv)" -- /bin/sh "$PWD/launch-mcp.sh"
```

### Claude Desktop

Add the server to `claude_desktop_config.json`, replace the example paths with your absolute paths, and restart Claude Desktop.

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

### MCP tools

| Tool | When to use it |
| --- | --- |
| `search_flights` | Find up to 10 matching flights. Set `return_date` and `top_n` to also see complete round-trip pairs. |
| `search_return_flights` | Select one outbound by its `return_search_token` and compare matching return options. |
| `get_booking_details` | Look up fare tiers for a selected one-way flight or complete round trip. |
| `search_dates` | Compare the cheapest selectable fare for each day in a range. Use `trip_duration` for a fixed number of nights. |
| `search_explore` | Find possible destinations. Pass a result's `search_arguments` to `search_flights` to confirm the fare. |

The MCP process caches up to 64 complete results in memory for two minutes. A cache hit includes `cache_age_seconds`. Set `refresh` to `true` for a fresh lookup. Separate CLI runs start fresh. The server spaces Google lookups at least one second apart, limits each call to 36 lookups including retries, and pauses new lookups for a minute after an access refusal. Check `partial` before treating a comparison as complete. See [SKILL.md](SKILL.md) for filters, limits and response fields.

## Development

### Project layout

| Path | Responsibility |
| --- | --- |
| [`flights_skill/cli.py`](flights_skill/cli.py) and [`server.py`](flights_skill/server.py) | Parse CLI arguments and handle MCP requests. Both call the same search and booking functions. |
| [`flights_skill/search/`](flights_skill/search/) | Start with `trips.py` for date comparisons and round trips, `routes.py` for outbounds and returns, or `explore.py` for destinations. `transport.py` fetches pages and `results.py` parses them. |
| [`flights_skill/booking/`](flights_skill/booking/) | `details.py` collects fare tiers, `browser.py` drives Playwright, `fares.py` parses fare cards, and `request.py` builds requests offline. |
| [`flights_skill/`](flights_skill/) | `google.py` handles shared Google fields and diagnostics, `session.py` manages caching and request limits, and `currency.py` handles prices. |
| [`tests/`](tests/) | Search, booking and interface tests live in separate directories. `fixtures.py` builds the synthetic responses they share. |

The CLI runs as `python -m flights_skill`. MCP clients use [`launch-mcp.sh`](launch-mcp.sh), which starts `python -u -m flights_skill.server` in the checkout.

### Offline checks

```sh
uv sync --locked --managed-python --dev
git ls-files -z '*.py' | xargs -0 uv run --locked --managed-python pylint
uv run --locked --managed-python python -m unittest discover -s tests -t . -v
```

[CI](.github/workflows/ci.yml) runs lint and tests on pushes, pull requests, and Mondays at 14:17 UTC. These tests use synthetic responses and never contact Google.

### Inspect a fare request offline

Pass a complete MCP booking token to the offline request builder.

```python
from flights_skill.booking import prepare_booking_request

request = prepare_booking_request(booking_token)
```

The result contains the `itinerary_url`, the `GetBookingResults` endpoint path in
`rpc_path`, and the form bytes in `body`. The URL’s `tfs` parameter uses the
[fast-flights Info protobuf](https://github.com/AWeirdDev/flights/blob/4261437c506b228d20969910178a19e6d1bd2592/fast_flights/pb/flights.proto)
with selected segments in field 4 of each `FlightData`. The separate `f.req` form
field carries nested JSON for an itinerary opened from that URL.
The offline form models selected flights, passengers, cabin and baggage. The URL
retains native filters. The form omits carrier, time, stop, price and duration
limits because their booking fields are unverified. The builder makes no network
calls and stores no browser session data.
The MCP still uses Playwright for live fare details.

### Local live check

The optional live test searches JFK–LAX eight weeks from today, selects a return one week later and checks for fare tiers with published baggage or seat terms. It only expands Google’s **View options** controls and never enters checkout. CI uses offline tests because Google can serve its generic Flights home page to a hosted runner even when the same query works locally.

Run the test locally with network access and Chrome or Playwright Chromium installed.

```sh
uv run --locked --managed-python python -m unittest -v tests.live_smoke
```

Each `[search]` line describes an attempt, the HTTP status, the structure of Google's `ds:1` data or the itinerary count. For an unreadable result, look for `html_bytes`, `ds:1_scripts` and `signals`. A short list may include `first_int`, a value whose meaning is unconfirmed without an explicit Google error status. These diagnostics omit raw page text, query strings, cookies and selection tokens.

A failure identifies the tool and the response or browser stage. HTTP 200 can still carry a Google error or lack flight data. A generic Flights home page means the selected itinerary did not load. A `GetBookingResults` error means the fare request failed before Google rendered the fare cards. Check these diagnostics in the test output or `mcp_server.log` before changing selectors. An HTTP 200 response on `/sorry/` is a Google traffic challenge. Consent screens, rate limits, and temporary upstream outages can fail the live check independently of offline CI. Restart an existing MCP server after updating the checkout so it loads the changes.

Keep `pyproject.toml` and `uv.lock` in sync. The project pins a fast-flights Git revision that includes fixes for best-flight results and missing fares.

## Credits

- Original MCP wrapper [Anmoldureha/flights-skill](https://github.com/Anmoldureha/flights-skill).
- Flight search library [AWeirdDev/flights](https://github.com/AWeirdDev/flights).
- Explore format and [recorded response](https://github.com/punitarani/fli/blob/main/tests/search/fixtures/explore_lon_southern_europe.bin) used for reference from [punitarani/fli](https://github.com/punitarani/fli).
