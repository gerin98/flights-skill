"""Ensure continuation tokens preserve the trip and return fares match the outbound."""

# pylint: disable=missing-function-docstring

from base64 import urlsafe_b64encode
from dataclasses import replace
import json
import unittest

from flights_skill import server
from flights_skill.google import ResponseError
from flights_skill.search import search_flights, search_return_flights
from flights_skill.search.options import SearchRequest
from flights_skill.search.selection import (
    decode_selection, encode_selection, raw_selection, selected_query,
)
from tests.fixtures import itinerary, leg, mock_search_pages, response
from tests.interfaces.helpers import run_tool


class FlightSelectionTests(unittest.TestCase):
    """Exercise search-to-return continuation with real upstream parsing."""

    def setUp(self):
        self.request = SearchRequest(
            origin="JFK", destination="SFO", date="2026-12-01", return_date="2026-12-10",
            adults=2, cabin="business", checked_bags=1,
        )
        self.outbound = itinerary()[0]
        self.selected = raw_selection(self.outbound)
        self.token = encode_selection(self.request, [self.selected])
        self.return_flight = itinerary(price=831, duration=400, segments=[leg(
            origin="SFO", destination="JFK", departure_date=[2026, 12, 10],
            arrival_date=[2026, 12, 10], duration=400,
        )])

    def test_token_preserves_options_and_encodes_selected_segment(self):
        request, selections = decode_selection(self.token)
        self.assertEqual(request, self.request)
        self.assertEqual(selections, [self.selected])
        query = selected_query(request, selections)
        expected_segment = (
            b'\x0a\x03JFK\x12\x0a2026-12-01\x1a\x03SFO\x2a\x02AA\x32\x03100'
        )
        encoded_field = b'\x22' + bytes([len(expected_segment)]) + expected_segment
        self.assertIn(encoded_field, query.flight_data[0].SerializeToString())
        self.assertNotIn(encoded_field, query.flight_data[1].SerializeToString())
        self.assertEqual(query.passengers, [1, 1])
        self.assertEqual(query.get_seat_type(), "business")
        self.assertEqual(query.pb().baggage.checked_bags, 1)

    @mock_search_pages
    def test_matching_return_has_combined_fare_and_complete_booking_link(self, fetch):
        fetch.return_value = response(best=[self.return_flight], selected=self.outbound)
        reply = server.handle_request({
            "jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": "search_return_flights", "arguments": {"selection_token": self.token},
            },
        })
        result = json.loads(reply["result"]["content"][0]["text"])
        self.assertEqual(result["result_scope"], "return_options")
        self.assertEqual(result["price_scope"], "round-trip_all_passengers")
        self.assertEqual(result["selected_outbound"]["segments"][0]["origin"], "JFK")
        self.assertNotIn("price", result["selected_outbound"])
        returning = result["flights"][0]
        self.assertEqual(returning["price"], "$831")
        self.assertEqual(returning["segments"][0]["origin"], "SFO")
        self.assertEqual(returning["duration_minutes"], 400)
        request, selected = decode_selection(returning["booking_token"])
        self.assertEqual(len(selected), 2)
        self.assertEqual(selected[0], self.selected)
        self.assertEqual(selected[1], raw_selection(self.return_flight[0]))
        self.assertEqual(returning["booking_url"], selected_query(request, selected).url())

    @mock_search_pages
    def test_unconfirmed_outbound_is_rejected(self, fetch):
        wrong = itinerary(segments=[leg(destination="LAX")])[0]
        for selected in (None, wrong):
            with self.subTest(selected=selected):
                fetch.return_value = response(best=[self.return_flight], selected=selected)
                with self.assertRaisesRegex(ValueError, "did not confirm"):
                    search_return_flights(self.token)

    @mock_search_pages
    def test_recheck_outbound_schedule_but_apply_budget_to_combined_fare(self, fetch):
        request = replace(self.request, departure_window="20-22", max_duration_minutes=407,
                          max_price=831)
        token = encode_selection(request, [self.selected])
        fetch.return_value = response(best=[self.return_flight], selected=self.outbound)
        valid, = search_return_flights(token)["flights"]
        self.assertEqual(valid["price_amount"], 831)

        for field, changed in (
            ("departure", itinerary([leg(departure_time=[13])])),
            ("duration", itinerary([leg(duration=408)], duration=408)),
        ):
            with self.subTest(field=field):
                fetch.return_value = response(best=[self.return_flight], selected=changed[0])
                with self.assertRaises(ResponseError):
                    search_return_flights(token)

    @mock_search_pages
    def test_incomplete_return_response_retries_with_same_selection(self, fetch):
        fetch.side_effect = [
            response(best=[self.return_flight]),
            response(best=[self.return_flight], selected=self.outbound),
        ]
        result = search_return_flights(self.token)
        self.assertIn("booking_token", result["flights"][0])
        first, second = [call.args[0] for call in fetch.call_args_list]
        self.assertEqual(first.to_bytes(), second.to_bytes())

    @mock_search_pages
    def test_return_retry_keeps_valid_options_when_a_nearby_airport_is_suggested(self, fetch):
        nearby = itinerary(segments=[leg(
            origin="SFO", destination="LGA", departure_date=[2026, 12, 10],
        )])
        fetch.side_effect = [
            '<script class="ds:1">AF_initDataCallback({data:[13,null,[]],'
            'errorHasStatus: true,});</script>',
            response(best=[nearby, self.return_flight], selected=self.outbound),
        ]

        returns = search_return_flights(self.token)["flights"]
        first_query, retry_query = [call.args[0] for call in fetch.call_args_list]
        self.assertEqual(first_query.to_bytes(), retry_query.to_bytes())
        self.assertNotEqual(first_query.params()["tfu"], retry_query.params()["tfu"])
        self.assertEqual([item["price"] for item in returns], ["$831"])
        self.assertIn("booking_token", returns[0])

    @mock_search_pages
    def test_wrong_airports_and_dates_cannot_fill_the_mcp_display_limit(self, fetch):
        fetch.return_value = response(best=[
            itinerary([leg(origin="LGA")], price=100),
            *(itinerary([leg(destination="OAK")], price=110 + i) for i in range(8)),
            itinerary([leg(departure_date=[2026, 12, 2])], price=120),
        ], remaining=[itinerary(price=230)])
        result = run_tool("search_flights", origin="JFK", destination="SFO",
                          date="2026-12-01", sort_by="price")
        self.assertFalse(result["partial"])
        best, = result["flights"]
        self.assertEqual(best["price_amount"], 230)
        self.assertIn("booking_url", best)

    @mock_search_pages
    def test_metro_return_checks_local_date_and_origin_before_ranking(self, fetch):
        def inbound(origin, day, price):
            segment = leg(origin=origin, destination="EWR", departure_date=[2026, 12, day],
                          arrival_date=[2026, 12, day + 1])
            return itinerary([segment], price=price)

        outbound = itinerary([leg(destination="CDG")], price=300)
        fetch.side_effect = [
            response(best=[outbound]),
            response(selected=outbound[0], best=[
                inbound("LHR", 10, 250), inbound("ORY", 9, 260), inbound("ORY", 10, 300),
            ]),
        ]
        search = search_flights("NYC", "PAR", "2026-12-01", return_date="2026-12-10",
                                sort_by="price", max_price=300)
        result = search_return_flights(search["flights"][0]["return_search_token"], limit=1)
        self.assertFalse(result["partial"])
        valid, = result["flights"]
        self.assertEqual(valid["price_amount"], 300)
        _, (_, returning) = decode_selection(valid["booking_token"])
        self.assertEqual(returning[0]["origin"], "ORY")
        self.assertEqual(returning[0]["destination"], "EWR")
        self.assertEqual(returning[0]["date"], "2026-12-10")

    @mock_search_pages
    def test_metro_members_match_even_without_selectable_identifiers(self, fetch):
        missing_id = leg(origin="EWR", destination="ORY")
        missing_id[22] = None
        fetch.return_value = response(best=[
            itinerary([missing_id]), itinerary([leg(destination="CDG")]),
            itinerary([leg(origin="BOS", destination="CDG")]),
        ])
        result = search_flights("NYC", "PAR", "2026-12-01")
        flights = result["flights"]
        self.assertEqual([item["segments"][0]["origin"] for item in flights], ["EWR", "JFK"])
        self.assertTrue(flights[0]["selection_unavailable"])
        self.assertIn("booking_token", flights[1])

    @mock_search_pages
    def test_outbound_and_one_way_results_have_correct_continuations(self, fetch):
        fetch.return_value = response(best=[itinerary()])
        round_trip = search_flights("JFK", "SFO", "2026-12-01", return_date="2026-12-10")
        self.assertIn("return_search_token", round_trip["flights"][0])
        one_way = search_flights("JFK", "SFO", "2026-12-01")
        self.assertIn("booking_token", one_way["flights"][0])
        self.assertIn("booking_url", one_way["flights"][0])

    @mock_search_pages
    def test_invalid_or_wrong_stage_tokens_do_not_fetch(self, fetch):
        one_way = SearchRequest(origin="JFK", destination="SFO", date="2026-12-01")
        for token in ("bad", "x" * 24001, encode_selection(one_way, [self.selected])):
            with self.subTest(token=token[:20]), self.assertRaises(ValueError):
                search_return_flights(token)
        fetch.assert_not_called()

    def test_untrusted_token_cannot_supply_urls_or_unrelated_flights(self):
        bad = {"version": 1, "search": self.request.metadata(), "selections": [self.selected]}
        bad["search"].pop("trip_type")
        for version in (True, 1.0):
            with self.subTest(version=version), self.assertRaises(ValueError):
                legacy = bad | {"version": version}
                decode_selection(urlsafe_b64encode(json.dumps(legacy).encode()).decode())
        bad["url"] = "http://localhost/private"
        with self.assertRaises(ValueError):
            decode_selection(urlsafe_b64encode(json.dumps(bad).encode()).decode())
        for change in ({"origin": "LAX"}, {"date": "2026-12-02"}, {"airline": "https://x"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                encode_selection(self.request, [[self.selected[0] | change]])

    def test_local_connection_date_may_step_back_one_day_across_the_date_line(self):
        request = SearchRequest(origin="AKL", destination="LAX", date="2027-04-19")
        journey = [
            {"origin": "AKL", "destination": "HNL", "date": "2027-04-19",
             "airline": "NZ", "flight_number": "10"},
            {"origin": "HNL", "destination": "LAX", "date": "2027-04-18",
             "airline": "UA", "flight_number": "101"},
        ]
        self.assertEqual(decode_selection(encode_selection(request, [journey]))[1], [journey])
        journey[1]["date"] = "2027-04-17"
        with self.assertRaises(ValueError):
            encode_selection(request, [journey])

    def test_connection_preserves_next_day_segment_identity(self):
        outbound = itinerary(duration=1000, segments=[
            leg(destination="LAX"),
            leg(origin="LAX", departure_date=[2026, 12, 2]),
        ])[0]
        selection = raw_selection(outbound)
        token = encode_selection(self.request, [selection])
        self.assertEqual(decode_selection(token)[1][0][1]["date"], "2026-12-02")
        query = selected_query(self.request, [selection])
        self.assertIn(b"2026-12-02", query.flight_data[0].SerializeToString())

    def test_metro_selection_accepts_member_airports_and_rejects_unrelated_ones(self):
        request = SearchRequest(
            origin="NYC", destination="PAR", date="2026-12-01", return_date="2026-12-10",
        )
        outbound = [self.selected[0] | {"destination": "CDG"}]
        returning = [raw_selection(self.return_flight[0])[0] | {
            "origin": "ORY", "destination": "EWR",
        }]
        token = encode_selection(request, [outbound, returning])
        self.assertEqual(decode_selection(token), (request, [outbound, returning]))

        unrelated = [returning[0] | {"destination": "BOS"}]
        with self.assertRaisesRegex(ValueError, "destination does not match"):
            encode_selection(request, [outbound, unrelated])


if __name__ == "__main__":
    unittest.main()
