"""Exercise the SQLite fare ledger across independent checks without network access."""

# pylint: disable=missing-function-docstring

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sqlite3
from stat import S_IMODE
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

from flights_skill.history import history_path, read_history, record_prices


FIRST = "2027-01-01T12:00:00Z"
SECOND = "2027-01-02T12:00:00Z"
THIRD = "2027-01-03T12:00:00Z"


def _record(prices, timestamp):
    quotes = {key: (timestamp, price) for key, price in prices.items()}
    return record_prices(quotes, min_drop=1, max_price=None)


class PriceHistoryTests(unittest.TestCase):
    """Each check opens a separate connection to the same private database."""

    def setUp(self):
        # pylint: disable-next=consider-using-with
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_STATE_HOME=root))
        self.assertEqual(history_path(), Path(root) / "flights-skill" / "prices.sqlite3")

    def test_empty_batch_and_first_read_create_no_state(self):
        self.assertEqual(_record({}, FIRST), {})
        self.assertEqual(read_history(["a", "b"], 5), {"a": [], "b": []})
        self.assertFalse(history_path().parent.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX file permissions")
    def test_new_database_is_private(self):
        _record({"a": 500}, FIRST)
        path = history_path()
        self.assertEqual(S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(S_IMODE(path.stat().st_mode), 0o600)

    def test_concurrent_checks_alert_once_for_the_same_low(self):
        _record({"a": 500}, FIRST)
        ready = Barrier(2, timeout=5)

        def check(checked_at):
            ready.wait()
            return _record({"a": 400}, checked_at)["a"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(check, [SECOND, THIRD]))

        self.assertEqual(sum(result["should_notify"] for result in results), 1)
        rows = read_history(["a"], 5)["a"]
        self.assertEqual([row["status"] for row in rows].count("price_drop"), 1)
        self.assertEqual(rows[0]["checked_at"], THIRD)

    def test_older_and_duplicate_checks_cannot_replace_the_latest_low(self):
        _record({"a": 500}, SECOND)
        for timestamp in (FIRST, SECOND):
            with self.subTest(timestamp=timestamp):
                result = _record({"a": 300}, timestamp)
                self.assertEqual(result["a"]["status"], "stale")
                self.assertFalse(result["a"]["should_notify"])
        self.assertEqual(read_history(["a"], 5)["a"], [
            {"checked_at": SECOND, "price_amount": 500, "status": "baseline"},
        ])

    def test_first_failed_batch_leaves_empty_readable_history(self):
        with self.assertRaises(sqlite3.IntegrityError):
            _record({"a": 400, "b": None}, FIRST)
        self.assertEqual(read_history(["a", "b"], 5), {"a": [], "b": []})

    def test_failed_batch_rolls_back_an_earlier_alert(self):
        _record({"a": 500}, FIRST)
        with self.assertRaises(sqlite3.IntegrityError):
            _record({"a": 400, "b": None}, SECOND)
        self.assertEqual(read_history(["a", "b"], 5), {
            "a": [{"checked_at": FIRST, "price_amount": 500, "status": "baseline"}],
            "b": [],
        })
        retry = _record({"a": 400, "b": 450}, SECOND)
        self.assertTrue(retry["a"]["should_notify"])
