"""Exercise Explore and explicit airport comparisons without network access."""

# pylint: disable=missing-function-docstring

import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

from flights_skill.google import AccessError, ResponseError
from flights_skill.search.explore import EXPLORE_SCHEMA, search_explore
from flights_skill.session import RequestLimitError


DAY = "2027-11-02"


def _places(*cities):
    rows = []
    for key, city, country in cities:
        place = [None] * 12
        place[0], place[2], place[4], place[11] = key, city, country, DAY
        rows.append(place)
    return [None, None, None, [rows]]


def _quote(key, airport, price, *, stops=0, minutes=95):
    summary = ["AC", "Air Canada", stops, minutes, None, airport]
    return [key, [[None, price], None], None, None, None, None, summary]


def _prices(*quotes):
    return [None, None, None, None, [quotes]]


def _response(*chunks):
    text = ")]}'\n\n"
    for data in chunks:
        record = ["wrb.fr", None, json.dumps(data, ensure_ascii=False)]
        frame = json.dumps([record], ensure_ascii=False)
        text += f"{len(frame.encode())}\n{frame}\n"
    return text


class ExploreTests(unittest.TestCase):
    """Preserve search constraints and quote scope across discovery and follow-up."""

    def setUp(self):
        self.wait = self.enterContext(patch("flights_skill.search.explore.wait_for_request"))
        client = self.enterContext(patch("flights_skill.search.explore.primp.Client"))
        self.post = client.return_value.post
        self.response = self.post.return_value
        self.response.status_code = 200
        self.response.text = _response(
            _prices(_quote("/g/q", "YQB", 110), _quote("/m/m", "YUL", 79)),
            _places(("/m/m", "Montréal", "Canada"), ("/g/q", "Québec", "Canada")),
            _prices(_quote("/m/m", "YUL", 93), _quote("/m/u", "YVR", None)),
            _places(("/m/u", "Vancouver", "Canada")),
        )
        self.routes = self.enterContext(patch("flights_skill.search.explore.search_flights"))

    def filters(self):
        body = self.post.call_args.kwargs["content"].decode("ascii")
        payload = json.loads(parse_qs(body)["f.req"][0])
        return json.loads(payload[1])[3]

    def test_cheapest_destinations_join_multiple_frames_by_place(self):
        result = search_explore("jfk", DAY, currency="cad", limit=1)
        self.wait.assert_called_once()
        self.post.assert_called_once()
        self.routes.assert_not_called()
        self.assertEqual(self.post.call_args.kwargs["params"]["curr"], "CAD")
        self.assertFalse(self.post.call_args.kwargs["follow_redirects"])
        self.assertEqual(result["result_scope"], "region")
        self.assertFalse(result["partial"])
        self.assertEqual(len(result["destinations"]), 1)
        best = result["destinations"][0]
        self.assertEqual(best["name"], "Montréal")
        self.assertEqual(best["price"], "CAD 79")
        self.assertEqual(best["search_arguments"], {
            "origin": "JFK", "destination": "YUL", "date": DAY, "adults": 1,
            "currency": "CAD", "cabin": "economy",
        })
        filters = self.filters()
        self.assertEqual(filters[2], 2)
        self.assertEqual(filters[13][0][:4], [[[["JFK", 0]]], [[["/m/02j71", 6]]], None, 0])

    def test_round_trip_pins_dates_and_applies_filters_before_limit(self):
        self.response.text = _response(
            _places(("/m/a", "Rome", "Italy"), ("/m/b", "Nice", "France")),
            _prices(_quote("/m/a", "FCO", 120, stops=1),
                    _quote("/m/a", "FCO", 110, minutes=700),
                    _quote("/m/a", "FCO", 1900), _quote("/m/b", "NCE", 550)),
        )
        options = {
            "return_date": "2027-11-10", "adults": 2, "cabin": "business",
            "max_stops": 0, "max_price": 600, "max_duration_minutes": 500,
        }
        result = search_explore("NYC", DAY, destination="europe", **options)
        self.assertEqual(len(result["destinations"]), 1)
        self.assertEqual(result["destinations"][0]["search_arguments"], {
            "origin": "NYC", "destination": "NCE", "date": DAY, "currency": "USD", **options,
        })
        filters = self.filters()
        self.assertEqual(filters[2], 1)
        self.assertEqual(filters[5:8], [3, [2, 0, 0, 0], [None, 600]])
        self.assertEqual(filters[13][0], [
            [[["/m/02_286", 4]]], [[["/m/02j9z", 6]]], [4, 23, 8, 8],
            1, None, None, DAY, [500],
        ])

    def test_skip_missing_fares_and_flag_partial_data(self):
        places = _places(("/m/q", "Québec", "Canada"), ("/m/m", "Montréal", "Canada"))
        self.response.text = _response(places, _prices(
            _quote("/m/q", "YQB", None), _quote("/m/m", "YUL", False),
            _quote("/m/m", "abc", 1), _quote("/m/q", "YQB", 100),
        ))
        result = search_explore("JFK", DAY)
        self.assertTrue(result["partial"])
        self.assertEqual([r["destination"] for r in result["destinations"]], ["YQB"])

    def test_no_matching_prices_is_distinct_from_unpriced_results(self):
        city = _places(("/m/m", "Montréal", "Canada"))
        self.response.text = _response(city, _prices(_quote("/m/m", "YUL", None)))
        self.assertEqual(search_explore("JFK", DAY)["destinations"], [])
        self.response.text = _response(city, _prices(_quote("/m/b", "LHR", 142)))
        with self.assertRaisesRegex(ResponseError, "matching price data"):
            search_explore("JFK", DAY)

    def test_wrong_currency_not_relabelled(self):
        # Base64-encoded ItinerarySummary containing Price.currency = CAD.
        quote = _quote("/m/m", "YUL", 99)
        quote[1][1] = "GgUaA0NBRA=="
        self.response.text = _response(
            _places(("/m/m", "Montréal", "Canada")), _prices(quote),
        )
        with self.assertRaisesRegex(ResponseError, "different currency"):
            search_explore("JFK", DAY)

    def test_malformed_or_application_errors_have_actionable_messages(self):
        for body, expected in (
            ("<html>No records</html>", "Missing"),
            ('[["wrb.fr",null,"bad-json"]]', "Malformed"),
            ('[["wrb.fr",null,null,null,null,[13,null,[]]]]', "code 13"),
        ):
            with self.subTest(body=body):
                self.response.text = body
                with self.assertRaisesRegex(ResponseError, expected + ".*candidates"):
                    search_explore("JFK", DAY)
        self.routes.assert_not_called()

    def test_no_retries_or_alternate_requests_on_block(self):
        for status in (302, 403, 429):
            with self.subTest(status=status):
                self.post.reset_mock()
                self.response.status_code = status
                with self.assertRaisesRegex(AccessError, f"HTTP {status}"):
                    search_explore("JFK", DAY)
                self.post.assert_called_once()
                self.routes.assert_not_called()

    def test_candidate_comparison_is_explicit_and_partial_failures_are_visible(self):
        self.routes.side_effect = [
            ResponseError("No flight data"),
            {"flights": [
                {"name": "Air Canada", "price": f"${value}", "price_amount": value,
                 "stops": 0, "duration_minutes": 250}
                for value in (200, 140)
            ], "search_url": "https://www.google.com/travel/flights"},
        ]
        data = search_explore("JFK", DAY, candidates=["YUL", "yyz"], max_price=220)
        self.post.assert_not_called()
        self.assertEqual(self.routes.call_count, 2)
        self.assertTrue(data["partial"])
        self.assertEqual(data["failed_candidates"], ["YUL"])
        self.assertEqual(data["result_scope"], "candidates")
        self.assertEqual(data["destinations"][0]["destination"], "YYZ")
        self.assertEqual(data["destinations"][0]["price_amount"], 140)
        self.assertEqual(self.routes.call_args.kwargs, data["destinations"][0]["search_arguments"])

    def test_candidate_search_failure_and_empty_results_are_distinct(self):
        self.routes.return_value = {"flights": []}
        result = search_explore("JFK", DAY, candidates=["SFO"])
        self.assertEqual(result["destinations"], [])
        self.assertFalse(result["partial"])
        self.routes.side_effect = ResponseError("Missing data")
        with self.assertRaisesRegex(ResponseError, "All candidate searches failed"):
            search_explore("JFK", DAY, candidates=["SFO"])

    def test_block_stops_candidate_lookups(self):
        self.routes.side_effect = AccessError("Blocked")
        with self.assertRaises(AccessError):
            search_explore("JFK", DAY, candidates=["YUL", "YYZ"])
        self.routes.assert_called_once()

    def test_request_budget_stops_candidate_searches(self):
        limit = RequestLimitError("Request limit reached")
        self.routes.side_effect = [{"flights": []}, limit]
        data = search_explore("JFK", DAY, candidates=["YUL", "YYZ", "YVR"])
        self.assertEqual(data["failed_candidates"], ["YYZ", "YVR"])
        self.assertTrue(data["partial"])
        self.assertEqual(self.routes.call_count, 2)
        self.routes.side_effect = limit
        with self.assertRaisesRegex(RequestLimitError, "Request limit"):
            search_explore("JFK", DAY, candidates=["YUL", "YVR"])

    def test_unverifiable_dates_and_filtered_fields_are_partial(self):
        for day, stops, duration in (
            (None, 0, 100), ("2027-10-03", 0, 100), (DAY, None, 100), (DAY, 0.5, 100),
            (DAY, 0, None),
        ):
            places = _places(("/m/m", "Montréal", "Canada"))
            places[3][0][0][11] = day
            self.response.text = _response(
                places, _prices(_quote("/m/m", "YUL", 89, stops=stops, minutes=duration)),
            )
            result = search_explore("JFK", DAY, max_stops=1, max_duration_minutes=150)
            self.assertTrue(result["partial"])
            self.assertEqual(result["destinations"], [])

    def test_invalid_arguments_fail_before_network(self):
        self.assertEqual(EXPLORE_SCHEMA["required"], ["origin", "date"])
        for kwargs in (
            {"destination": "LAX"}, {"return_date": "2027-11-26"}, {"return_date": DAY},
            {"adults": 0}, {"max_price": True}, {"max_duration_minutes": -1},
            {"max_stops": -1}, {"currency": "ZZZ"}, {"cabin": []}, {"limit": 0},
            {"candidates": ["JFK"]}, {"candidates": ["YUL", "yul"]},
            {"candidates": ["YUL", "../"]}, {"candidates": ["YUL"] * 6},
            {"candidates": ["CDG"], "destination": "ASIA"}, {"extra": True},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                search_explore("JFK", DAY, **kwargs)
        self.wait.assert_not_called()
        self.post.assert_not_called()
        self.routes.assert_not_called()
