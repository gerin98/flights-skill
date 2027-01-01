"use strict";

const root = document.getElementById("app");
const bridge = connectFlights(render, message => root.replaceChildren(el("p", "notice", message)));

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function group(className, ...children) {
  const node = el("div", className);
  node.append(...children);
  return node;
}

const paths = {
  next: "M9 5l7 7-7 7", previous: "M15 5l-7 7 7 7", down: "M5 9l7 7 7-7",
  outbound: "M3 12h18m-6-6 6 6-6 6", return: "M21 12H3m6-6-6 6 6 6",
  trip: "M3 8h18l-5-5m5 13H3l5 5", external: "M6 18 18 6M7 6h11v11",
  chart: "M3 4v16h18M6 14l5-5 4 4 6-8",
  plane: "m2 10 6 1 11-1q3 0 3 2t-3 2L8 13l-6 1 2-2Z M10 11 7 3l3 1 6 7M10 13l-3 8 3-1 6-7",
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("icon", name);
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", paths[name]);
  svg.append(path);
  return svg;
}

function button(label, className, click) {
  const node = el("button", className, label);
  node.type = "button";
  node.addEventListener("click", click);
  return node;
}

function select(label, choices, change) {
  const node = el("select");
  node.setAttribute("aria-label", label);
  for (const [id, text] of choices) node.add(new Option(text, id));
  node.addEventListener("change", change);
  return node;
}

const minutes = n => n < 60 ? n + "m" : Math.floor(n / 60) + "h" + (n % 60 ? " " + n % 60 + "m" : "");
const day = iso => new Date(iso.slice(0, 10) + "T00:00Z");
const date = iso => day(iso).toLocaleDateString("en-US", {
  timeZone: "UTC", month: "short", day: "numeric"
});
const clock = iso => iso.slice(11, 16);
const legs = item => [item.outbound, item.inbound].filter(Boolean);
const duration = item => legs(item).reduce((sum, j) => sum + j.duration_minutes, 0);
const stops = item => Math.max(...legs(item).map(j => j.stops));
const amount = item => item.price_amount;
const priceOrder = (a, b) => amount(a) - amount(b) || duration(a) - duration(b);
const speedOrder = (a, b) => duration(a) - duration(b) || priceOrder(a, b);

function airline(item) {
  const names = [...new Set(legs(item).map(j => j.name))].join(" + ");
  const code = item.outbound.segments[0].airline;
  const logo = el("span", "logo", code);
  if (/^[A-Z0-9]{2,3}$/.test(code)) {
    const image = el("img");
    image.alt = "";
    image.referrerPolicy = "no-referrer";
    image.onload = () => logo.replaceChildren(image);
    image.src = "https://www.gstatic.com/flights/airline_logos/70px/" + code + ".png";
  }
  const title = el("strong", "airline", names);
  title.title = names;
  return group("carrier", logo, title);
}

// Offset-free airport times are comparable only at the same airport. Prefer
// elapsed journey time for a single connection, including DST changes.
function connections(journey) {
  const segments = journey.segments;
  const total = journey.duration_minutes - segments.reduce((n, s) => n + s.duration_minutes, 0);
  const waits = segments.slice(1).map((leg, i) => {
    const prev = segments[i];
    const place = leg.origin === prev.destination ? leg.origin : prev.destination + " → " + leg.origin;
    const gap = (Date.parse(leg.departure + "Z") - Date.parse(prev.arrival + "Z")) / 60000;
    return {place, gap: segments.length === 2 ? total : gap};
  });
  const verified = waits.every(w => w.gap >= 0 && w.place.length === 3) &&
    waits.reduce((sum, w) => sum + w.gap, 0) === total;
  return waits.map(w => (verified ? minutes(w.gap) + " in " : "") + w.place);
}

function journeyRow(journey, returning) {
  const {segments, departure, arrival} = journey;
  const waits = connections(journey);
  const days = (day(arrival) - day(departure)) / 86400000;
  const end = el("strong", "", clock(arrival));
  if (days) end.append(el("sup", "", (days > 0 ? "+" : "") + days));
  const label = returning ? "Return" : "Outbound";
  const route = group("route",
    group("airport", el("strong", "", clock(departure)), el("span", "", segments[0].origin)),
    group("path", el("span", "", minutes(journey.duration_minutes)),
      group("line", icon("plane")),
      el("span", "", waits.length ? waits.length + (waits.length === 1 ? " stop" : " stops") : "Nonstop")),
    group("airport", end, el("span", "", segments.at(-1).destination)));
  const row = group("journey", group("direction", icon(returning ? "return" : "outbound"),
    el("span", "", label + " · " + date(departure))), route);
  if (waits.length) row.append(el("div", "connection", waits.join(" · ")));
  return row;
}

function details(item) {
  const node = el("details", "details");
  const summary = el("summary", "", "Flight details");
  summary.append(icon("down"));
  node.append(summary);
  for (const journey of legs(item)) {
    const waits = connections(journey);
    const list = el("ol", "segments");
    for (const [i, leg] of journey.segments.entries()) {
      const line = el("li");
      const start = date(leg.departure) + " · " + clock(leg.departure) + " " + leg.origin;
      const end = date(leg.arrival) + " · " + clock(leg.arrival) + " " + leg.destination;
      line.append(el("strong", "", leg.airline + " " + leg.flight_number + " · " + minutes(leg.duration_minutes)),
        el("div", "", start), el("div", "", end));
      if (waits[i]) line.append(el("div", "wait", "Connection · " + waits[i]));
      list.append(line);
    }
    node.append(list);
  }
  return node;
}

function card(item, badge, currency, index, count) {
  const node = el("article", "card");
  node.setAttribute("aria-label", "Option " + (index + 1) + " of " + count);
  const price = group("fare", el("strong", "", item.price.replace(currency + " ", "")),
    el("span", "", currency + " total"));
  if (badge) price.append(el("span", "badge", badge));
  node.append(airline(item), price, journeyRow(item.outbound, false));
  if (item.inbound) node.append(journeyRow(item.inbound, true));
  const link = el("a", "primary", "View on Google Flights");
  link.append(icon("external"));
  bridge.bookingLink(link, item.booking_url, () => {
    link.replaceChildren("Couldn’t open link. Try again.");
  });
  node.append(details(item), link);
  return node;
}

function ranking(items) {
  const cheapest = [...items].sort(priceOrder)[0];
  const fastest = [...items].sort(speedOrder)[0];
  // Equal importance for normalized fare and total journey time in this set.
  const costRange = Math.max(...items.map(amount)) - amount(cheapest) || 1;
  const timeRange = Math.max(...items.map(duration)) - duration(fastest) || 1;
  const score = i => (amount(i) - amount(cheapest)) / costRange +
    (duration(i) - duration(fastest)) / timeRange;
  const valueOrder = (a, b) => score(a) - score(b) || priceOrder(a, b);
  const best = [...items].sort(valueOrder)[0];
  const badge = i => {
    if (items.length < 2) return "";
    if (i === cheapest && i === fastest) return "Lowest & fastest";
    if (i === cheapest) return "Lowest fare";
    if (i === fastest) return "Fastest";
    return i === best ? "Best value" : "";
  };
  return {badge, valueOrder};
}

let resizeStrip;
function results(data) {
  const items = data.itineraries;
  const strip = el("div", "strip");
  strip.tabIndex = 0;
  strip.setAttribute("role", "region");
  strip.setAttribute("aria-label", "Flight options. Use left and right arrows to browse.");
  const sort = select("Sort flights", [["price", "Lowest fare"], ["speed", "Fastest"],
    ["value", "Best value"], ["departure", "Departure"], ["arrival", "Arrival"]], update);
  const searchOrder = data.search.sort_by;
  if (searchOrder === "recommended") sort.add(new Option("Search order", "recommended"));
  sort.value = searchOrder === "duration" ? "speed" : searchOrder || "price";
  const stopCounts = [...new Set(items.map(stops))].sort((a, b) => a - b);
  const stopFilter = select("Filter by stops per direction", [["all", "All stops"],
    ...stopCounts.map(n => [String(n), n === 0 ? "Nonstop" : "Up to " + n + (n === 1 ? " stop" : " stops")])], update);
  const counter = el("span", "counter");
  counter.setAttribute("aria-live", "polite");
  function move(direction) {
    const step = strip.children[1]?.offsetLeft - strip.children[0].offsetLeft;
    if (step) strip.scrollBy({left: direction * step});
  }
  function arrow(name, label, direction) {
    const btn = button("", "arrow", () => move(direction));
    btn.append(icon(name));
    btn.setAttribute("aria-label", label);
    return btn;
  }
  const prev = arrow("previous", "Previous flight", -1);
  const next = arrow("next", "Next flight", 1);
  const navigation = group("navigation", counter, prev, next);
  function position() {
    const end = strip.scrollWidth - strip.clientWidth;
    prev.disabled = strip.scrollLeft < 2;
    next.disabled = end - strip.scrollLeft < 2;
    prev.hidden = next.hidden = end <= 1;
    const first = strip.getBoundingClientRect().left;
    const count = strip.children.length;
    const width = strip.clientWidth;
    const visible = [...strip.children].map((node, i) => {
      const bounds = node.getBoundingClientRect();
      return bounds.left >= first - 2 && bounds.right <= first + width + 2 ? i + 1 : null;
    }).filter(Boolean);
    if (end <= 1) counter.textContent = count + (count === 1 ? " flight" : " flights");
    else if (visible.length) {
      const range = visible.length === 1 ? visible[0] : visible[0] + "–" + visible.at(-1);
      counter.textContent = range + " / " + count;
    }
  }
  resizeStrip = new ResizeObserver(position);
  resizeStrip.observe(strip);
  strip.addEventListener("scroll", position, {passive: true});
  strip.addEventListener("keydown", event => {
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      move(event.key === "ArrowRight" ? 1 : -1);
    }
  });
  function update() {
    const shown = items.filter(i => stopFilter.value === "all" || stops(i) <= Number(stopFilter.value));
    const {badge, valueOrder} = ranking(shown);
    const compare = {price: priceOrder, speed: speedOrder, value: valueOrder,
      departure: (a, b) => a.outbound.departure.localeCompare(b.outbound.departure),
      arrival: (a, b) => a.outbound.arrival.localeCompare(b.outbound.arrival)};
    if (compare[sort.value]) shown.sort(compare[sort.value]);
    strip.replaceChildren(...shown.map((item, i) => card(item, badge(item), data.currency, i, shown.length)));
    strip.scrollTo({left: 0, behavior: "instant"});
    requestAnimationFrame(position);
  }
  update();
  const controls = group("controls", sort);
  if (stopCounts.length > 1) controls.append(stopFilter);
  controls.append(navigation);
  return group("results", controls, strip);
}

function historyPlot(rows, currency) {
  const amounts = rows.map(row => row.price_amount);
  const format = n => currency + " " + n.toLocaleString("en-US");
  const low = Math.min(...amounts);
  const plot = group("plot", el("strong", "", "Last saved " + format(amounts[0])),
    el("span", "", "Low " + format(low)));
  if (rows.length > 1) {
    const range = Math.max(...amounts) - low;
    const chart = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    chart.setAttribute("viewBox", "0 0 320 54");
    chart.setAttribute("role", "img");
    chart.setAttribute("aria-label", "Saved trip prices, oldest first, in " + currency + " " +
      [...amounts].reverse().join(", "));
    const line = document.createElementNS(chart.namespaceURI, "polyline");
    line.setAttribute("points", [...amounts].reverse().map((n, i) =>
      (4 + 312 * i / (amounts.length - 1)) + "," + (range ? 49 - 44 * (n - low) / range : 27)).join(" "));
    chart.append(line);
    plot.append(chart);
  }
  plot.append(el("small", "", rows.length + (rows.length === 1 ? " saved check" : " saved checks") +
    " · " + date(rows.at(-1).checked_at) + (rows.length > 1 ? " – " + date(rows[0].checked_at) : "")));
  return plot;
}

function tracking(data) {
  const args = Object.fromEntries(Object.entries(data.search).filter(([key, value]) =>
    value != null && !["trip_type", "sort_by", "max_price"].includes(key)));
  if (data.top_n) args.top_n = data.top_n;
  const panel = el("div", "panel");
  panel.hidden = true;
  const saved = el("div");
  const status = el("p", "status");
  status.setAttribute("role", "status");
  const drop = el("input");
  drop.type = "number";
  drop.value = "25";
  drop.min = "1";
  drop.required = true;
  const label = el("label", "", "Minimum drop (" + data.currency + ")");
  label.append(drop);
  const submit = button("Check & save price", "primary", check);
  const info = "This tracks the original search, regardless of the card or display filters. " +
    (data.search.max_price ? "Alert ceiling " + data.currency + " " + data.search.max_price + ". " : "") +
    "Each click checks a fresh price and saves a complete quote locally. " +
    "The first quote sets a baseline. Saving a drop here can silence a later reminder " +
    "for the same fare. No schedule or message is created.";
  panel.append(saved, el("p", "", info), group("record", label, submit), status);

  async function history() {
    try {
      const result = await bridge.call("get_price_history", args);
      const rows = result.checks[0].observations;
      saved.replaceChildren(rows.length ? historyPlot(rows, data.currency) :
        el("strong", "", "No saved prices for this trip yet."));
    } catch {
      saved.textContent = "Couldn’t load price history.";
    }
  }
  async function check() {
    if (!drop.reportValidity()) return;
    submit.disabled = toggle.disabled = true;
    status.textContent = "Checking live prices…";
    try {
      const options = {...args, min_drop: Number(drop.value)};
      if (data.search.max_price) options.max_price = data.search.max_price;
      const result = await bridge.call("track_prices", options);
      const item = result.checks[0];
      const labels = {
        no_match: "No matching trip. Nothing saved.",
        incomplete: "Incomplete search. Nothing saved.",
        failed: "Search failed. Nothing saved.",
        stale: "A newer check is already saved.",
        baseline: "Baseline saved.", no_new_low: "No new low.",
        below_threshold: "New low below the minimum drop.",
        over_budget: "New low above the price ceiling.",
        price_drop: "Price dropped by " + data.currency + " " + item.drop_amount + "."
      };
      status.textContent = (item.price ? item.price + " · " : "") + (labels[item.status] || item.status);
      await history();
    } catch {
      status.textContent = "Couldn’t confirm the check. Review history before retrying.";
    } finally {
      submit.disabled = toggle.disabled = false;
    }
  }
  const toggle = button("Price history & tracking", "toggle", async () => {
    panel.hidden = !panel.hidden;
    toggle.setAttribute("aria-expanded", String(!panel.hidden));
    if (panel.hidden) return;
    saved.textContent = "Loading saved prices…";
    submit.disabled = toggle.disabled = true;
    await history();
    submit.disabled = toggle.disabled = false;
  });
  toggle.prepend(icon("chart"));
  toggle.append(icon("down"));
  toggle.setAttribute("aria-expanded", "false");
  return group("tracking", toggle, panel);
}

function render(data) {
  resizeStrip?.disconnect();
  const s = data.search;
  const people = s.adults + s.children + s.infants_in_seat + s.infants_on_lap;
  const title = el("h1");
  title.append(s.origin, icon(s.return_date ? "trip" : "outbound"), s.destination);
  const firstYear = s.date.slice(0, 4);
  const lastYear = (s.return_date || s.date).slice(0, 4);
  const dates = date(s.date) + (firstYear !== lastYear ? ", " + firstYear : "") +
    (s.return_date ? " – " + date(s.return_date) : "") + ", " + lastYear;
  const cabin = s.cabin[0].toUpperCase() + s.cabin.slice(1).replace("-", " ");
  const subtitle = dates + " · " + people + (people === 1 ? " traveler" : " travelers") + " · " + cabin;
  const header = group("header", title, el("span", "", subtitle));
  root.replaceChildren(header);
  if (data.partial) root.append(el("p", "notice", "Partial results. Some fares or flight details are missing."));
  if (data.itineraries.length) root.append(results(data));
  else root.append(el("p", "empty", data.partial ?
    "No complete itineraries to show. Try searching again." :
    "No selectable flights matched. Try different dates or fewer filters."));
  const notes = ["Local times", "Total for " + (people === 1 ? "one traveler" : "all travelers")];
  if (data.outbounds_checked != null) notes.push("Returns checked for " + data.outbounds_checked +
    (data.outbounds_checked === 1 ? " outbound" : " outbounds"));
  if (data.cache_age_seconds != null) notes.push("Cached " + data.cache_age_seconds + "s ago");
  root.append(el("p", "fine", notes.join(" · ")));
  const conditions = data.notes.filter(n => !/^(Prices are Google|Checked returns|Some prices)/.test(n));
  if (conditions.length || data.itineraries.length > 1) {
    const more = el("details", "terms");
    const summary = el("summary", "", s.checked_bags || s.carry_on_bags || s.exclude_basic_economy ?
      "Check bag and seat fees · Fare details" : "Fare details & ranking");
    summary.append(icon("down"));
    more.append(summary);
    for (const note of conditions) more.append(el("p", "", note));
    if (data.itineraries.length > 1) more.append(el("p", "",
      "Rankings compare only the options shown. Best value gives equal weight to price and total travel time, each scaled to the displayed range."));
    root.append(more);
  }
  if (bridge.canCall()) root.append(tracking(data));
}

bridge.start();
