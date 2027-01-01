# Flights MCP

[![CI](https://github.com/gerin98/flights-skill/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/gerin98/flights-skill/actions/workflows/ci.yml)

Compare Google Flights prices in **Codex**, **Claude Desktop** or your **terminal**. Find cheaper dates, match round trips and get direct itinerary links. No API key or browser setup required.

## Try asking

> Find the cheapest nonstop round trip from New York to Paris for two adults on American or Delta. We can leave any day May 1–7 at 6 PM or later and stay seven nights. We’d like to choose our seats and check one bag. Our total budget is US$1,500.

[See this search as MCP arguments or a CLI command](docs/filters.md#new-york-to-paris)

## Compare flight cards

> Use `show_flights` to compare round trips from Seattle to Los Angeles, June 8–15, 2027. Check the five cheapest outbound options for matching returns.

![Seattle to Los Angeles flight cards showing the lowest fare, best value and fastest round trip](docs/images/flight-carousel.png)

*Sample fares and schedules for one traveler in economy.*

Use [the carousel](docs/carousel.md) in a local client that renders MCP Apps. Compare up to ten itineraries, expand connections and open the selected trip on Google Flights. Clients without a widget renderer get the same options as JSON.

## What you can filter

| Filter | Options |
| --- | --- |
| Route and dates | One way or round trip, airports or metro areas, up to 14 departure dates, length of stay |
| Price | Total budget for all travelers in any of 71 currencies |
| Airlines | Include or exclude airlines and alliances |
| Schedule | Separate departure windows for each direction, maximum travel time |
| Connections | Nonstop or a stop limit, minimum and maximum layover times |
| Travelers | Adults, children and infants on laps or in seats |
| Cabin and bags | Economy through first class, skip basic economy, carry-on and checked bags |
| Sort order | Recommended, price, duration, departure or arrival |

**Flexible destination?** Compare a [regional airport list](docs/filters.md#explore-destinations) or choose up to five airports of your own. Each airport gets a separate Google Flights search.

Bag fees are estimates. Excluding basic economy depends on the route and doesn't guarantee free seat selection. Check fare terms on Google Flights before buying.

## Track price drops

Call [`track_prices`](docs/reminders.md) on each run of a reminder. The first complete quote sets a silent baseline. Later checks flag new lows for the same trip and filters. Set a minimum drop or budget to reduce alerts. For a region, each airport has its own history.

Tracking is opt-in and saves prices locally. The caller handles scheduling and notification delivery.

## Quick start

Install Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). The setup command installs Python 3.15 and the project dependencies.

```sh
git clone https://github.com/gerin98/flights-skill.git
cd flights-skill
uv sync --locked --managed-python
```

[Connect Codex](docs/setup.md#codex) · [Connect Claude Desktop](docs/setup.md#claude-desktop) · [Use the command line](docs/setup.md#command-line)

[Upgrading from 1.x](docs/setup.md#upgrading-from-1x) · [Agent instructions](SKILL.md) · [Development and credits](docs/development.md)

Flights MCP uses the unofficial [fast-flights](https://github.com/AWeirdDev/flights) library. Google can change or block access to results.
