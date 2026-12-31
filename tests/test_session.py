"""Exercise request budgets, caching and cooldowns without waiting or going online."""

# pylint: disable=missing-function-docstring

import unittest
from unittest.mock import Mock, patch

from flights_skill.google import AccessError, ResponseError
from flights_skill.search import search_dates
from flights_skill.session import (
    CACHE_SECONDS, COOLDOWN, MIN_INTERVAL, LookupSession, wait_for_request,
)
from tests.fixtures import itinerary, response


class RequestControlTests(unittest.TestCase):
    """The stdio session is isolated and its nested requests share a budget."""

    def setUp(self):
        self.clock = self.enterContext(patch("flights_skill.session.time"))
        self.clock.monotonic.return_value = 100
        self.session = LookupSession()
        self.lookup = Mock(return_value={"flights": [{"price_amount": 420}]})

    def run_search(self, **options):
        return self.session.run("search", {"route": "JFK"}, self.lookup, **options)

    def test_results_are_copied_and_expire_without_extending_on_hit(self):
        first = self.run_search()
        first["flights"][0]["price_amount"] = 100
        self.clock.monotonic.return_value += CACHE_SECONDS - 1
        cached = self.run_search()
        self.assertEqual(cached["cache_age_seconds"], CACHE_SECONDS - 1)
        self.assertEqual(cached["flights"][0]["price_amount"], 420)
        cached["flights"].clear()
        self.assertEqual(len(self.run_search()["flights"]), 1)
        self.lookup.assert_called_once()
        self.clock.monotonic.return_value += 1
        self.assertNotIn("cache_age_seconds", self.run_search())
        self.assertEqual(self.lookup.call_count, 2)

    @patch("flights_skill.session.CACHE_SIZE", 2)
    def test_lru_keys_include_tool_and_arguments_but_ignore_object_order(self):
        args = {"date": "2027-06-15", "currency": "EUR"}
        self.session.run("one", args, self.lookup)
        self.session.run("two", args, self.lookup)
        reordered = dict(reversed(list(args.items())))
        self.session.run("one", reordered, self.lookup)
        self.session.run("one", {**args, "currency": "USD"}, self.lookup)
        self.session.run("one", args, self.lookup)
        self.session.run("two", args, self.lookup)
        self.assertEqual(self.lookup.call_count, 4)
        LookupSession().run("one", args, self.lookup)
        self.assertEqual(self.lookup.call_count, 5)

    def test_refresh_replaces_quotes_and_failed_refresh_invalidates_previous(self):
        self.run_search()
        self.lookup.return_value = {"flights": []}
        self.assertEqual(self.run_search(refresh=True), {"flights": []})
        self.assertEqual(self.run_search()["flights"], [])
        self.lookup.side_effect = ResponseError("no flight data")
        with self.assertRaises(ResponseError):
            self.run_search(refresh=True)
        with self.assertRaises(ResponseError):
            self.run_search()
        self.assertEqual(self.lookup.call_count, 4)

    def test_partial_and_invalid_refresh(self):
        self.lookup.return_value = {"partial": True}
        self.run_search()
        self.run_search()
        with self.assertRaisesRegex(ValueError, "refresh"):
            self.run_search(refresh=1)
        self.assertEqual(self.lookup.call_count, 2)

    def test_block_stops_new_requests_but_allows_cached_reads(self):
        self.run_search()
        self.lookup.side_effect = AccessError("blocked")
        with self.assertRaisesRegex(AccessError, "blocked"):
            self.session.run("other", {}, self.lookup)
        self.lookup.side_effect = None
        self.assertIn("cache_age_seconds", self.run_search())
        with self.assertRaisesRegex(AccessError, "paused"):
            self.session.run("other", {}, self.lookup, refresh=True)
        with self.assertRaisesRegex(AccessError, "paused"):
            self.run_search(refresh=True)
        self.assertIn("cache_age_seconds", self.run_search())
        self.assertEqual(self.lookup.call_count, 2)
        self.clock.monotonic.return_value += COOLDOWN
        self.session.run("other", {}, self.lookup)
        self.assertEqual(self.lookup.call_count, 3)

    def test_nested_requests_share_pacing_across_calls_but_cache_hits_are_free(self):
        def two_requests():
            wait_for_request()
            wait_for_request()
            return {}

        for key in ("search", "search", "returns"):
            self.session.run(key, {}, two_requests)
        wait_for_request()  # Context restored outside a tool invocation.
        self.assertEqual(self.clock.sleep.call_count, 3)
        self.clock.sleep.assert_called_with(MIN_INTERVAL)

    @patch("flights_skill.session.MAX_REQUESTS", 1)
    @patch("flights_skill.search.transport._search_client")
    def test_budget_keeps_successful_dates_and_resets_on_next_call(self, client):
        get = client.return_value.get
        get.return_value.status_code = 200
        get.return_value.url = "https://www.google.com/travel/flights/search"
        get.return_value.text = response(best=[itinerary()])

        def compare():
            return search_dates("JFK", "SFO", "2026-12-01", "2026-12-02")

        for count in (1, 2):
            data = self.session.run("search_dates", {}, compare)
            self.assertTrue(data["partial"])
            self.assertEqual(data["dates"][0]["date"], "2026-12-01")
            self.assertIn("Request limit", data["failed_dates"][0]["error"])
            self.assertEqual(get.call_count, count)
