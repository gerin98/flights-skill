# Search filters and examples

[Flights MCP](../README.md) · [Setup](setup.md) · [Development](development.md)

## Choose a search

| Goal | MCP tool | CLI |
| --- | --- | --- |
| [Compare flight cards](carousel.md) | `show_flights` | MCP Apps widget |
| Find flights on specific dates | `search_flights` | `ORIGIN DESTINATION DATE` |
| Compare departure dates | `search_dates` | `dates ORIGIN DESTINATION START END` |
| Match a return to one outbound | `search_return_flights` | `returns TOKEN` |
| Explore a region or shortlist | `search_explore` | `explore ORIGIN DATE` |
| [Check for a price drop](reminders.md) | `track_prices` | `track ORIGIN DESTINATION DATE` |
| Read saved quotes offline | `get_price_history` | `history ORIGIN DESTINATION DATE` |
| Check the version | `get_version` (running server) | `--version` (local files) |

The CLI uses `uv run --locked --managed-python python -m flights_skill` followed by the arguments above. Replace underscores in MCP options with hyphens for CLI flags, such as `max_price` → `--max-price`. Lists take space-separated values.

## New York to Paris

The [README example](../README.md#try-asking) compares seven departure dates for a seven-night trip. Use future dates when running the example.

Pass these arguments to the `search_dates` MCP tool.

```json
{
  "origin": "NYC",
  "destination": "PAR",
  "start_date": "2027-05-01",
  "end_date": "2027-05-07",
  "trip_duration": 7,
  "adults": 2,
  "airlines": ["AA", "DL"],
  "max_stops": 0,
  "departure_window": "18-24",
  "checked_bags": 1,
  "exclude_basic_economy": true,
  "max_price": 1500,
  "currency": "USD"
}
```

Run the same search from the project directory with the CLI.

```sh
uv run --locked --managed-python python -m flights_skill dates NYC PAR 2027-05-01 2027-05-07 \
  --trip-duration 7 --adults 2 --airlines AA DL --max-stops 0 \
  --departure-window 18-24 --checked-bags 1 --exclude-basic-economy \
  --max-price 1500 --currency USD
```

The results show the lowest selectable quote found for each departure date, cheapest first. The $1,500 ceiling covers both adults and both directions. For a date you like, pass its `return_search_token` to `search_return_flights` as `selection_token` to check actual return options. Each return price already includes the outbound.

## Route and date filters

`search_flights` and `search_dates` share the same filters except for the date inputs and automatic pairing. Defaults are one adult, economy, one way and USD. Use dates in `YYYY-MM-DD` format.

| Route and dates | What to supply |
| --- | --- |
| `origin`, `destination` | Three-letter airport codes or the metro codes `NYC` (JFK, EWR, LGA) and `PAR` (CDG, ORY, BVA). |
| `date`, `return_date` | For `search_flights`, supply a departure date. Add a return date on or after departure for a round trip. |
| `start_date`, `end_date` | For `search_dates`, supply both dates. Compare up to 14 consecutive departure dates, including both endpoints. |
| `trip_duration` | For `search_dates`, supply a positive number of nights for round trips. Omit for one-way searches. |

| Price and ranking | How it works |
| --- | --- |
| `max_price` | Maximum total for all travelers, including the return if requested. Enter a positive whole number. |
| `currency` | Use one of 71 supported codes, such as `USD`, `CAD`, `EUR` or `GBP`. The budget uses this currency too. |
| `sort_by` | Use `recommended` (default), `price`, `duration`, `departure` or `arrival`. Sorting happens before the MCP limit of 10 flights. Date comparisons and round-trip pairs always rank by price. |
| `top_n` | With `search_flights` and a `return_date`, check matching returns for 1–10 of the cheapest selectable outbounds. The MCP shows up to 10 complete pairs in `pairs`. |

Route searches apply `max_price` locally to Google's returned quotes. The budget stays in the search links and selection tokens. If every matching quote exceeds the budget, a complete search returns an empty list. If Google omits any matching fares, `unpriced_count` reports how many and `partial` is true. A budget excludes those unpriced options from the list.

| Airlines and timing | How it works |
| --- | --- |
| `airlines`, `exclude_airlines` | Include or exclude up to 50 two-character airline codes per list. Use `["AA", "DL"]` for American or Delta. |
| `alliances`, `exclude_alliances` | Include or exclude full members of `oneworld`, `skyteam` or `star_alliance`. |
| `departure_window`, `return_departure_window` | Set outbound and return departures separately in local airport time. The start is inclusive and the end is exclusive. Use `06:30-11:00` or `22-06` for an overnight window. |
| `max_stops` | Maximum stops per direction. Set `0` for nonstop. |
| `min_layover_minutes`, `max_layover_minutes` | Set either or both limits for each connection. Nonstops qualify automatically. Flights with unverifiable layover times are omitted when a limit applies. |
| `max_duration_minutes` | Maximum time per direction, including layovers. Use `480` for eight hours. |

Each segment must match an allowed airline or alliance when you specify either list. Exclusions take precedence. The filter uses the airline marketing the flight, so a codeshare can have a different operating airline.

| Passengers, cabin and bags | Options |
| --- | --- |
| `adults`, `children` | 1–9 adults and 0–8 children aged 2–11. The whole group can have up to nine travelers, including infants. |
| `infants_in_seat`, `infants_on_lap` | For infants under two, request 0–8 in their own seats and 0–4 on laps. Each lap infant needs an adult. |
| `cabin` | `economy` (default), `premium-economy`, `business` or `first`. Check individual segments on mixed-cabin flights. |
| `exclude_basic_economy` | Defaults to `false`. Set to `true` in economy when seat choice matters. Some routes may ignore this preference. It cannot confirm a free seat choice. |
| `carry_on_bags`, `checked_bags` | Request estimated fees for 0–1 carry-on and 0–2 checked bags. Verify allowances and final charges with the airline. |

## Return flights and links

- `search_return_flights` inherits the original filters from the outbound's `return_search_token`. To change them, run a new search.
- For a one-way flight, a matching return or a complete pair, open `booking_url` to review the itinerary on Google Flights. For an outbound awaiting return selection, open `return_search_url`.
- If `selection_unavailable` is true, use `search_url` to review the broader results. Google Flights may show additional flights because the MCP checks some filters locally.

## Explore destinations

Use `search_explore` with an `origin` and `date`. Choose one of two ways to search.

| Option | What to supply |
| --- | --- |
| `destination` | Choose a regional airport list below. The default is `ANYWHERE`. |
| `candidates` | A list of 1–5 distinct airport codes, such as `["CDG", "LHR", "MAD"]`. Omit the region when comparing specific airports. |

The tool runs a regular route search for each airport. Regional lists skip the origin and any airports in the origin metro. For instance, a search from `PAR` to `EUROPE` skips `CDG`.

| Region | Airports |
| --- | --- |
| `ANYWHERE` | JFK, LHR, HND, GRU, SYD |
| `AFRICA` | CAI, CMN, NBO, JNB, ACC |
| `ASIA` | HND, SIN, BKK, DEL, ICN |
| `EUROPE` | LHR, CDG, MAD, FCO, AMS |
| `NORTH_AMERICA` | JFK, LAX, YYZ, MEX, MIA |
| `OCEANIA` | SYD, MEL, AKL, BNE, NAN |
| `SOUTH_AMERICA` | GRU, BOG, LIM, SCL, EZE |
| `SOUTHERN_EUROPE` | LIS, MAD, BCN, FCO, ATH |

Both modes support `return_date` on or after departure, `adults`, `cabin`, `currency`, `max_price`, `max_stops` and `max_duration_minutes`. The tool ranks the cheapest selectable fare per airport before applying `limit` (1–50, default 10). You can get up to one result per airport. Use a result's `search_arguments` with `search_flights` to check the itinerary and match a return.

The `airports` field shows the scope of the comparison. A complete result covers that list only. Check `failed_candidates` for failed or skipped lookups and `partial_candidates` for airports with incomplete fares or itinerary details. Either condition sets `partial` to true. Access blocks stop the search.

## Freshness and coverage

The MCP caches up to 64 complete search results for two minutes. A cache hit includes `cache_age_seconds`. Use `refresh: true` on any search tool to fetch new quotes. Each CLI run starts fresh. Price tracking always fetches live quotes and never caches notification decisions.

Check `partial` before comparing results. For gaps, look at `failed_dates`, `failed_candidates` or `pairing.failed_outbounds`. The server spaces Google requests at least one second apart, allows up to 36 lookups per call including retries, and pauses for a minute after an access refusal. See [the agent instructions](../SKILL.md) for more about results and error handling.
