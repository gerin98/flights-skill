# Development

[Flights MCP](../README.md) · [Setup](setup.md) · [Filter reference](filters.md)

## Project layout

| Path | Responsibility |
| --- | --- |
| [`flights_skill/version.py`](../flights_skill/version.py) | Identify the running build and check local files for updates. |
| [`flights_skill/cli.py`](../flights_skill/cli.py) and [`server.py`](../flights_skill/server.py) | Parse CLI arguments and handle MCP requests. Both call the same search functions. |
| [`flights_skill/search/`](../flights_skill/search/) | Start with `trips.py` for date comparisons and round trips, `routes.py` for outbounds and returns, or `explore.py` for destinations. `transport.py` fetches pages and `results.py` parses them. |
| [`flights_skill/carousel.py`](../flights_skill/carousel.py) and [`ui/`](../flights_skill/ui/) | Prepare card data and serve a self-contained HTML template through MCP resources. |
| [`flights_skill/tracking.py`](../flights_skill/tracking.py) and [`history.py`](../flights_skill/history.py) | Match comparable fares and record price checks and alert decisions in SQLite. |
| [`flights_skill/booking/`](../flights_skill/booking/) | `request.py` builds a selected itinerary request offline for inspection. |
| [`flights_skill/`](../flights_skill/) | `google.py` handles shared Google fields and diagnostics, `session.py` manages caching and request limits, and `currency.py` handles prices. |
| [`tests/`](../tests/) | Search, booking and interface tests live in separate directories. `fixtures.py` builds the synthetic responses they share. |

The CLI runs as `python -m flights_skill`. MCP clients use [`launch-mcp.sh`](../launch-mcp.sh), which starts `python -u -m flights_skill.server` in the checkout.

## Offline checks

```sh
uv sync --locked --managed-python --dev
git ls-files -z '*.py' | xargs -0 uv run --locked --managed-python pylint
uv run --locked --managed-python python -m unittest discover -s tests -t . -v
```

[CI](../.github/workflows/ci.yml) runs lint and tests on pushes, pull requests, and Mondays at 14:17 UTC. These tests use synthetic responses and never contact Google.

## Test the carousel in a browser

The optional browser check requires Node.js 22 or newer and an installed Google Chrome. From the project root after syncing Python dependencies, use a temporary directory for Playwright Core.

```sh
browser_deps=$(mktemp -d)
npm install --prefix "$browser_deps" --ignore-scripts --no-audit --no-fund playwright-core
NODE_PATH="$browser_deps/node_modules" node --test tests/carousel_smoke.cjs
```

The test loads the actual resource from a local MCP process, embeds it in a sandboxed Chrome iframe and simulates host messages, booking and price checks. It uses synthetic flights and intercepts browser network requests. See [the carousel guide](carousel.md) for local usage.

## Inspect a fare request offline

The Python helper can inspect a complete `booking_token` from a one-way flight, return option or round-trip pair. It makes no network calls. Neither the CLI nor the MCP invokes the helper.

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
retains native filters. The form omits the basic economy exclusion and limits on
carriers, times, stops, prices and duration because their booking fields are
unverified.

## Local live check

Run this optional check locally with network access. It searches JFK–LAX eight weeks ahead, selects an outbound, then looks for a priced return one week later. The test verifies that the Google Flights link matches both journeys without opening it. CI runs offline tests only.

```sh
uv run --locked --managed-python python -m unittest -v tests.live_smoke
```

Each `[search]` line describes an attempt, the HTTP status, the structure of Google's `ds:1` data or the itinerary count. For an unreadable result, look for `html_bytes`, `ds:1_scripts` and `signals`. A short list may include `first_int`, a value whose meaning is unconfirmed without an explicit Google error status. These diagnostics omit raw page text, query strings, cookies and selection tokens.

HTTP 200 can still carry an error or a generic Flights home page with no flight data. Check the diagnostic output for the failing search or return step. A redirect to `/sorry/` indicates a traffic challenge. Consent screens, rate limits and temporary outages can also prevent live searches.

## Versioning

For a release, bump `__version__` in `flights_skill/__init__.py` and `version` in `pyproject.toml`, then run `uv lock`. The offline tests check all three versions. The project pins a fast-flights Git revision that includes fixes for best-flight results and missing fares.

## Credits

- Original MCP wrapper [Anmoldureha/flights-skill](https://github.com/Anmoldureha/flights-skill).
- Flight search library [AWeirdDev/flights](https://github.com/AWeirdDev/flights).
- Metro location identifiers in the offline booking request use [punitarani/fli](https://github.com/punitarani/fli) as a reference.
