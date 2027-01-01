"""Exercise both entry points and decode their JSON without making live requests."""

from contextlib import redirect_stdout
from io import StringIO
import json

from flights_skill import cli, server


def run_cli(*args):
    """Run a CLI command and read the single JSON object it prints."""
    output = StringIO()
    with redirect_stdout(output):
        status = cli.run(list(args))
    result = json.loads(output.getvalue())
    if status != (1 if "error" in result else 0):
        raise AssertionError(f"Unexpected exit status {status} for CLI result")
    return result


def tool_request(name, *, request_id=12, **args):
    """Make a JSON-RPC tool request with a predictable request ID."""
    return {
        "jsonrpc": "2.0", "id": request_id, "method": "tools/call",
        "params": {"name": name, "arguments": args},
    }


def tool_result(reply):
    """Decode a successful MCP text response."""
    return json.loads(reply["result"]["content"][0]["text"])


def run_tool(name, **args):
    """Dispatch a tool request through the MCP handler and return the decoded result."""
    return tool_result(server.handle_request(tool_request(name, **args)))
