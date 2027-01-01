# Flights MCP

[![CI](https://github.com/gerin98/flights-skill/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/gerin98/flights-skill/actions/workflows/ci.yml)

Flights MCP is a local [Model Context Protocol](https://modelcontextprotocol.io/) server and command-line tool for Google Flights. Compare complete round trips, find cheaper dates or airports, and track price drops across searches. No Google API key is required.

[Quick start](#quick-start) · [Flight cards](#compare-flight-cards) · [Price tracking](#track-price-drops) · [All tools](#mcp-tools)

## Compare flight cards

> Show me flight cards for a round trip from Seattle to Los Angeles, June 8–15, 2027. Check the five cheapest outbound options for matching returns.

![Seattle to Los Angeles flight cards comparing the lowest fare, best value and fastest round trip](docs/images/flight-carousel.png)

*Sample fares for one traveler in economy. In this example, Delta costs $10 more than Alaska and saves 30 minutes across the two flights.*

In a local client that supports MCP Apps, [`show_flights`](docs/carousel.md) displays up to ten itineraries. Sort by price or travel time, expand the connections, and open a specific itinerary on Google Flights. Text-only clients receive the same options as JSON.

## Quick start

Install Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). From a terminal, clone the project and let uv install Python 3.15 and the locked dependencies.

```sh
git clone https://github.com/gerin98/flights-skill.git
cd flights-skill
uv sync --locked --managed-python
```

**Use an MCP client.** Follow the setup guide for [Codex](docs/setup.md#codex) or [Claude Desktop](docs/setup.md#claude-desktop). For other local clients, use `/bin/sh` as the command and the absolute path to [`launch-mcp.sh`](launch-mcp.sh) as its argument. Call `get_version` to check the connection without contacting Google.

**Use the terminal.** Run the example below from the project directory, substituting future travel dates as needed.

```sh
uv run --locked --managed-python python -m flights_skill SEA LAX 2027-06-08 \
  --return-date 2027-06-15 --top-n 5 --sort-by price
```

Look in `pairs` for complete round trips. Each price covers **both directions for all travelers**. Open a pair’s `booking_url` to review the exact flights and fare terms.

## Try asking

**Flexible dates**

> Find the cheapest nonstop round trip from New York to Paris for two adults on American or Delta. We can leave any day May 1–7, 2027 at 6 PM or later and stay seven nights. Include one checked bag, exclude basic economy and keep the total at or below US$1,500.

[See the MCP arguments and CLI command](docs/filters.md#new-york-to-paris) for this seven-day comparison.

**Flexible destination**

> Compare one-way flights from Chicago O’Hare to Lisbon, Madrid and Rome Fiumicino on September 10, 2027. Allow one stop at most and show the cheapest fare to each airport.

You can also choose a [regional airport list](docs/filters.md#explore-destinations). Each airport gets a separate search, and the results show which routes were checked.

## Track price drops

Call `track_prices` each time your agent or scheduler checks a trip. The first complete quote sets a silent baseline. A later quote triggers `should_notify` only when it sets a new low, meets your minimum drop from the baseline or last alert, and falls within your optional budget.

> Each morning, use `track_prices` to check Seattle to Los Angeles, June 8–15, 2027, for one adult. Check returns for the five cheapest outbounds. Set a minimum drop of US$25 and a maximum round-trip total of US$200. Only notify me when `should_notify` is true. Include the savings and a link to the itinerary.

For example, after a $220 baseline, a $195 quote qualifies. If the price rises and later returns to $195, the repeat stays quiet.

- **Flights MCP** checks fresh quotes and records the decision in local SQLite history. Ordinary searches and browsing cards leave that history untouched.
- **Your agent or scheduler** runs the checks and delivers notifications. Each run needs access to the same database. Keep the trip, filters, currency and `top_n` consistent so the quotes stay comparable.

[Set up a reminder](docs/reminders.md) · [Find the local database](docs/reminders.md#local-storage)

## MCP tools

| Tool | Use it to |
| --- | --- |
| `show_flights` | Compare selectable itineraries in an interactive carousel. |
| `search_flights` | Search one way or round trip. Add `top_n` to match returns automatically. |
| `search_return_flights` | Pick an outbound and see the total price with each available return. |
| `search_dates` | Compare up to 14 consecutive departure dates with an optional fixed stay. |
| `search_explore` | Compare a regional list or up to five airports you choose. |
| `track_prices` | Check for a new low on one route or independently for each airport in a region. |
| `get_price_history` | Read past quotes and decisions offline. |
| `get_version` | Identify the running build and check whether it needs a restart. |

[Search filters](docs/filters.md#route-and-date-filters) · [CLI examples](docs/setup.md#command-line) · [Agent instructions](SKILL.md) · [Upgrading from 1.x](docs/setup.md#upgrading-from-1x)

## Coverage and limitations

Flights MCP sends searches to Google Flights through the unofficial [fast-flights](https://github.com/AWeirdDev/flights) library. Google can change or block results. Check `partial` before concluding that a route has no matches. Round-trip comparisons cover the outbound options checked.

Bag fees are estimates. Excluding basic economy cannot guarantee seat selection or its price. Confirm fees and book with the airline or seller.

## Project background

This project began as a fork of [Anmoldureha/flights-skill](https://github.com/Anmoldureha/flights-skill). The original wrapper searched one-way flights for one adult. This fork adds multi-passenger searches, round-trip matching, flexible dates and destinations, interactive cards, and persistent price history.

See the [development guide](docs/development.md) for the project layout, tests, live checks and credits.
