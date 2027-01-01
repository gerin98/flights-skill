# Flight Search Skill

Use the Flights MCP for Google Flights searches and fare comparisons. It defaults to one adult, economy, one way and USD. Quote the total for the requested group and link to the results on Google Flights.

## Setup

Install uv and run `uv sync --locked --managed-python` in the checkout. uv manages Python 3.15 and the project's virtual environment. Launch the MCP server with `/bin/sh /absolute/path/to/flights-skill/launch-mcp.sh`. Ensure uv is on the client's `PATH`, or set `UV_BIN` to the absolute uv executable path. See the [setup guide](docs/setup.md) for client configuration.

## Display flight cards

When a traveler asks to see a carousel, cards or a visual flight comparison, call `show_flights` directly with the same route and filters as `search_flights`. Skip a preliminary search. For round trips it compares confirmed pairs for the cheapest two selectable outbounds by default. Increase `top_n` up to 10 if the traveler wants broader coverage. The widget ranks up to ten results. Describe the trade-offs briefly and mention incomplete coverage when `partial` is true. If the host only returns text, use `itineraries` and each option's `booking_url` to summarize the results.

Browsing saves no prices. For reminders call `track_prices` directly. The [carousel guide](docs/carousel.md) covers interactive controls and local client support.

## Search a route

Call `search_flights` with `origin`, `destination` and `date`. Use three-letter airport codes or the supported metro codes `NYC` and `PAR`. Dates use `YYYY-MM-DD`. Supply `return_date` on or after departure for a round trip.

For the cheapest deals, set `sort_by` to `price` and compare the quotes directly. Keep basic economy in ordinary searches, including those with baggage filters. When the traveler wants to choose a seat in economy, set `exclude_basic_economy` to `true` on `search_flights` or `search_dates` unless they explicitly want basic fares included. Say that seat availability and fees are unverified. If free seat selection is required, treat matches as candidates until the fare terms confirm it.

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
| `exclude_basic_economy` | Defaults to `false`. Requests that Google exclude basic economy where supported. Use only with the economy cabin. |
| `carry_on_bags`, `checked_bags` | Request estimated fees for 0–1 carry-on and 0–2 checked bags. The search cannot confirm the allowance or every fee. |
| `airlines`, `exclude_airlines` | Arrays of two-character IATA marketing carrier codes such as `["AA", "BA"]`. Codeshares can have different operating airlines. |
| `alliances`, `exclude_alliances` | Arrays of `oneworld`, `skyteam` or `star_alliance`. Each segment must match an included airline or alliance when supplied. Exclusions take precedence. |
| `max_stops` | Stops allowed per direction. Use `0` for nonstop. |
| `departure_window`, `return_departure_window` | Separate airport-local departure windows. Include the start and exclude the end. Use `06-10`, `06:30-09:00` or `22-06` for an overnight window. |
| `min_layover_minutes`, `max_layover_minutes` | Apply to each connection. Nonstops qualify. Trips with unverifiable connections are omitted when these limits are set. |
| `max_duration_minutes` | Total minutes per direction, including layovers. |
| `currency`, `max_price` | Choose a supported currency code and an optional whole-unit price ceiling for the whole party and trip. Google supplies the quote in that currency. |
| `sort_by` | Choose `recommended`, `price`, `duration`, `departure` or `arrival`. Filtering and ordering precede the MCP limit of 10 flights. |

The original filters travel with each selection token. The MCP checks airline and alliance exclusions, exact departure minutes and overnight windows locally. Only Google can apply the basic economy exclusion. The Google Flights link may show a broader set of options. Results are limited to the inventory Google returns.

### Compare flights and share links

1. Check `search`, `currency`, `price_scope`, `result_scope` and `notes`. Use `price` for display and `price_amount` for comparison. A missing price is `null`. Never multiply by passenger count.
2. For round trips, `flights` lists outbound options with round-trip prices. For a specific outbound call `search_return_flights` with `selection_token` set to its `return_search_token`. Each return price covers `selected_outbound` and that return together. Never add the outbound price again.
3. For automatic pairing, pass `top_n` from 1 to 10 to `search_flights` with `return_date`. This checks up to that many distinct, cheapest selectable outbounds. Compare `pairs` by their full round-trip price. The MCP returns up to 10 pairs. Check `pairing.failed_outbounds` and `partial` for gaps. Omit `top_n` to avoid extra return lookups.
4. For a one-way itinerary, return option or complete pair, share a **View on Google Flights** link to `booking_url`. Use `return_search_url` for an outbound awaiting return selection. If `selection_unavailable` is true, give the user `search_url` and explain that the itinerary could not be resolved.
5. The MCP compares quoted prices. It cannot look up seller-specific fare tiers, exact bag charges or seat-selection terms. Leave unknown charges unverified and direct the traveler to the itinerary link or airline for confirmation.

Times are ISO-formatted local airport times without UTC offsets. Each journey's `duration_minutes` includes layovers. Its `segments` show individual flying times, marketing airline codes and flight numbers when available. `current_price` is Google's overall search assessment of low, typical or high, or `null` when unavailable.

## Compare dates

Call `search_dates` with `origin`, `destination`, `start_date` and `end_date` for up to 14 consecutive departure dates, inclusive. Use the same route filters. Set `trip_duration` to a positive number of nights for round trips. The tool performs one route search per day and ranks the cheapest selectable fare on each day by price. Use a round trip's `return_search_token` to compare returns or share the one-way result's `booking_url`.

Distinguish `empty_dates` with no matches from `failed_dates`, `unavailable_dates` without usable prices or selections, and `partial_dates` with incomplete coverage. Avoid claiming a cheapest date across an incomplete range.

## Explore destinations

Call `search_explore` with `origin` and `date`. Choose one mode.

- For a [fixed airport list](docs/filters.md#explore-destinations), use `destination` with `ANYWHERE` (default), `AFRICA`, `ASIA`, `EUROPE`, `NORTH_AMERICA`, `OCEANIA`, `SOUTH_AMERICA` or `SOUTHERN_EUROPE`. Each list skips the origin and its metro members.
- For a custom list, supply 1–5 distinct `candidates` such as `["CDG", "LHR", "MAD"]`.

Both modes run a route search per airport. They support `adults`, `cabin`, `currency`, `return_date` on or after departure, `max_price`, `max_stops`, `max_duration_minutes` and `limit` (1–50, default 10). Pass a destination's `search_arguments` into `search_flights` to confirm the itinerary and price.

Use `airports` to describe which routes were compared. If `partial` is true, report `failed_candidates` and `partial_candidates`. Only rank within the list, even when coverage is complete. Avoid claiming the cheapest fare across an entire region.

## Check for price drops

Use `track_prices` when the traveler requests ongoing price tracking. It saves local history. Pass the same dates, travelers, currency and route filters on each run. Use one airport, a metro or a region as the destination. For round trips it compares confirmed pairs, checking up to two outbounds by default. Set `min_drop` in whole currency units and `max_price` as an optional alert ceiling. See the [reminder example](docs/reminders.md).

Only send a price alert for a row of `checks` with `should_notify: true`. Include the route, dates, party total, currency, `reference_amount`, `drop_amount` and `booking_url`. A baseline or a repeated fare stays quiet. If `partial` is true, check each route separately. Avoid drawing conclusions about incomplete routes. For a past check, use `get_price_history` with the same trip criteria, omitting the alert thresholds. Never resend a historical drop as a new alert.

## Freshness and availability

For reminders, check `partial` before reporting that no fares matched. A positive `unpriced_count` means some matching flights had no price. A budget hides these flights because their eligibility is unknown. Confirm round-trip prices with a matching return.

When investigating a failed call, use `get_version` with no arguments to identify the connected server. Include its full `version` in the diagnosis. If `restart_required` is true, the local files have changed since startup. A fresh `python -m flights_skill --version` shows the build on disk. The log records the version that handled each failure.

Identical MCP searches can return a cached result for two minutes. Check `cache_age_seconds` and use `refresh: true` to request a fresh quote. Tracking always fetches fresh quotes. Partial results and errors are never cached. Each invocation allows up to 36 Google lookups, including retries. Narrow large searches if the request limit is reached. A Google access refusal pauses new lookups for a minute.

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
```
