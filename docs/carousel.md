# Compare flight cards

`show_flights` runs a single route search and displays up to ten selectable itineraries in a local client that renders [MCP Apps](https://developers.openai.com/plugins/build/chatgpt-ui). Try asking the following question in a chat with Flights enabled.

> Show me flight cards for a round trip from Seattle to Los Angeles, June 8–15, 2027. Check the five cheapest outbound options for matching returns.

![Flight carousel comparing Alaska Airlines, Delta and United round trips from Seattle to Los Angeles](images/flight-carousel.png)

*Sample fares and schedules for one traveler in economy.*

Or call `show_flights` directly.

```json
{
  "origin": "SEA",
  "destination": "LAX",
  "date": "2027-06-08",
  "return_date": "2027-06-15",
  "top_n": 5,
  "currency": "USD"
}
```

## Using the carousel

- Swipe, use the navigation buttons or focus the cards and use the left and right arrow keys. Expand **Flight details** for segment numbers, airport-local times and connections. The day offset by an arrival time is relative to that journey's departure date.
- Each card shows the trip total for the entire party. Round trips include both flights and a link to the selected itinerary on Google Flights. Bag charges, seat selection and cabin details still need confirmation.
- The tool accepts [route filters](filters.md). It defaults to price order and checks returns for up to two of the cheapest selectable outbounds. Increase `top_n` for more outbounds. The search limit and retry budget still apply. A partial result can omit cheaper options.
- Sorting and filtering in the widget compare the displayed options. Best value weighs normalized trip cost and combined journey time equally. Use `refresh: true` for fresh quotes. Airline logos load from Google's `www.gstatic.com` using the marketing carrier code. The card shows the code if an image cannot load.
- **Price history & tracking** is available when the host allows the widget to call tools. Expanding it reads saved checks for the original trip, including the same `top_n`. **Check & save price** runs a fresh [tracking check](reminders.md) with the entered minimum drop. This can record a price drop before another reminder checks it. It does not schedule notifications. Scrolling, filtering and opening booking links leave history untouched.
- Only `show_flights` attaches a widget. Text-only hosts can use the `itineraries` array. Existing search, CLI and reminder calls keep their existing response formats.

## Local setup

Use the existing [stdio launcher](setup.md). Restart the local MCP process after updating and confirm `show_flights` appears in the tool list. The connected `get_version` should return `restart_required: false`. Each change to the widget generates a new resource URI so the host can distinguish updated templates.

A client needs MCP Apps support to display the cards inline. If the client displays JSON, the tool still works. The [offline browser check](development.md#test-the-carousel-in-a-browser) exercises the widget in a local test host.
