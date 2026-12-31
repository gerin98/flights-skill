"""Run the local smoke test with python -m unittest -v live_smoke."""

import unittest

from tests.live_smoke import LiveFlightsTest

__all__ = ["LiveFlightsTest"]


if __name__ == "__main__":
    unittest.main()
