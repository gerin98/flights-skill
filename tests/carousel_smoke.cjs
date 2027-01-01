// Optional browser check. Run with Playwright Core and Chrome as described in docs/development.md.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { chromium } = require("playwright-core");

function resource() {
  const requests = [
    { id: 1, method: "initialize", params: { protocolVersion: "2025-11-25" } },
    { method: "notifications/initialized" }, { id: 2, method: "tools/list" }
  ];
  function send(rows) {
    const input = rows.map(row => JSON.stringify({ jsonrpc: "2.0", ...row }) + "\n").join("");
    const stdout = execFileSync(process.env.PYTHON || ".venv/bin/python",
      ["-m", "flights_skill.server"], { input, encoding: "utf8" });
    return JSON.parse(stdout.trim().split("\n").at(-1)).result;
  }
  const show = send(requests).tools.find(tool => tool.name === "show_flights");
  const uri = show._meta.ui.resourceUri;
  return send([...requests, { id: 3, method: "resources/read", params: { uri } }]).contents[0].text;
}

function flight(price, stops) {
  const segment = {
    airline: "AA", flight_number: "123", origin: "JFK", destination: "SFO",
    departure: "2027-03-04T11:30", arrival: "2027-03-04T14:30", duration_minutes: 360,
  };
  const segments = stops ? [
    { ...segment, destination: "ORD", arrival: "2027-03-04T13:00", duration_minutes: 150 },
    { ...segment, origin: "ORD", departure: "2027-03-04T14:00", arrival: "2027-03-04T16:00",
      duration_minutes: 240 },
  ] : [segment];
  return {
    price: "$" + price, price_amount: price,
    booking_url: "https://www.google.com/travel/flights/search?test=" + price,
    outbound: { name: "AA <b>Test</b>", departure: segment.departure, stops,
      arrival: segments.at(-1).arrival, duration_minutes: stops ? 450 : 360, segments },
  };
}

test("sandboxed MCP Apps carousel", async t => {
  const browser = await chromium.launch({ channel: "chrome", args: ["--disable-gpu"] });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 370, height: 1200 }, reducedMotion: "reduce" });
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  // No network, including airline logos. Exercise the airline code fallback.
  await page.route("**/*", route => route.request().url() === "https://example.org/host"
    ? route.fulfill({ contentType: "text/html", body: '<iframe sandbox="allow-scripts"></iframe>' })
    : route.abort());
  await page.goto("https://example.org/host");
  await page.evaluate(({ html, data }) => {
    const frame = document.querySelector("iframe");
    frame.style = "border:0;width:100%";
    const send = message => frame.contentWindow.postMessage({ jsonrpc: "2.0", ...message }, "*");
    window.calls = [];
    window.notify = (method, params) => send({ method, params });
    window.onmessage = ({ data: rpc }) => {
      const answer = result => send({ id: rpc.id, result });
      switch (rpc.method) {
        case "ui/initialize":
          answer({ protocolVersion: "2026-01-26", hostContext: { theme: "dark" },
            hostCapabilities: { openLinks: {}, serverTools: {} } });
          break;
        case "ui/notifications/initialized":
          window.notify("ui/notifications/tool-result", { structuredContent: data });
          break;
        case "ui/notifications/size-changed": frame.height = rpc.params.height; break;
        case "ui/open-link": window.link = rpc.params.url; answer({}); break;
        case "tools/call": {
          window.calls.push(rpc.params);
          const observations = [375, 400].map(price_amount => ({ checked_at: "2027-01-01", price_amount }));
          const item = rpc.params.name === "get_price_history" ? { observations } :
            { status: "price_drop", price: "$375", drop_amount: 25 };
          answer({ content: [{ type: "text", text: JSON.stringify({ checks: [item] }) }] });
          break;
        }
      }
    };
    frame.srcdoc = html;
  }, {
    html: resource(),
    data: {
      search: { origin: "JFK", destination: "SFO", date: "2027-03-04", return_date: null,
        adults: 2, children: 0, infants_on_lap: 0, infants_in_seat: 0, cabin: "economy",
        max_price: 450, checked_bags: 1, sort_by: "price", trip_type: "one-way" },
      itineraries: [flight(300, 1), flight(375, 0), flight(350, 1)], currency: "USD", notes: [],
    },
  });
  const ui = page.frameLocator("iframe");
  const first = ui.locator(".card").first();
  assert.equal(await first.locator(".airline").innerText(), "AA <b>Test</b>");
  assert.equal(await first.locator(".connection").innerText(), "1h in ORD");
  assert.equal(await ui.locator("html").getAttribute("data-theme"), "dark");
  await ui.getByLabel("Next flight").click();
  await ui.getByText("2 / 3").waitFor();
  await ui.getByLabel("Sort flights").selectOption("speed");
  assert.equal(await first.locator(".fare strong").innerText(), "$375");
  await ui.getByLabel("Filter by stops per direction").selectOption("0");
  assert.equal(await ui.locator(".card").count(), 1);
  await first.getByText("Flight details").click();
  await first.getByText(/AA 123/).waitFor();
  await first.getByText("Flight details").click();
  await first.locator("a").click();
  await page.waitForFunction(() => Boolean(window.link));
  assert.equal(await page.evaluate(() => window.link), flight(375, 0).booking_url);
  assert.deepEqual(await page.evaluate(() => window.calls), []);
  await ui.getByText("Price history & tracking").click();
  await ui.locator(".plot svg").waitFor();
  // Wait for the simulated host to apply the size notification after the chart loads.
  const height = await ui.locator("body").evaluate(body => Math.ceil(body.getBoundingClientRect().height));
  await page.waitForFunction(n => document.querySelector("iframe").offsetHeight >= n, height);
  await ui.getByText("Check & save price").press("Enter");
  await ui.getByText(/Price dropped/).waitFor();
  const [read, track] = await page.evaluate(() => window.calls);
  assert.equal(read.name, "get_price_history");
  assert.equal(track.name, "track_prices");
  assert.equal(read.arguments.checked_bags, 1);
  for (const option of ["return_date", "trip_type", "sort_by", "max_price", "min_drop"]) {
    assert.equal(option in read.arguments, false);
  }
  assert.deepEqual(track.arguments, { ...read.arguments, max_price: 450, min_drop: 25 });
  await page.evaluate(items => window.notify("ui/notifications/tool-result", {
    structuredContent: {
      search: { origin: "JFK", destination: "SFO", date: "2027-12-30", return_date: "2028-01-03",
        adults: 1, children: 0, infants_on_lap: 0, infants_in_seat: 0, cabin: "economy",
        sort_by: "recommended" },
      itineraries: items, currency: "USD", notes: [], partial: true,
    },
  }), [flight(510, 0), flight(300, 1)]);
  await ui.getByText(/Dec 30, 2027 – Jan 3, 2028/).waitFor();
  assert.equal(await ui.getByLabel("Sort flights").inputValue(), "recommended");
  assert.equal(await first.locator(".fare strong").innerText(), "$510");
  await ui.getByText(/Partial results/).waitFor();
  await page.evaluate(() => window.notify("ui/notifications/tool-cancelled", {}));
  await ui.getByText("Flight search cancelled.").waitFor();
  assert.deepEqual(errors, []);
});
