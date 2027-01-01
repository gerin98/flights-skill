"""Exercise region and custom airport comparisons without network access."""

# pylint: disable=missing-function-docstring

import unittest
from unittest.mock import call, patch

from flights_skill.google import AccessError, ResponseError
from flights_skill.search.explore import EXPLORE_SCHEMA, REGIONS, search_explore
from flights_skill.session import RequestLimitError


DAY = "2027-11-02"
EUROPE = ["LHR", "CDG", "MAD", "FCO", "AMS"]


def _result(*amounts, currency="USD", partial=False):
    return {
        "flights": [
            {"name": "Air Canada", "price_amount": amount, "stops": 0, "duration_minutes": 420,
             "price": f"{currency} {amount}" if amount is not None else None}
            for amount in amounts
        ],
        "currency": currency, "partial": partial, "search_url": "https://example.invalid/search",
    }


class ExploreTests(unittest.TestCase):
    """Preserve search constraints and quote scope across discovery and follow-up."""

    def setUp(self):
        self.routes = self.enterContext(patch("flights_skill.search.explore.search_flights"))
        # Regional discovery itself should never need a separate HTTP client.
        self.enterContext(patch("primp.Client", side_effect=AssertionError("Unexpected HTTP call")))

    def test_region_searches_every_airport_before_limiting_and_reuses_filters(self):
        self.routes.side_effect = [
            _result(*amounts, currency="CAD")
            for amounts in ((590,), (550,), (580, 530), (), (560, 530))
        ]
        filters = {
            "return_date": "2027-12-02", "adults": 2, "cabin": "business",
            "max_stops": 0, "max_price": 600, "max_duration_minutes": 500,
        }
        data = search_explore("yyz", DAY, destination="europe", currency="cad", limit=2, **filters)
        search = {**filters, "origin": "YYZ", "date": DAY, "currency": "CAD"}
        self.assertEqual(self.routes.call_args_list, [
            call(**search, destination=airport, sort_by="price") for airport in EUROPE
        ])
        self.assertEqual(data["result_scope"], "region_airports")
        self.assertEqual(data["search"], {**search, "destination": "EUROPE"})
        self.assertEqual(data["airports"], EUROPE)
        self.assertEqual(data["failed_candidates"], [])
        self.assertFalse(data["partial"])
        self.assertEqual([r["destination"] for r in data["destinations"]], ["AMS", "MAD"])
        for row in data["destinations"]:
            self.assertEqual(row["price"], "CAD 530")
            self.assertEqual(row["search_arguments"], {
                **search, "destination": row["destination"], "sort_by": "price",
            })

    def test_regions_match_the_advertised_airport_lists(self):
        self.routes.return_value = _result()
        self.assertCountEqual(EXPLORE_SCHEMA["properties"]["destination"]["enum"], REGIONS)
        for region, codes in REGIONS.items():
            with self.subTest(region=region):
                self.routes.reset_mock()
                self.assertTrue(codes)
                self.assertEqual(len(codes), len(set(codes)))
                for code in codes:
                    self.assertRegex(code, r"^[A-Z]{3}$")
                data = search_explore("BOS", DAY, destination=region)
                self.assertEqual(data["airports"], list(codes))
                self.assertEqual([c.kwargs["destination"] for c in self.routes.call_args_list],
                                 list(codes))
                self.assertFalse(data["partial"])
                self.assertEqual(data["destinations"], [])

    def test_default_and_regional_lists_skip_origin_airports_and_metro_members(self):
        self.routes.return_value = _result()
        for origin, region, excluded in (
            ("jfk", {}, "JFK"), ("nyc", {"destination": "NORTH_AMERICA"}, "JFK"),
            ("PAR", {"destination": "EUROPE"}, "CDG"),
        ):
            with self.subTest(origin=origin):
                self.routes.reset_mock()
                data = search_explore(origin, DAY, return_date=DAY, **region)
                name = region.get("destination", "ANYWHERE")
                expected = [airport for airport in REGIONS[name] if airport != excluded]
                self.assertEqual(data["search"]["destination"], name)
                self.assertEqual(data["airports"], expected)
                self.assertEqual([c.kwargs["destination"] for c in self.routes.call_args_list],
                                 expected)
                for route in self.routes.call_args_list:
                    self.assertEqual(route.kwargs["return_date"], DAY)

    def test_region_reports_failed_routes_and_keeps_successful_quotes(self):
        self.routes.side_effect = [
            ResponseError("Missing data"), _result(), _result(420), _result(), _result(310),
        ]
        data = search_explore("YYZ", DAY, destination="EUROPE")
        self.assertEqual(data["airports"], EUROPE)
        self.assertTrue(data["partial"])
        self.assertEqual(data["failed_candidates"], ["LHR"])
        self.assertEqual(data["partial_candidates"], [])
        self.assertEqual([r["destination"] for r in data["destinations"]], ["AMS", "MAD"])

    def test_partial_route_keeps_only_usable_fares(self):
        incomplete = _result(80, 270, None, partial=True)
        incomplete["flights"][0]["selection_unavailable"] = True
        self.routes.side_effect = [
            incomplete, _result(), _result(), _result(), _result(),
        ]
        data = search_explore("YYZ", DAY, destination="EUROPE")
        self.assertTrue(data["partial"])
        self.assertEqual(data["failed_candidates"], [])
        self.assertEqual(data["partial_candidates"], ["LHR"])
        self.assertEqual([row["price_amount"] for row in data["destinations"]], [270])

    def test_candidate_comparison_is_explicit_and_partial_failures_are_visible(self):
        self.routes.side_effect = [ResponseError("No flight data"), _result(200, 140)]
        data = search_explore("JFK", DAY, candidates=["YUL", "yyz"], max_price=220)
        self.assertEqual(self.routes.call_count, 2)
        self.assertTrue(data["partial"])
        self.assertEqual(data["failed_candidates"], ["YUL"])
        self.assertEqual(data["result_scope"], "candidates")
        self.assertEqual(data["destinations"][0]["destination"], "YYZ")
        self.assertEqual(data["destinations"][0]["price_amount"], 140)
        self.assertEqual(self.routes.call_args.kwargs, data["destinations"][0]["search_arguments"])

    def test_search_failure_and_empty_results_are_distinct(self):
        for options in ({"candidates": ["SFO"]}, {"destination": "EUROPE"}):
            with self.subTest(options=options):
                self.routes.side_effect = None
                self.routes.return_value = _result()
                result = search_explore("JFK", DAY, **options)
                self.assertEqual(result["destinations"], [])
                self.assertFalse(result["partial"])
                self.routes.side_effect = ResponseError("Missing data")
                with self.assertRaises(ResponseError):
                    search_explore("JFK", DAY, **options)

    def test_block_stops_airport_lookups(self):
        for options in ({"candidates": ["YUL", "YYZ"]}, {"destination": "EUROPE"}):
            with self.subTest(options=options):
                self.routes.reset_mock()
                self.routes.side_effect = AccessError("Blocked")
                with self.assertRaises(AccessError):
                    search_explore("JFK", DAY, **options)
                self.routes.assert_called_once()

    def test_request_limit_marks_remaining_airports_or_raises_without_results(self):
        for options, airports in (
            ({"candidates": ["YUL", "YYZ", "YVR"]}, ["YUL", "YYZ", "YVR"]),
            ({"destination": "EUROPE"}, EUROPE),
        ):
            with self.subTest(options=options):
                self.routes.reset_mock()
                limit = RequestLimitError("Request limit reached")
                self.routes.side_effect = [_result(200), limit]
                data = search_explore("JFK", DAY, **options)
                self.assertEqual(data["failed_candidates"], airports[1:])
                self.assertEqual(data["destinations"][0]["destination"], airports[0])
                self.assertTrue(data["partial"])
                self.assertEqual(self.routes.call_count, 2)
                self.routes.side_effect = limit
                with self.assertRaisesRegex(RequestLimitError, "Request limit"):
                    search_explore("JFK", DAY, **options)

    def test_invalid_arguments_fail_before_network(self):
        self.assertEqual(EXPLORE_SCHEMA["required"], ["origin", "date"])
        for kwargs in (
            {"destination": "LAX"}, {"return_date": "2027-11-01"}, {"return_date": "2027-11-31"},
            {"adults": 0}, {"max_price": True}, {"max_duration_minutes": -1},
            {"max_stops": -1}, {"currency": "ZZZ"}, {"cabin": []}, {"limit": 0},
            {"candidates": []}, {"candidates": ["JFK"]}, {"candidates": ["YUL", "yul"]},
            {"candidates": ["YUL", "../"]}, {"candidates": [*EUROPE, "YUL"]},
            {"candidates": ["CDG"], "destination": "ASIA"}, {"extra": True},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                search_explore("JFK", DAY, **kwargs)
        self.routes.assert_not_called()
