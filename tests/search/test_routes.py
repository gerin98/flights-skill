"""Exercise route results and Google response failures with synthetic data."""

# pylint: disable=missing-function-docstring

import unittest
from unittest.mock import Mock, patch

import primp

from flights_skill.search import search_flights
from tests.fixtures import itinerary, leg, mock_search_pages, response


class FlightSearchTests(unittest.TestCase):
    """Check query parameters, routing, and itinerary parsing."""

    @mock_search_pages
    def test_traffic_challenge_in_http_200_html_stops_metro_fallback(self, fetch):
        fetch.return_value = "<html>Our systems have detected unusual traffic.</html>"
        with self.assertRaisesRegex(RuntimeError, "unusual traffic"):
            search_flights("NYC", "PAR", "2027-04-19")
        fetch.assert_called_once()

    @mock_search_pages
    def test_usd_query_and_overnight_flight(self, fetch):
        fetch.return_value = response(best=[itinerary()])
        result = search_flights("JFK", "SFO", "2026-12-01")
        query = fetch.call_args.args[0]
        self.assertEqual(query.params()["curr"], "USD")
        self.assertEqual(query.params()["hl"], "en")
        self.assertEqual(query.params()["tfu"], "EgQIABABIgA")
        self.assertEqual(query.get_trip_type(), "one-way")
        self.assertEqual(query.get_seat_type(), "economy")
        self.assertEqual(len(query.passengers), 1)
        self.assertEqual(query.flight_data[0].from_airport.airport, "JFK")
        self.assertEqual(query.flight_data[0].to_airport.airport, "SFO")
        self.assertEqual(query.flight_data[0].date, "2026-12-01")
        self.assertEqual(result["currency"], "USD")
        self.assertEqual(result["search"]["trip_type"], "one-way")
        self.assertEqual(result["search"]["adults"], 1)
        self.assertEqual(result["search"]["cabin"], "economy")
        self.assertEqual(result["result_scope"], "one_way_itineraries")
        self.assertEqual(result["price_scope"], "one-way_all_passengers")
        flight = result["flights"][0]
        self.assertEqual(flight["name"], "American")
        self.assertEqual(flight["price"], "$364")
        self.assertEqual(flight["duration"], "6 hr 47 min")
        self.assertEqual(flight["duration_minutes"], 407)
        self.assertEqual(flight["departure"], "2026-12-01T21:00")
        self.assertEqual(flight["arrival"], "2026-12-02T00:47")
        self.assertEqual(flight["stops"], 0)
        self.assertEqual(flight["segments"][0]["duration_minutes"], 407)

    @mock_search_pages
    def test_total_includes_overnight_layover_and_time_zone_difference(self, fetch):
        fetch.return_value = response(remaining=[itinerary(duration=1165, price=314, segments=[
            leg(destination="PDX", departure_time=[16, 35], arrival_date=[2026, 12, 1],
                arrival_time=[20, 8], duration=393),
            leg(origin="PDX", departure_date=[2026, 12, 2], departure_time=[7],
                arrival_time=[9], duration=120),
        ])])
        flight = search_flights("JFK", "SFO", "2026-12-01")["flights"][0]
        self.assertEqual(flight["stops"], 1)
        self.assertEqual(flight["duration"], "19 hr 25 min")
        self.assertEqual(flight["duration_minutes"], 1165)
        self.assertEqual(flight["arrival"], "2026-12-02T09:00")
        self.assertEqual([s["duration_minutes"] for s in flight["segments"]], [393, 120])
        self.assertEqual(flight["segments"][1]["origin"], "PDX")

    @mock_search_pages
    def test_best_and_remaining_groups_keep_matching_durations_and_missing_fares(self, fetch):
        fetch.return_value = response(
            best=[itinerary(price=364, duration=407)],
            remaining=[itinerary(price=379, duration=415), itinerary(price=None, duration=420)],
        )
        flights = search_flights("JFK", "SFO", "2026-12-01")["flights"]
        self.assertEqual([f["price"] for f in flights], ["$364", "$379", None])
        self.assertEqual([f["duration_minutes"] for f in flights], [407, 415, 420])

    @mock_search_pages
    def test_empty_results_without_airline_metadata(self, fetch):
        fetch.return_value = response(best=[], remaining=[]).replace(
            '[[], [["AA", "American"]]]', '[[]]',
        )
        result = search_flights("JFK", "SFO", "2026-12-01")
        self.assertEqual(result["flights"], [])
        self.assertEqual(result["currency"], "USD")
        self.assertIsNone(result["current_price"])

    @mock_search_pages
    def test_price_assessment_from_same_page(self, fetch):
        for markup, expected in (
            ('<span class="gOatQ">low</span>', "low"),
            ('<span class="gOatQ"> Typical </span>', "typical"),
            ('<span class="gOatQ">high</span>', "high"),
            ('', None),
            ('<span class="gOatQ"></span>', None),
            ('<span class="gOatQ">unknown</span>', None),
            ('<span class="changed">typical</span>', None),
        ):
            with self.subTest(markup=markup):
                fetch.reset_mock()
                fetch.return_value = response(best=[itinerary()]) + markup
                result = search_flights("JFK", "SFO", "2026-12-01")
                self.assertEqual(result["current_price"], expected)
                self.assertEqual(len(result["flights"]), 1)
                fetch.assert_called_once()

    @mock_search_pages
    def test_invalid_total_is_not_replaced_with_flying_time(self, fetch):
        for duration in (None, -1, 100, "407", True):
            with self.subTest(duration=duration):
                fetch.return_value = response(best=[itinerary(duration=duration)])
                with self.assertRaisesRegex(ValueError, "invalid total duration"):
                    search_flights("JFK", "SFO", "2026-12-01")

    @mock_search_pages
    def test_unexpected_page_has_a_clear_error(self, fetch):
        fetch.return_value = "<html>No flight data</html>"
        with self.assertRaisesRegex(ValueError, "contains no flight data"):
            search_flights("JFK", "SFO", "2026-12-01")

    @mock_search_pages
    def test_google_error_callback_has_a_clear_error(self, fetch):
        fetch.return_value = (
            '<script class="ds:1">AF_initDataCallback({data:[13,null,[]],'
            'errorHasStatus: true,});</script>'
        )
        with self.assertRaisesRegex(ValueError, "Google Flights returned an error"):
            search_flights("JFK", "SFO", "2026-12-01")

    @patch("flights_skill.search.transport.primp.Client")
    def test_session_page_and_connection_reset_recover_with_fresh_client(self, client):
        get = client.return_value.get
        get.side_effect = [
            Mock(url="https://www.google.com/sgsync?private", status_code=200),
            primp.DecodeError("connection reset"),
            Mock(url="https://www.google.com/travel/flights", status_code=200,
                 text=response(best=[itinerary()])),
        ]
        result = search_flights("JFK", "SFO", "2026-12-01", checked_bags=1)
        self.assertEqual(result["flights"][0]["price"], "$364")
        self.assertEqual(client.call_count, 2)
        params = [call.kwargs["params"] for call in get.call_args_list]
        self.assertEqual(len({p["tfs"] for p in params}), 1)
        self.assertEqual([p.get("tfu") for p in params], ["EgQIABABIgA", "CgIIAA", None])

    @mock_search_pages
    def test_missing_groups_and_malformed_json_retry_but_empty_results_stop(self, fetch):
        fetch.side_effect = [
            response(), '<script class="ds:1">callback({data: [</script>',
            response(best=[], remaining=[]),
        ]
        self.assertEqual(search_flights("JFK", "SFO", "2026-12-01")["flights"], [])
        self.assertEqual(fetch.call_count, 3)

    @patch("flights_skill.search.transport.primp.Client")
    def test_access_denial_does_not_trigger_metro_fan_out(self, client):
        get = client.return_value.get
        get.return_value = Mock(url="https://www.google.com/sorry/index?secret", status_code=429)
        with self.assertRaisesRegex(RuntimeError, "HTTP 429"):
            search_flights("NYC", "PAR", "2026-12-01")
        get.assert_called_once()

    @mock_search_pages
    def test_all_attempts_report_distinct_safe_failure_reasons(self, fetch):
        fetch.side_effect = [
            '<script class="ds:1">callback({data: [13,null,[]],errorHasStatus:true})</script>',
            "<html>private</html>", primp.TimeoutError("private"),
        ]
        with self.assertRaises(ValueError) as failure:
            search_flights("JFK", "SFO", "2026-12-01")
        message = str(failure.exception)
        self.assertRegex(message, "3 attempts.*code 13.*missing ds:1.*TimeoutError")
        self.assertNotIn("private", message)

    @mock_search_pages
    def test_metro_search_falls_back_to_airport_pairs(self, fetch):
        def route_response(query, _client):
            origin = query.flight_data[0].from_airport.airport
            if origin == "JFK":
                return response(best=[itinerary()])
            return '<html>No flight data</html>'

        fetch.side_effect = route_response
        result = search_flights("NYC", "SFO", "2026-12-01")
        self.assertEqual(result["search"]["origin"], "NYC")
        self.assertEqual(result["flights"][0]["segments"][0]["origin"], "JFK")
        self.assertIn("booking_token", result["flights"][0])
        self.assertIsNone(result["current_price"])
        self.assertIn("Google did not return flight data for every airport pair.", result["notes"])
