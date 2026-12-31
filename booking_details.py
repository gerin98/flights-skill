"""Read fare-specific baggage and seat information without entering airline checkout."""

import logging
import re
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error as BrowserError, sync_playwright
from selectolax.lexbor import LexborHTMLParser

from fare_currency import format_price, matches_currency
from request_controls import wait_for_request
from flight_selection import decode_booking_token, flight_url, selected_query
from google_flights import AccessError, ResponseError, callback_data, check_response


BOOK_BUTTON = 'button[aria-label^="Continue to book with "]'
PAGE_ERROR = re.compile(
    r"Oops, something went wrong|No results returned|unusual traffic|"
    r"Find and book cheap flights worldwide", re.I,
)


def _browser_reason(error):
    # Playwright call logs can include complete URLs, tokens and local paths.
    network = re.search(r"net::ERR_[A-Z_]+", str(error))
    return network.group() if network else type(error).__name__


def _launch_browser(playwright):
    try:
        return playwright.chromium.launch(channel="chrome", headless=True)
    except BrowserError as chrome_error:
        try:
            return playwright.chromium.launch(headless=True)
        except BrowserError as error:
            raise RuntimeError(
                f"Browser launch failed (Chrome: {_browser_reason(chrome_error)}, "
                f"Chromium: {_browser_reason(error)}). Check browser permissions or run "
                "'uv run playwright install chromium'."
            ) from error


def _check_booking_access(requests):
    """Reject refusals even when other fare cards have already rendered."""
    for request in tuple(requests):
        response = request.response()
        if response is not None and response.status in (403, 429):
            raise AccessError(f"GetBookingResults HTTP {response.status}. Retry later.")


def _booking_status(requests):
    """Only report the HTTP and application status of the completed fare request."""
    if not requests:
        return "no completed GetBookingResults request"
    response = requests[-1].response()
    if response is None:
        return "no GetBookingResults response"
    status = f"GetBookingResults HTTP {response.status}"
    # Google can return a framed RPC error even on an HTTP 200 itinerary page.
    match = re.search(
        r'\["wrb\.fr",null,null,null,null,\[(\d+),null,\[\["type.googleapis.com/'
        r'travel\.frontend\.flights\.ErrorResponse"', response.text(),
    )
    return f"{status}, error code {match[1]}" if match else status


def _page_diagnostic(page, requests):
    """Report safe page signals even when the wait for fare controls timed out."""
    try:
        check_response(page.url, 200)
        parser = LexborHTMLParser(page.content())
        body = page.locator("body").inner_text(timeout=1000)
        message = PAGE_ERROR.search(body)
        if message and "unusual traffic" in message.group().lower():
            raise AccessError("Google reported unusual traffic. Retry later.")
        try:
            callback_data(parser)
            callback = "ds:1 present"
        except ResponseError as error:
            callback = str(error)
        return (
            f"{message.group() + ', ' if message else ''}{callback}, "
            f"{_booking_status(requests)}, "
            f"booking options text={'booking options' in body.lower()}, "
            f"fare buttons={len(parser.css(BOOK_BUTTON))}, "
            f"fare headings={len(parser.css('h3.DllrY'))}"
        )
    except BrowserError as error:
        return f"page inspection failed ({_browser_reason(error)})"


def _expand_options(page, options, requests):
    """Only expand Google fare tiers. Never interact with a Continue button."""
    pages = [page.content()]
    buttons = page.locator(BOOK_BUTTON)
    for _ in range(5):
        check_response(page.url, 200)
        _check_booking_access(requests)
        if not options.count():
            return pages, False
        before = buttons.count()
        try:
            wait_for_request()
            options.first.click(timeout=2500)
            # The click can finish before the fare cards are rendered.
            buttons.nth(before).wait_for(state="attached", timeout=4000)
        except BrowserError as error:
            logging.warning("Fare expansion failed (%s)", _browser_reason(error))
            pages.append(page.content())
            return pages, True
        pages.append(page.content())
    return pages, bool(options.count())


def _navigate(page, url):
    """Let an intermediate Google session page finish its browser redirect."""
    wait_for_request()
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=15000)
    except BrowserError as error:
        raise ResponseError(f"navigation failed ({_browser_reason(error)})") from error
    if response is None:
        raise ResponseError("navigation returned no HTTP response")
    if urlsplit(page.url).path == "/sgsync" and response.status == 200:
        try:
            page.wait_for_url(lambda target: urlsplit(target).path != "/sgsync",
                              wait_until="domcontentloaded", timeout=3000)
        except BrowserError as error:
            raise ResponseError(
                f"Google session redirect failed (/sgsync, HTTP 200, {_browser_reason(error)})"
            ) from error
    check_response(page.url, response.status)
    return response.status


def _load_fares(page, url, requests):
    status = _navigate(page, url)
    currency = parse_qs(urlsplit(url).query).get("curr", ["USD"])[0]
    options = page.get_by_role("button", name="View options", exact=True)
    buttons = page.locator(BOOK_BUTTON)
    problem = page.get_by_text(PAGE_ERROR)
    try:
        ready = buttons.or_(options).or_(problem).filter(visible=True)
        ready.first.wait_for(timeout=12000)
        check_response(page.url, status)
        pages, incomplete = _expand_options(page, options, requests)
        check_response(page.url, status)
        _check_booking_access(requests)
        if any(_parse_booking_page(html, currency)[0] for html in pages):
            return pages, incomplete
        reason = f"No readable booking fares in {currency}"
    except BrowserError as error:
        reason = f"fare rendering failed ({_browser_reason(error)})"
    raise ResponseError(f"{reason}, HTTP {status}, {_page_diagnostic(page, requests)}")


def _fare_page(browser):
    # Google can serve the generic Flights home page to HeadlessChrome even for
    # a valid selected itinerary. Use the installed browser's desktop UI version.
    page = browser.new_page(locale="en-US")
    agent = page.evaluate("navigator.userAgent")
    if "HeadlessChrome/" in agent:
        page.close()
        page = browser.new_page(
            locale="en-US", user_agent=agent.replace("HeadlessChrome/", "Chrome/"),
        )
    return page


def _fetch_booking_pages(url, *, warnings=None):
    """Use the selected itinerary on both the booking and search views."""
    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        try:
            page = _fare_page(browser)
            requests = []

            def record_booking(request):
                if urlsplit(request.url).path.endswith("/GetBookingResults"):
                    requests.append(request)

            page.on("requestfinished", record_booking)
            failures = []
            for candidate in (url, url.replace("/flights/search?", "/flights/booking?")):
                try:
                    requests.clear()
                    pages, incomplete = _load_fares(page, candidate, requests)
                    if incomplete and warnings is not None:
                        warnings.append("Some fare options could not be expanded. "
                                        "Check booking_url for the full selection.")
                    return pages
                except ResponseError as error:
                    _check_booking_access(requests)
                    view = urlsplit(candidate).path.rsplit("/", 1)[-1]
                    failures.append(f"{view}: {error}")
                    logging.warning("Google Flights fare lookup failed on %s: %s", view, error)
            raise RuntimeError("Google Flights fare lookup failed. " + " | ".join(failures))
        except BrowserError as error:
            raise RuntimeError(f"Browser page setup failed ({_browser_reason(error)})") from error
        finally:
            browser.close()


def _fare_card(button):
    node = button.parent
    while node is not None:
        if len(node.css(BOOK_BUTTON)) > 1:
            break
        if node.css_first("h3.DllrY") is not None:
            return node
        node = node.parent
    return None


def _baggage_text(item):
    # The accessible label avoids duplicating the visible version of the same fee.
    accessible = item.css_first(".HeMQ4")
    return (accessible or item).text(separator=" ", strip=True)


def _seller_price(button, currency):
    label = " ".join(button.attributes.get("aria-label", "").split())
    match = re.fullmatch(
        r"Continue to book with (.+) for ([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?) (.+)", label,
    )
    if match is None or not matches_currency(match[3], currency):
        return None
    value = match[2].replace(",", "")
    return match[1], float(value) if "." in value else int(value)


def _parse_booking_page(html, currency="USD"):
    parser = LexborHTMLParser(html)
    fares = []
    for button in parser.css(BOOK_BUTTON):
        quote = _seller_price(button, currency)
        if quote is None:
            continue
        seller, price = quote
        card = _fare_card(button)
        fare_type, baggage, features = None, [], []
        if card is not None:
            fare_type = card.css_first("h3.DllrY").text(strip=True)
            seller = seller.removesuffix(", " + fare_type)
            baggage = [_baggage_text(item) for item in card.css('ul[jsname="vNB5le"] li')]
            features = [item.text(strip=True) for item in card.css(".hEkLUb")]
        seat_selection = next((s for s in features if "seat selection" in s.lower()), None)
        fares.append({
            "book_with": seller.removesuffix(" airline"),
            "fare_type": fare_type, "price": format_price(price, currency), "price_amount": price,
            "baggage": baggage, "seat_selection": seat_selection,
            "features": features, "details_available": card is not None,
        })
    policies = [{"name": a.text(strip=True), "url": a.attributes["href"]}
                for a in parser.css('a[href]') if "bag policy" in a.text().lower()]
    fee_notes = [node.text(separator=" ", strip=True) for node in parser.css("div.ML8Iie")
                 if "fees" in node.text().lower()]
    return fares, policies, fee_notes


def get_booking_details(booking_token: str) -> dict:
    """Return Google's fare tiers for an exact selected itinerary, with a manual booking link."""
    request, selections = decode_booking_token(booking_token)
    url = flight_url(selected_query(request, selections))
    fares, policies, fee_notes = {}, {}, set()
    warnings = []
    for html in _fetch_booking_pages(url, warnings=warnings):
        page_fares, page_policies, page_notes = _parse_booking_page(html, request.currency)
        for fare in page_fares:
            fares[(fare["book_with"], fare["fare_type"], fare["price"])] = fare
        for policy in page_policies:
            policies[policy["url"]] = policy
        fee_notes.update(page_notes)
    if not fares:
        raise ValueError(
            f"No readable booking fares in {request.currency}. Open booking_url manually."
        )
    return {
        "source": "Google Flights", "currency": request.currency, "search": request.metadata(),
        "selected_flights": selections, "booking_url": url,
        "price_scope": f"{request.trip_type}_all_passengers",
        "booking_options": list(fares.values()), "baggage_policies": list(policies.values()),
        "fee_notes": sorted(fee_notes), "partial": bool(warnings),
        "notes": [
            *warnings,
            "Fare prices and baggage/seat terms are reported by Google for the selected flights. "
            "Baggage amounts are reported separately from fare totals.",
            "Missing bag or seat details are unknown. Exact prices for individual "
            "seats may require the airline seat map. Confirm final availability at checkout.",
            "Open booking_url to choose the fare and book manually. No booking was made.",
        ],
    }
