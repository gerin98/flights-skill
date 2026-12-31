# Flight Search Skill

Use the Flights MCP for Google Flights searches and fare comparisons. It defaults to one adult, economy, one way and USD. Quote the total for the requested group and give the user a link to complete any booking manually.

## Setup

Install uv and run `uv sync --locked --managed-python` in the checkout. uv manages Python 3.15 and the project's virtual environment. Launch the MCP server with `/bin/sh /absolute/path/to/flights-skill/launch-mcp.sh`. Ensure uv is on the client's `PATH`, or set `UV_BIN` to the absolute uv executable path. See [README.md](README.md) for client configuration.

## Search a route

Call `search_flights` with `origin`, `destination` and `date`. Use three-letter airport codes or the supported metro codes `NYC` and `PAR`. Dates use `YYYY-MM-DD`. Supply `return_date` on or after departure for a round trip.

For example, this finds nonstop American Airlines flights and checks the two cheapest qualifying outbound options for matching returns.

```json
{
  "origin": "JFK",
  "destination": "CDG",
  "date": "2027-04-19",
  "return_date": "2027-04-27",
  "adults": 2,
  "airlines": ["AA"],
  "max_stops": 0,
  "currency": "CAD",
  "top_n": 2
}
```

### Optional filters

| Arguments | Meaning |
| --- | --- |
| `adults`, `children`, `infants_in_seat`, `infants_on_lap` | Integer counts. Include at least one adult and up to nine passengers total. Children are 2–11 and infants are under 2. Each lap infant needs an adult. |
| `cabin` | Choose `economy`, `premium-economy`, `business` or `first`. Verify mixed-cabin connections. |
| `carry_on_bags`, `checked_bags` | Request 0–1 carry-on and 0–2 checked bags. Confirm charges at the fare level. |
| `airlines`, `exclude_airlines` | Arrays of two-character IATA marketing carrier codes such as `["AA", "BA"]`. Codeshares can have different operating airlines. |
| `alliances`, `exclude_alliances` | Arrays of `oneworld`, `skyteam` or `star_alliance`. Each segment must match an included airline or alliance when supplied. Exclusions take precedence. |
| `max_stops` | Stops allowed per direction. Use `0` for nonstop. |
| `departure_window`, `return_departure_window` | Separate airport-local departure windows. Include the start and exclude the end. Use `06-10`, `06:30-09:00` or `22-06` for an overnight window. |
| `min_layover_minutes`, `max_layover_minutes` | Apply to each connection. Nonstops qualify. Trips with unverifiable connections are omitted when these limits are set. |
| `max_duration_minutes` | Total minutes per direction, including layovers. |
| `currency`, `max_price` | Choose a supported currency code and an optional whole-unit price ceiling for the whole party and trip. Google supplies the quote in that currency. |
| `sort_by` | Choose `recommended`, `price`, `duration`, `departure` or `arrival`. Filtering and ordering precede the MCP limit of 10 flights. |

The original filters travel with each selection token. Local checks include exclusions, exact departure minutes and overnight windows. The Google Flights link may show a broader set of options. Results are limited to the inventory Google returns.

### Select flights and check fares

1. Check `search`, `currency`, `price_scope`, `result_scope` and `notes`. Use `price` for display and `price_amount` for comparison. A missing price is `null`. Never multiply by passenger count.
2. For round trips, `flights` lists outbound options with round-trip prices. For a specific outbound call `search_return_flights` with `selection_token` set to its `return_search_token`. Each return price covers `selected_outbound` and that return together. Never add the outbound price again.
3. For automatic pairing, pass `top_n` from 1 to 10 to `search_flights` with `return_date`. This checks up to that many distinct, cheapest selectable outbounds. Compare `pairs` by their full round-trip price. The MCP returns up to 10 pairs. Check `pairing.failed_outbounds` and `partial` for gaps. Omit `top_n` to avoid extra return lookups.
4. Pass the `booking_token` from a one-way flight, return option or complete pair to `get_booking_details`. Report fare names, prices, published baggage allowances and fees, and seat-selection terms. Treat missing fees as unknown. Preserve the passenger and direction scope of bag charges in `baggage` and `fee_notes`. Individual seat prices can require the airline seat map.
5. Provide an **Open Google Flights to book** link to `booking_url`. The user completes the purchase manually. If `selection_unavailable` is true, give the user `search_url` and explain that the itinerary could not be resolved.

Times are ISO-formatted local airport times without UTC offsets. Each journey's `duration_minutes` includes layovers. Its `segments` show individual flying times, marketing airline codes and flight numbers when available. `current_price` is Google's overall search assessment of low, typical or high, or `null` when unavailable.

## Compare dates

Call `search_dates` with `origin`, `destination`, `start_date` and `end_date` for up to 14 consecutive departure dates, inclusive. Use the same route filters. Set `trip_duration` to a positive number of nights for round trips. The tool performs one route search per day and ranks the cheapest selectable fare on each day by price. Use a result's `return_search_token` or `booking_token` as above.

Distinguish `empty_dates` with no matches from `failed_dates`, `unavailable_dates` without usable prices or selections, and `partial_dates` with incomplete coverage. Avoid claiming a cheapest date across an incomplete range.

## Explore destinations

Call `search_explore` with `origin` and `date`. Choose one mode.

- For a region, use `destination` with `ANYWHERE` (default), `AFRICA`, `ASIA`, `EUROPE`, `NORTH_AMERICA`, `OCEANIA`, `SOUTH_AMERICA` or `SOUTHERN_EUROPE`. For round trips, set `return_date` 1–23 nights after departure.
- For a shortlist, supply 1–5 distinct `candidates` such as `["CDG", "LHR", "MAD"]`. These use regular route searches. Check `failed_candidates` for missing comparisons.

Both modes support `adults`, `cabin`, `currency`, `return_date`, `max_price`, `max_stops`, `max_duration_minutes` and `limit` (1–50, default 10). Treat regional fares as estimates. Pass a destination's `search_arguments` into `search_flights` to confirm the itinerary and price.

## Freshness and availability

Identical MCP calls can return a cached result for two minutes. Check `cache_age_seconds` and use `refresh: true` to request a fresh quote. Partial results and errors are never cached. Each invocation allows up to 36 Google lookups, including retries. Narrow large searches if the request limit is reached. A Google access refusal pauses new lookups for a minute.

Fare details use an isolated Chrome or Playwright Chromium browser. Install Chromium if needed with `uv run --locked --managed-python playwright install chromium`. The tool only expands fare options and never enters checkout. If Google blocks access, provide the manual link and explain which details remain unverified.

## Command line

Run these examples from the checkout. From another directory, add `--directory /absolute/path/to/flights-skill` after `uv run`. CLI flags use hyphens and lists take space-separated values. Each CLI run starts fresh.

```sh
uv run --locked --managed-python python -m flights_skill JFK SFO 2027-05-01
uv run --locked --managed-python python -m flights_skill JFK CDG 2027-04-19 \
  --return-date 2027-04-27 --adults 2 --airlines AA --max-stops 0 --top-n 2 --currency CAD
uv run --locked --managed-python python -m flights_skill dates JFK SFO 2027-05-01 2027-05-03 \
  --trip-duration 7 --departure-window 06:30-11:00 --max-layover-minutes 120
uv run --locked --managed-python python -m flights_skill explore JFK 2027-05-01 --candidates CDG LHR
uv run --locked --managed-python python -m flights_skill returns 'RETURN_SEARCH_TOKEN'
uv run --locked --managed-python python -m flights_skill fares 'BOOKING_TOKEN'
```
