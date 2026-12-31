"""Simulate Playwright navigation, rendered controls and failures without network access."""

# pylint: disable=missing-function-docstring

import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError, TimeoutError as BrowserTimeout

from flights_skill.booking import get_booking_details
from flights_skill.booking.browser import fetch_booking_pages
from flights_skill.booking.fares import BOOK_BUTTON
from flights_skill.google import AccessError
from flights_skill.search.options import SearchRequest
from flights_skill.search.selection import encode_selection
from flights_skill.session import LookupSession
from tests.fixtures import fare_html


URL = "https://www.google.com/travel/flights/search?tfs=private&hl=en&curr=USD"


class BookingBrowserTests(unittest.TestCase):
    """Exercise the real fetch loop with an isolated fake browser."""

    def setUp(self):
        playwright = self.enterContext(patch("flights_skill.booking.browser.sync_playwright"))
        launch = playwright.return_value.__enter__.return_value.chromium.launch
        self.browser = launch.return_value
        self.page = self.browser.new_page.return_value
        self.page.url = URL
        self.page.evaluate.return_value = "HeadlessChrome/159.0.0.0 Safari/537.36"
        self.page.goto.return_value.status = 200
        self.page.content.return_value = fare_html()
        self.options = self.page.get_by_role.return_value
        self.options.count.return_value = 0
        self.buttons = self.page.locator.return_value
        self.buttons.inner_text.return_value = ""

        def check_closed():
            self.assertGreater(launch.call_count, 0)
            self.assertEqual(self.browser.close.call_count, launch.call_count)

        self.addCleanup(check_closed)

    def test_browser_uses_installed_desktop_version_for_selected_itinerary(self):
        fetch_booking_pages(URL)
        self.browser.new_page.assert_called_with(
            locale="en-US", user_agent="Chrome/159.0.0.0 Safari/537.36",
        )
        self.page.close.assert_called_once()

    def test_generic_flights_home_page_retries_with_original_selection(self):
        self.page.content.side_effect = [
            "<html>Find and book cheap flights worldwide</html>",
            "<html>Find and book cheap flights worldwide</html>", fare_html(),
        ]
        self.buttons.inner_text.return_value = "Find and book cheap flights worldwide"
        with self.assertLogs(level="WARNING") as logs:
            self.assertEqual(fetch_booking_pages(URL), [fare_html()])
        self.assertIn("Find and book cheap flights worldwide", logs.output[0])
        self.assertEqual(self.page.goto.call_count, 2)

    def test_booking_rpc_error_is_detected_even_with_valid_ds1_and_http_200(self):
        request = Mock(url="https://www.google.com/_/FlightsFrontendUi/data/"
                       "travel.frontend.flights.FlightsFrontendService/GetBookingResults?private")
        response = request.response.return_value
        response.status = 200
        response.text.return_value = (
            '269\n[["wrb.fr",null,null,null,null,[13,null,'
            '[["type.googleapis.com/travel.frontend.flights.ErrorResponse","private"]]]]]'
        )

        def navigate(*_args, **_kwargs):
            self.page.on.call_args.args[1](request)
            return Mock(status=200)

        self.page.goto.side_effect = navigate
        self.page.content.return_value = '<script class="ds:1">callback({data:[[]]})</script>'
        self.buttons.inner_text.return_value = "Oops, something went wrong."
        expected = "GetBookingResults HTTP 200, error code 13"
        with self.assertRaisesRegex(RuntimeError, expected) as err:
            fetch_booking_pages(URL)
        self.assertNotIn("private", str(err.exception))

    def test_expands_view_options_before_any_continue_button(self):
        self.page.content.side_effect = ["<button>View options</button>", fare_html()]
        self.options.count.side_effect = [1, 0]
        self.buttons.count.return_value = 0
        pages = fetch_booking_pages(URL)
        self.assertIn(fare_html(), pages)
        self.page.get_by_role.assert_called_once_with("button", name="View options", exact=True)
        self.page.locator.assert_called_with(BOOK_BUTTON)
        self.options.first.click.assert_called_once()
        self.buttons.nth.assert_called_once_with(0)
        self.buttons.nth.return_value.wait_for.assert_called_once()
        self.buttons.first.click.assert_not_called()
        self.page.goto.assert_called_once()

    def test_failed_navigation_falls_back_with_unchanged_itinerary(self):
        self.page.goto.side_effect = [BrowserTimeout("timeout"), Mock(status=200)]
        self.assertEqual(fetch_booking_pages(URL), [fare_html()])
        first, second = [urlsplit(call.args[0]) for call in self.page.goto.call_args_list]
        self.assertEqual(first.path, "/travel/flights/search")
        self.assertEqual(second.path, "/travel/flights/booking")
        self.assertEqual(first.query, second.query)

    def test_callback_error_and_timeout_explain_failure_without_page_content(self):
        self.page.content.return_value = (
            '<script class="ds:1">callback({data:[13,null,[]],errorHasStatus:true})</script>'
        )
        self.buttons.inner_text.return_value = "Oops, something went wrong. private"
        ready = self.buttons.or_.return_value.or_.return_value.filter.return_value
        ready.first.wait_for.side_effect = BrowserTimeout("wait for " + URL)
        with self.assertRaises(RuntimeError) as failure:
            fetch_booking_pages(URL)
        message = str(failure.exception)
        self.assertRegex(message, "search: .*TimeoutError.*HTTP 200.*code 13.*booking: ")
        self.assertIn("fare buttons=0", message)
        self.assertNotIn("private", message)
        self.assertEqual(self.page.goto.call_count, 2)

    def test_no_browser_error_details_or_url_leak(self):
        self.page.goto.side_effect = BrowserError("net::ERR_CONNECTION_RESET at " + URL)
        with self.assertRaisesRegex(RuntimeError, "navigation failed.*ERR_CONNECTION_RESET") as err:
            fetch_booking_pages(URL)
        self.assertNotIn("private", str(err.exception))

    def test_http_error_and_empty_page_do_not_pass_as_fares(self):
        self.page.goto.side_effect = [Mock(status=503), Mock(status=200)]
        self.page.content.return_value = "<html>private</html>"
        with self.assertRaisesRegex(RuntimeError, "HTTP 503.*No readable.*missing ds:1"):
            fetch_booking_pages(URL)

    def test_session_redirect_can_settle_before_reading_fares(self):
        self.page.url = "https://www.google.com/sgsync?private"

        def redirect(matches, **_kwargs):
            self.assertFalse(matches(self.page.url))
            self.page.url = URL
            self.assertTrue(matches(self.page.url))

        self.page.wait_for_url.side_effect = redirect
        self.assertEqual(fetch_booking_pages(URL), [fare_html()])
        self.page.wait_for_url.assert_called_once()
        self.page.goto.assert_called_once()

    def test_consent_page_stops_before_click_or_retry(self):
        self.page.url = "https://consent.google.com/m"
        with self.assertRaisesRegex(RuntimeError, "consent"):
            fetch_booking_pages(URL)
        self.page.goto.assert_called_once()
        self.options.first.click.assert_not_called()


    def test_traffic_challenge_with_http_200_stops_without_retry_or_url_leak(self):
        self.page.url = "https://www.google.com/sorry/index?continue=private"
        with self.assertRaisesRegex(RuntimeError, "traffic challenge.*HTTP 200") as failure:
            fetch_booking_pages(URL)
        self.assertNotIn("private", str(failure.exception))
        self.page.goto.assert_called_once()
        self.options.first.click.assert_not_called()

    def test_requested_currency_controls_fare_readiness(self):
        url = URL.replace("USD", "CAD")
        self.page.url = url
        cad = fare_html().replace(" US dollars", "\u00a0Canadian dollars")
        self.page.content.side_effect = [fare_html(), fare_html(), cad]
        self.assertEqual(fetch_booking_pages(url), [cad])
        self.assertEqual(self.page.goto.call_count, 2)

    def test_earlier_refusal_cannot_be_hidden_by_later_successful_cards(self):
        def navigate(*_args, **_kwargs):
            for status in (429, 200):
                request = Mock(url="https://www.google.com/rpc/GetBookingResults")
                request.response.return_value.status = status
                self.page.on.call_args.args[1](request)
            return Mock(status=200)

        self.page.goto.side_effect = navigate
        self.options.count.return_value = 1
        with self.assertRaisesRegex(AccessError, "GetBookingResults HTTP 429"):
            fetch_booking_pages(URL)
        self.page.goto.assert_called_once()
        self.options.first.click.assert_not_called()

    @patch("flights_skill.session.MIN_INTERVAL", 0)
    def test_timed_out_fare_expansion_keeps_partial_cards_out_of_cache(self):
        request = SearchRequest(origin="JFK", destination="SFO", date="2027-04-19")
        token = encode_selection(request, [[{
            "origin": "JFK", "destination": "SFO", "date": "2027-04-19",
            "airline": "AA", "flight_number": "100",
        }]])
        self.options.count.return_value = 1
        self.options.first.click.side_effect = BrowserTimeout("timeout")
        session = LookupSession()
        for _ in range(2):
            data = session.run(
                "fares", {"booking_token": token}, lambda: get_booking_details(token),
            )
            self.assertTrue(data["partial"])
            self.assertIn("could not be expanded", data["notes"][0])
            self.assertTrue(data["booking_options"])
        self.assertEqual(self.page.goto.call_count, 2)
