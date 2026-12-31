"""Check the checkout entry points without contacting Google or opening a browser."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import booking_request
from flights_skill import server
from flights_skill.booking import prepare_booking_request


ROOT = Path(__file__).resolve().parents[2]


def _python(*args, cwd=ROOT, stdin=""):
    return subprocess.run(
        [sys.executable, *args], cwd=cwd, input=stdin, text=True, capture_output=True,
        check=True, timeout=15,
    ).stdout


class EntryPointTests(unittest.TestCase):
    """The checkout scripts continue to work when called from another directory."""

    def test_cli_script_and_package_offer_the_same_options(self):
        """The documented script and package command both reach the CLI parser."""
        help_text = _python("-m", "flights_skill", "--help")
        self.assertIn("--airlines", help_text)
        with TemporaryDirectory() as directory:
            script_help = _python(ROOT / "search.py", "--help", cwd=directory)
        self.assertEqual(script_help, help_text)

    def test_stdio_script_lists_the_package_tools(self):
        """Only JSON-RPC responses reach stdout, including when using the script by path."""
        request = {"jsonrpc": "2.0", "id": 5, "method": "tools/list"}
        with TemporaryDirectory() as directory:
            output = _python(
                ROOT / "mcp_server.py", cwd=directory, stdin=json.dumps(request) + "\n",
            )
        self.assertEqual(json.loads(output), server.handle_request(request))

    def test_offline_builder_import(self):
        """Previously documented imports use the package implementation."""
        self.assertIs(booking_request.prepare_booking_request, prepare_booking_request)

    def test_live_check_is_discoverable_by_name(self):
        """Resolve the opt-in command without running its live test."""
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromName("live_smoke")
        self.assertEqual(loader.errors, [])
        self.assertEqual(suite.countTestCases(), 1)
