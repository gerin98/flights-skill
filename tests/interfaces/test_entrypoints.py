"""Exercise the module entry points without contacting Google."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Timer
import unittest

from flights_skill import server
from tests.interfaces.helpers import run_cli, tool_request, tool_result


ROOT = Path(__file__).resolve().parents[2]


def _module(name, *args, cwd=ROOT, stdin=""):
    return subprocess.run(
        [sys.executable, "-m", name, *args], cwd=cwd, input=stdin, text=True,
        capture_output=True, check=True, timeout=15,
    ).stdout


def _copy_package(directory):
    return shutil.copytree(
        ROOT / "flights_skill", Path(directory) / "flights_skill",
        ignore=shutil.ignore_patterns("__pycache__"),
    )


def _version_after_edit(directory, package):
    """Send a second request to the same process after changing a source file."""
    with subprocess.Popen(
        [sys.executable, "-u", "-m", "flights_skill.server"], cwd=directory,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ) as process:
        timeout = Timer(15, process.kill)
        timeout.start()
        try:
            process.stdin.write(json.dumps(tool_request("get_version")) + "\n")
            process.stdin.flush()
            before = tool_result(json.loads(process.stdout.readline()))
            with (package / "server.py").open("a", encoding="utf-8") as source:
                source.write("\n# Local change after launch\n")
            requests = [
                {"method": "notifications/initialized"},
                tool_request("get_version"),
                tool_request("search_return_flights", selection_token="invalid"),
            ]
            output, _ = process.communicate("".join(json.dumps(r) + "\n" for r in requests))
        finally:
            timeout.cancel()
    changed, failed = map(json.loads, output.splitlines())
    return before, tool_result(changed), failed["error"]


class EntryPointTests(unittest.TestCase):
    """Exercise the documented CLI, MCP server and optional live test."""

    def test_cli_help_lists_module_commands(self):
        """Help gives copyable commands for every search mode."""
        help_text = _module("flights_skill", "--help")
        self.assertIn("usage: python -m flights_skill", help_text)
        self.assertIn("--airlines", help_text)
        self.assertNotIn("python -m flights_skill fares", help_text)
        for command in ("dates", "explore", "returns", "track", "history"):
            self.assertIn(f"python -m flights_skill {command} ", help_text)

    def test_cli_errors_use_the_module_name(self):
        """Missing arguments point users to the correct invocation."""
        for command in ("dates", "explore", "returns", "track", "history"):
            with self.subTest(command=command):
                error = run_cli(command)["error"]
                self.assertIn(f"Usage: python -m flights_skill {command} ", error)

    def test_cli_invalid_request_exits_nonzero_with_json(self):
        """Schedulers can detect failure without parsing stdout."""
        result = subprocess.run(
            [sys.executable, "-m", "flights_skill", "JFK", "JFK", "2027-01-01"],
            cwd=ROOT, text=True, capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("different airports", json.loads(result.stdout)["error"])

    def test_stdio_ping_preserves_id_and_ignores_notifications(self):
        """Health checks work without any flight requests."""
        requests = [{"jsonrpc": "2.0", "method": "ping", "id": value} for value in (0, "test")]
        requests.insert(1, {"jsonrpc": "2.0", "method": "ping"})
        with TemporaryDirectory() as directory:
            _copy_package(directory)
            output = _module("flights_skill.server", cwd=directory,
                             stdin="".join(json.dumps(req) + "\n" for req in requests))
        self.assertEqual([json.loads(line) for line in output.splitlines()], [
            {"jsonrpc": "2.0", "id": value, "result": {}} for value in (0, "test")
        ])

    def test_server_module_lists_tools_with_only_the_package(self):
        """A standalone package can serve JSON-RPC without files from the repo root."""
        request = {"jsonrpc": "2.0", "id": 5, "method": "tools/list"}
        with TemporaryDirectory() as directory:
            _copy_package(directory)
            output = _module(
                "flights_skill.server", cwd=directory, stdin=json.dumps(request) + "\n",
            )
        self.assertEqual(json.loads(output), server.handle_request(request))

    def test_running_version_survives_an_update_until_restart(self):
        """Old errors use the startup version, while a new CLI and server see the edit."""
        with TemporaryDirectory() as directory:
            package = _copy_package(directory)
            before, changed, error = _version_after_edit(directory, package)
            log = (Path(directory) / "mcp_server.log").read_text(encoding="utf-8")
            cli = _module("flights_skill", "--version", cwd=directory).strip()
            reply = _module("flights_skill.server", cwd=directory,
                            stdin=json.dumps(tool_request("get_version")) + "\n")
            restarted = tool_result(json.loads(reply))

        self.assertIsNone(before["git_revision"])
        self.assertIs(before["restart_required"], False)
        self.assertEqual(changed, {**before, "restart_required": True})
        self.assertEqual(error["data"]["server_version"], before["version"])
        for message in ("MCP server started", "search_return_flights failed"):
            self.assertTrue(any(before["version"] in line and message in line
                                for line in log.splitlines()))
        self.assertNotEqual(restarted["version"], before["version"])
        self.assertIs(restarted["restart_required"], False)
        self.assertEqual(cli, "flights-skill " + restarted["version"])

    def test_live_check_is_discoverable_by_name(self):
        """Resolve the opt-in command without running its live test."""
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromName("tests.live_smoke")
        self.assertEqual(loader.errors, [])
        self.assertEqual(suite.countTestCases(), 1)
