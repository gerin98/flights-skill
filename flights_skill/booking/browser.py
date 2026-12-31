"""Load fare tiers in an isolated browser without entering checkout."""

import logging
import re
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error as BrowserError, sync_playwright
from selectolax.lexbor import LexborHTMLParser

from ..google import AccessError, ResponseError, callback_data, check_response
from ..session import wait_for_request
from .fares import BOOK_BUTTON, parse_booking_page

_LOG = logging.getLogger(__name__)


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
            _LOG.warning("Fare expansion failed (%s)", _browser_reason(error))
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
        if any(parse_booking_page(html, currency)[0] for html in pages):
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


def fetch_booking_pages(url, *, warnings=None):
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
                    _LOG.warning("Google Flights fare lookup failed on %s: %s", view, error)
            raise RuntimeError("Google Flights fare lookup failed. " + " | ".join(failures))
        except BrowserError as error:
            raise RuntimeError(f"Browser page setup failed ({_browser_reason(error)})") from error
        finally:
            browser.close()
