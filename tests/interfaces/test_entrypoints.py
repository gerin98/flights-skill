"""Exercise the module entry points without contacting Google or opening a browser."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from flights_skill import server
from tests.interfaces.helpers import run_cli


ROOT = Path(__file__).resolve().parents[2]


def _module(name, *args, cwd=ROOT, stdin=""):
    return subprocess.run(
        [sys.executable, "-m", name, *args], cwd=cwd, input=stdin, text=True,
        capture_output=True, check=True, timeout=15,
    ).stdout


class EntryPointTests(unittest.TestCase):
    """Exercise the documented CLI, MCP server and optional live test."""

    def test_cli_help_lists_module_commands(self):
        """Help gives copyable commands for every search mode."""
        help_text = _module("flights_skill", "--help")
        self.assertIn("usage: python -m flights_skill", help_text)
        self.assertIn("--airlines", help_text)
        for command in ("dates", "explore", "returns", "fares"):
            self.assertIn(f"python -m flights_skill {command} ", help_text)

    def test_cli_errors_use_the_module_name(self):
        """Missing arguments point users to the correct invocation."""
        for command in ("dates", "explore", "returns", "fares"):
            with self.subTest(command=command):
                error = run_cli(command)["error"]
                self.assertIn(f"Usage: python -m flights_skill {command} ", error)

    def test_server_module_lists_tools_with_only_the_package(self):
        """A standalone package can serve JSON-RPC without files from the repo root."""
        request = {"jsonrpc": "2.0", "id": 5, "method": "tools/list"}
        with TemporaryDirectory() as directory:
            shutil.copytree(
                ROOT / "flights_skill", Path(directory) / "flights_skill",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            output = _module(
                "flights_skill.server", cwd=directory, stdin=json.dumps(request) + "\n",
            )
        self.assertEqual(json.loads(output), server.handle_request(request))

    def test_live_check_is_discoverable_by_name(self):
        """Resolve the opt-in command without running its live test."""
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromName("tests.live_smoke")
        self.assertEqual(loader.errors, [])
        self.assertEqual(suite.countTestCases(), 1)
