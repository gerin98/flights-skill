"""Test date comparisons and optional automatic return matching without live requests."""

# pylint: disable=missing-function-docstring

from copy import deepcopy
import unittest
from unittest.mock import call, patch

from flights_skill import server
from flights_skill.google import AccessError, ResponseError
from flights_skill.search import search_dates, search_flights
from flights_skill.search.options import SEARCH_PROPERTIES
from flights_skill.search.selection import decode_booking_token
from flights_skill.search.trips import (
    DATES_SCHEMA, MAX_SEARCH_DAYS, TOP_N_PROPERTY, pair_round_trip, validate_top_n,
)
from flights_skill.session import LookupSession, RequestLimitError
from tests.fixtures import itinerary, leg, mock_search_pages, response
from tests.interfaces.helpers import tool_request, tool_result


def flight(amount, token, *, stage="booking"):
    return {
        "name": token,
        "price": f"${amount}" if amount is not None else None,
        "price_amount": amount,
        f"{stage}_token": token,
        f"{stage}_url": f"https://example.invalid/{token}",
    }


def search_result(*flights, **overrides):
    return {
        "search": {"return_date": "2028-03-07"},
        "flights": list(flights),
        "currency": "USD",
        "notes": ["Initial search"],
        "search_url": "https://example.invalid/search",
        **overrides,
    }


@patch("flights_skill.search.trips.search_flights")
class DateSearchTests(unittest.TestCase):
    """Rank only usable fares, preserving coverage and continuation details."""

    def test_inclusive_dates_across_leap_day_with_fixed_nights(self, search):
        search.side_effect = [
            search_result(flight(amount, str(day), stage="return_search"))
            for day, amount in enumerate([1100, 390, 390])
        ]
        with patch("flights_skill.search.trips.search_return_flights") as returns:
            result = search_dates(
                "jfk", "cdg", "2028-02-28", "2028-03-01", trip_duration=2, adults=2,
            )
        returns.assert_not_called()
        self.assertEqual(search.call_args_list, [
            call("JFK", "CDG", "2028-02-28", return_date="2028-03-01", adults=2),
            call("JFK", "CDG", "2028-02-29", return_date="2028-03-02", adults=2),
            call("JFK", "CDG", "2028-03-01", return_date="2028-03-03", adults=2),
        ])
        self.assertEqual([d["date"] for d in result["dates"]],
                         ["2028-02-29", "2028-03-01", "2028-02-28"])
        best = result["dates"][0]
        self.assertEqual(best["return_date"], "2028-03-02")
        self.assertEqual(best["return_search_token"], "1")
        self.assertEqual(best["return_search_url"], "https://example.invalid/1")
        self.assertNotIn("booking_token", best)
        self.assertEqual(result["price_scope"], "round-trip_all_passengers")
        self.assertEqual(result["search"]["trip_duration"], 2)
        self.assertNotIn("return_date", result["search"])
        self.assertFalse(result["partial"])

    def test_one_way_requires_both_price_and_booking_details(self, search):
        search.return_value = search_result(
            flight(1250, "first"), flight(None, "no-price"), flight(True, "boolean"),
            flight(-5, "negative"), flight(99, "missing") | {"booking_url": None},
            flight(12, ""), flight(990, "best"),
        )
        result = search_dates("JFK", "SFO", "2028-01-01", "2028-01-01")
        search.assert_called_once_with("JFK", "SFO", "2028-01-01", return_date=None)
        self.assertEqual(result["price_scope"], "one-way_all_passengers")
        self.assertIsNone(result["dates"][0]["return_date"])
        self.assertEqual(result["dates"][0]["booking_token"], "best")
        self.assertEqual(result["dates"][0]["price_amount"], 990)

    def test_reports_empty_partial_failed_and_unselectable_dates(self, search):
        search.side_effect = [
            search_result(), ResponseError("missing flight data"),
            search_result(flight(None, "no-price")),
            search_result(flight(180, "limited"), partial=True),
        ]
        result = search_dates("NYC", "SFO", "2028-01-01", "2028-01-04")
        self.assertTrue(result["partial"])
        self.assertEqual(result["empty_dates"], ["2028-01-01"])
        self.assertEqual(result["failed_dates"], [
            {"date": "2028-01-02", "return_date": None, "error": "missing flight data"},
        ])
        self.assertEqual(result["unavailable_dates"], ["2028-01-03"])
        self.assertEqual(result["partial_dates"], ["2028-01-04"])
        self.assertEqual([d["date"] for d in result["dates"]], ["2028-01-04"])

    def test_uses_requested_currency_and_filters_without_mixing_prices(self, search):
        options = {"currency": "CAD", "max_stops": 0, "airlines": ["AA"], "sort_by": "arrival"}
        cad = flight(230, "canada") | {"price": "CAD 230"}
        search.side_effect = [
            search_result(flight(115, "wrong-currency")),
            search_result(cad, currency="CAD"),
            search_result(partial=True, currency="CAD"),
        ]
        data = search_dates("nyc", "yyz", "2028-01-01", "2028-01-03", **options)
        self.assertEqual(data["currency"], "CAD")
        self.assertEqual(data["search"]["airlines"], ["AA"])
        self.assertEqual(data["dates"][0]["price"], "CAD 230")
        self.assertEqual(data["failed_dates"][0]["date"], "2028-01-01")
        self.assertEqual(data["partial_dates"], ["2028-01-03"])
        self.assertEqual(data["empty_dates"], [])
        for item in search.call_args_list:
            self.assertEqual(item.kwargs, {**options, "return_date": None})

    def test_entirely_empty_dates_are_valid(self, search):
        search.return_value = search_result()
        result = search_dates("JFK", "SFO", "2028-01-01", f"2028-01-{MAX_SEARCH_DAYS:02d}")
        self.assertEqual(result["dates"], [])
        self.assertEqual(len(result["empty_dates"]), MAX_SEARCH_DAYS)
        self.assertFalse(result["partial"])

    def test_complete_failure_and_access_block_do_not_masquerade_as_empty(self, search):
        search.side_effect = ResponseError("server error")
        with self.assertRaisesRegex(ResponseError, "All departure dates failed.*server error"):
            search_dates("JFK", "SFO", "2028-01-01", "2028-01-03")
        search.reset_mock()
        search.side_effect = [search_result(), AccessError("HTTP 429")]
        with self.assertRaisesRegex(AccessError, "429"):
            search_dates("JFK", "SFO", "2028-01-01", "2028-01-03")
        self.assertEqual(search.call_count, 2)

    def test_invalid_input_fails_before_fetching(self, search):
        for start, end in [
            ("2028-01-02", "2028-01-01"), ("2028-01-01", f"2028-01-{MAX_SEARCH_DAYS+1:02d}"),
            ("2028-01-01", "2028-02-31"), ("20280101", "2028-01-02"),
        ]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                search_dates("JFK", "SFO", start, end)
        for duration in (False, 0, -1, 1.5, "2", 10**20):
            with self.subTest(duration=duration), self.assertRaises(ValueError):
                search_dates("JFK", "SFO", "2028-01-01", "2028-01-02", trip_duration=duration)
        for options in ({"date": "x"}, {"top_n": 2}, {"return_date": "x"}, {"adults": 0}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                search_dates("JFK", "SFO", "2028-01-01", "2028-01-02", **options)
        search.assert_not_called()


@patch("flights_skill.search.trips.search_return_flights")
class ReturnPairTests(unittest.TestCase):
    """Take complete fares from the matching return options, once per distinct outbound."""

    def setUp(self):
        self.result = search_result(
            flight(1800, "expensive", stage="return_search"),
            flight(500, "first", stage="return_search"),
            flight(450, "first", stage="return_search"),
            flight(510, "second", stage="return_search"),
            flight(None, "no-price", stage="return_search"),
            flight(5, "", stage="return_search"),
        )

    def test_ranks_distinct_bookable_pairs_and_limits_final_list(self, returns):
        original = deepcopy(self.result)
        returns.side_effect = [
            search_result(
                flight(1000, "A"), flight(790, "A"), flight(40, "X") | {"booking_url": None},
                selected_outbound={"name": "first"},
            ),
            search_result(
                flight(900, "B"), flight(640, "C"), flight(None, "unpriced"),
                selected_outbound={"name": "second"},
            ),
        ]
        data = pair_round_trip(self.result, 2, limit=2)
        self.assertEqual(returns.call_args_list, [call("first"), call("second")])
        self.assertEqual(data["flights"], original["flights"])
        self.assertEqual(self.result, original)
        self.assertEqual([p["price_amount"] for p in data["pairs"]], [640, 790])
        best = data["pairs"][0]
        self.assertEqual(best["price"], "$640")
        self.assertEqual(best["outbound"], {"name": "second"})
        self.assertEqual(best["inbound"], {"name": "C"})
        self.assertEqual(best["booking_token"], "C")
        self.assertEqual(best["booking_url"], "https://example.invalid/C")
        self.assertFalse(data["partial"])

    def test_partial_return_failures_keep_successful_pairs(self, returns):
        returns.side_effect = [
            ResponseError("no data"),
            search_result(flight(670, "C"), selected_outbound={"name": "second"}),
        ]
        data = pair_round_trip(self.result, 2)
        self.assertTrue(data["partial"])
        self.assertEqual(data["pairing"]["failed_outbounds"][0]["error"], "no data")
        self.assertEqual(data["pairs"][0]["price_amount"], 670)

    def test_request_limit_stops_expansion_and_keeps_pairs_already_found(self, returns):
        returns.side_effect = [
            search_result(flight(670, "C"), selected_outbound={"name": "first"}),
            RequestLimitError("Request limit reached"),
        ]
        data = pair_round_trip(self.result, 3)
        self.assertEqual(returns.call_count, 2)
        self.assertTrue(data["partial"])
        self.assertEqual(data["pairing"]["outbounds_checked"], 2)
        self.assertEqual(data["pairs"][0]["price_amount"], 670)

    def test_all_failed_or_other_currency_preserves_original_outbounds(self, returns):
        returns.side_effect = [ResponseError("failure"), search_result(currency="CAD")]
        data = pair_round_trip(self.result, 2)
        self.assertTrue(data["partial"])
        self.assertEqual(data["flights"], self.result["flights"])
        self.assertEqual(data["pairs"], [])
        self.assertEqual(len(data["pairing"]["failed_outbounds"]), 2)

    def test_empty_results_and_unselectable_outbounds(self, returns):
        data = pair_round_trip(search_result(flight(200, "one-way")), 2)
        returns.assert_not_called()
        self.assertEqual(data["pairs"], [])
        returns.return_value = search_result()
        data = pair_round_trip(self.result, 10)
        self.assertEqual(returns.call_count, 3)
        self.assertFalse(data["partial"])
        self.assertEqual(data["pairs"], [])

    def test_access_block_stops_return_expansion(self, returns):
        returns.side_effect = AccessError("consent")
        with self.assertRaisesRegex(AccessError, "consent"):
            pair_round_trip(self.result, 3)
        returns.assert_called_once_with("first")

    def test_validation_and_schemas(self, returns):
        self.assertEqual(TOP_N_PROPERTY["maximum"], 10)
        for value in [False, 0, -1, 11, "1", 1.5, None]:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "top_n"):
                validate_top_n(value, "2028-01-01")
        with self.assertRaisesRegex(ValueError, "return_date"):
            validate_top_n(1, None)
        self.assertEqual(
            set(DATES_SCHEMA["properties"]),
            (set(SEARCH_PROPERTIES) - {"date", "return_date", "top_n"})
            | {"start_date", "end_date", "trip_duration"},
        )
        returns.assert_not_called()


@mock_search_pages
class TripIntegrationTests(unittest.TestCase):
    """Drive real parsing, filtering and selection tokens with synthetic Google pages."""

    def test_budget_does_not_cache_unknown_prices_as_an_empty_date(self, fetch):
        fetch.side_effect = [
            response(best=[itinerary(price=501), itinerary(price=None)]),
            response(best=[itinerary(price=500)]),
        ]
        session = LookupSession()
        request = tool_request("search_dates", origin="JFK", destination="SFO", max_price=500,
                               start_date="2026-12-01", end_date="2026-12-01")
        unknown = tool_result(server.handle_request(request, session))
        self.assertTrue(unknown["partial"])
        self.assertEqual(unknown["unavailable_dates"], ["2026-12-01"])
        self.assertEqual(unknown["empty_dates"], [])
        recovered = tool_result(server.handle_request(request, session))
        self.assertFalse(recovered["partial"])
        self.assertEqual(recovered["dates"][0]["price_amount"], 500)
        cached = tool_result(server.handle_request(request, session))
        self.assertIn("cache_age_seconds", cached)
        self.assertEqual(fetch.call_count, 2)

    def test_pairing_rechecks_minimum_connection_when_total_duration_is_unchanged(self, fetch):
        # The first segment arrives one minute later on confirmation. Flight IDs and
        # total elapsed time are unchanged, but the connection shrinks from 60 to 59.
        def outbound(delay):
            segments = [
                leg(destination="ORD", departure_time=[8], arrival_date=[2026, 12, 1],
                    arrival_time=[9, 30 + delay], duration=150 + delay),
                leg(origin="ORD", departure_time=[10, 30], arrival_date=[2026, 12, 1],
                    arrival_time=[13, 10], duration=280),
            ]
            return itinerary(segments, duration=490)

        returning = leg(origin="SFO", destination="JFK", departure_date=[2026, 12, 10],
                        arrival_date=[2026, 12, 11])
        for delay in (0, 1):
            with self.subTest(delay=delay):
                fetch.side_effect = [
                    response(best=[outbound(0)]),
                    response(selected=outbound(delay)[0], best=[itinerary([returning])]),
                ]
                result = search_flights("JFK", "SFO", "2026-12-01", return_date="2026-12-10",
                                        min_layover_minutes=60, top_n=1)
                self.assertEqual(result["pairing"]["outbounds_checked"], 1)
                if delay:
                    self.assertTrue(result["partial"])
                    self.assertEqual(len(result["pairing"]["failed_outbounds"]), 1)
                    self.assertEqual(result["pairs"], [])
                else:
                    self.assertFalse(result["partial"])
                    self.assertEqual(len(result["pairs"]), 1)

    def test_budget_distinguishes_unpriced_dates_from_no_matches(self, fetch):
        next_day = [2026, 12, 2]
        fetch.side_effect = [
            response(best=[itinerary(price=None)]),
            response(best=[
                itinerary([leg(departure_date=next_day)], price=501),
                itinerary([leg(departure_date=next_day, departure_time=[13])], price=None),
            ]),
        ]
        result = search_dates("JFK", "SFO", "2026-12-01", "2026-12-02",
                              max_price=500, departure_window="20-22")
        self.assertTrue(result["partial"])
        self.assertEqual(result["dates"], [])
        self.assertEqual(result["unavailable_dates"], ["2026-12-01"])
        self.assertEqual(result["empty_dates"], ["2026-12-02"])

    def test_budget_keeps_matching_prices_and_flags_unknown_fares(self, fetch):
        fetch.return_value = response(best=[itinerary(price=None), itinerary(price=500)])
        result = search_flights("JFK", "SFO", "2026-12-01", max_price=500)
        self.assertTrue(result["partial"])
        self.assertEqual([flight["price_amount"] for flight in result["flights"]], [500])

    def test_unpriced_return_propagates_incomplete_coverage_to_pairs(self, fetch):
        outbound = itinerary(price=300)
        returning = leg(origin="SFO", destination="JFK", departure_date=[2026, 12, 2])
        fetch.side_effect = [
            response(best=[outbound]),
            response(selected=outbound[0], best=[
                itinerary([returning], price=400), itinerary([returning], price=None),
            ]),
        ]
        data = search_flights("JFK", "SFO", "2026-12-01", return_date="2026-12-02",
                              max_price=400, top_n=1)
        self.assertTrue(data["partial"])
        self.assertEqual(data["pairing"]["failed_outbounds"], [])
        self.assertEqual([pair["price_amount"] for pair in data["pairs"]], [400])

    def test_missing_identifiers_cannot_produce_complete_empty_pairs(self, fetch):
        outbound = itinerary(price=300)
        missing_outbound = leg()
        missing_outbound[22] = None
        missing_return = leg(origin="SFO", destination="JFK", departure_date=[2026, 12, 2])
        missing_return[22] = None
        fetch.side_effect = [
            response(best=[itinerary([missing_outbound])]),
            response(best=[outbound]),
            response(selected=outbound[0], best=[itinerary([missing_return], price=320)]),
        ]
        for checked in (0, 1):
            with self.subTest(checked=checked):
                data = search_flights("JFK", "SFO", "2026-12-01", return_date="2026-12-02",
                                      top_n=1)
                self.assertTrue(data["partial"])
                self.assertEqual(data["pairs"], [])
                self.assertEqual(data["pairing"]["outbounds_checked"], checked)

    def test_top_n_finds_the_cheapest_outbound_before_limiting_results(self, fetch):
        cheap_leg = leg()
        cheap_leg[22] = ["AA", "245", None, "American"]
        outbound = itinerary(price=540, segments=[cheap_leg])
        returning = leg(
            origin="SFO", destination="JFK", departure_date=[2026, 12, 10],
            arrival_date=[2026, 12, 11],
        )
        fetch.side_effect = [
            response(best=[itinerary(price=700)], remaining=[outbound]),
            response(best=[itinerary(price=630, segments=[returning])], selected=outbound[0]),
        ]
        result = search_flights(
            "JFK", "SFO", "2026-12-01", return_date="2026-12-10",
            top_n=1, currency="CAD", adults=2, limit=1,
        )
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual([f["price_amount"] for f in result["flights"]], [700])
        pair, = result["pairs"]
        self.assertEqual(pair["price"], "CAD 630")
        self.assertEqual(pair["price_amount"], 630)
        self.assertNotIn("price", pair["inbound"])
        self.assertEqual(pair["outbound"]["segments"][0]["flight_number"], "245")
        request, selected = decode_booking_token(pair["booking_token"])
        self.assertEqual((request.currency, request.adults), ("CAD", 2))
        self.assertEqual([s[0]["flight_number"] for s in selected], ["245", "100"])
        self.assertIn("curr=CAD", pair["booking_url"])
        self.assertNotIn("outbound flight options only", " ".join(result["notes"]))

    def test_dates_keep_filtered_one_way_selection_in_requested_currency(self, fetch):
        other = leg()
        other[22] = ["B6", "123", None, "JetBlue"]
        fetch.return_value = response(
            best=[itinerary(segments=[other], price=199), itinerary(price=1335)],
            remaining=[itinerary(price=1210)],
        )
        result = search_dates(
            "jfk", "sfo", "2026-12-01", "2026-12-01", currency="eur", airlines=["aa"],
        )
        self.assertEqual(fetch.call_args.args[0].params()["curr"], "EUR")
        best, = result["dates"]
        self.assertEqual((best["currency"], best["price"]), ("EUR", "EUR 1,210"))
        self.assertIn("curr=EUR", best["booking_url"])
        request, selected = decode_booking_token(best["booking_token"])
        self.assertEqual(request.airlines, ["AA"])
        self.assertEqual(selected[0][0]["airline"], "AA")

    def test_invalid_expansion_is_rejected_before_search(self, fetch):
        for options in ({"top_n": 1}, {"top_n": 11, "return_date": "2026-12-10"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                search_flights("JFK", "SFO", "2026-12-01", **options)
        fetch.assert_not_called()

    def test_invalid_second_day_keeps_usable_first_day(self, fetch):
        for bad_flight in (
            itinerary(duration=-1), itinerary([leg(departure_time=[25])]),
            itinerary([leg(origin=None)]), itinerary([leg(destination=["SFO"])]),
        ):
            with self.subTest(flight=bad_flight):
                fetch.side_effect = [response(best=[itinerary()]), response(best=[bad_flight])]
                result = search_dates("JFK", "SFO", "2026-12-01", "2026-12-02")
                self.assertTrue(result["partial"])
                self.assertEqual([d["date"] for d in result["dates"]], ["2026-12-01"])
                self.assertEqual(result["failed_dates"][0]["date"], "2026-12-02")

    def test_date_window_requires_duration_before_fetch(self, fetch):
        with self.assertRaisesRegex(ValueError, "trip_duration"):
            search_dates("JFK", "SFO", "2026-12-01", "2026-12-02",
                         return_departure_window="09-12")
        fetch.assert_not_called()
