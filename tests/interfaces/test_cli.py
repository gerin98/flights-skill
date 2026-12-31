"""CLI argument and error-output tests."""

# pylint: disable=missing-function-docstring

import unittest
from unittest.mock import patch

from tests.interfaces.helpers import run_cli


class SearchCliTests(unittest.TestCase):
    """Verify that CLI failures remain machine-readable."""

    def test_missing_args(self):
        self.assertIn("Usage", run_cli()["error"])

    @patch("flights_skill.cli.search_flights", side_effect=RuntimeError("Search unavailable"))
    def test_error_is_json(self, _fetch):
        result = run_cli("JFK", "SFO", "2026-12-01")
        self.assertEqual(result, {"error": "Search unavailable"})

    @patch("flights_skill.cli.search_flights")
    def test_invalid_flags_are_json_without_searching(self, fetch):
        for flags in (["--adults", "two"], ["--seat", "12A"], ["--cabin", "luxury"]):
            with self.subTest(flags=flags):
                self.assertIn("error", run_cli("JFK", "CDG", "2027-05-01", *flags))
                fetch.assert_not_called()
