# Price drop reminders

Run `track_prices` once per check, using the same trip details each time. Your scheduler needs access to the MCP and its persistent state directory. The MCP returns a decision. The scheduler determines when to run and delivers any notification.

## Example

> Every morning, check the nonstop round trip from Toronto to Vancouver for March 2–9, 2027. Use `track_prices` with the arguments below. Only notify me about a route whose `should_notify` is true. Include the previous reference price, the new total in CAD, the savings, both flights and the booking link. Don't describe an incomplete search as a price change.

```json
{
  "origin": "YYZ",
  "destination": "YVR",
  "date": "2027-03-02",
  "return_date": "2027-03-09",
  "max_stops": 0,
  "currency": "CAD",
  "min_drop": 25,
  "max_price": 350
}
```

Or run these commands from the checkout. The second command reads saved observations offline.

```sh
uv run --locked --managed-python python -m flights_skill track YYZ YVR 2027-03-02 \
  --return-date 2027-03-09 --max-stops 0 --currency CAD --min-drop 25 --max-price 350
uv run --locked --managed-python python -m flights_skill history YYZ YVR 2027-03-02 \
  --return-date 2027-03-09 --max-stops 0 --currency CAD
```

## When to notify

The first complete quote sets a silent baseline. Each check compares the cheapest selectable total for all passengers against that route's past quotes. A new low must beat the baseline or last alert by at least `min_drop` (default 1 whole currency unit) and meet the optional `max_price` ceiling. Prices above the ceiling still count toward history. Small decreases can accumulate.

| Total in CAD | Decision with the example settings |
| ---: | --- |
| 380 | Set the baseline |
| 360 | Stay quiet because the fare is over budget |
| 350 | Alert once for a drop of 30 |
| 370 | Stay quiet |
| 350 | Stay quiet because this matches the previous low |
| 340 | Stay quiet because the drop since the alert is only 10 |
| 325 | Alert for a drop of 25 from 350 |

- The top-level `should_notify` is true if any entry in `checks` qualifies. Use only entries with their own `should_notify: true`. Each has a current `booking_url`. The `drop_amount` is measured from `reference_amount`, which can differ from `previous_amount` on the last check.
- Keep dates, travelers, cabin, bags, currency and [filters](filters.md) consistent. Each combination has its own history. Changing the alert thresholds keeps the same history. Different matching flights can supply the lowest total on different days.
- For round trips only confirmed pairs count. By default the tool checks matching returns for up to two of the cheapest selectable outbounds. Set `top_n` from 1 to 10 to change that depth. Each depth has separate history. Quotes cover the options Google returned and the pairs checked.
- A [region](filters.md#explore-destinations) such as `EUROPE` checks each airport independently. Checking the same airport directly uses its existing history. A partial regional result can still have alerts for complete routes. Failed, incomplete, stale and empty checks never update that route's history.
- Tracking always fetches fresh prices. The MCP records an alert decision before returning it. If delivery fails, repeating the same check will stay quiet. Use `get_price_history` with the same trip criteria and without `min_drop` or `max_price` to inspect past decisions. It returns the newest 30 observations per route by default. Set `limit` from 1 to 100.

## Local storage

Only `track_prices` writes history. The SQLite file is `~/.local/state/flights-skill/prices.sqlite3`, or `$XDG_STATE_HOME/flights-skill/prices.sqlite3` when that environment variable points to an absolute directory. The CLI and server share this file when they use the same state directory. Use a separate directory per user. A new or ephemeral directory starts a new history.

The database contains a hash of the trip criteria, UTC timestamps, amounts and decisions. It omits raw routes, itineraries, links and tokens. Treat it as private. Observations persist until removed. To clear all history, stop clients using the database and remove the file. The next complete quote will set a new baseline.
