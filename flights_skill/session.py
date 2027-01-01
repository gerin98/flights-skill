"""Pace Google lookups and reuse recent complete results in one stdio server."""

from collections import OrderedDict
from contextvars import ContextVar
from copy import deepcopy
import json
import time

from .google import AccessError, ResponseError


# The CLI and stdio server dispatch one tool call at a time. All nested route,
# date and retry requests share the same limits during that call.
_ACTIVE = ContextVar("active_session", default=None)
CACHE_SECONDS = 120
CACHE_SIZE = 64
MAX_REQUESTS = 36
MIN_INTERVAL = 1.0
COOLDOWN = 60


class RequestLimitError(ResponseError):
    """The request budget is used up. A retry in this invocation cannot succeed."""


def wait_for_request():
    """Charge one Google page load or API call to the current tool invocation."""
    session = _ACTIVE.get()
    if session is not None:
        session.before_request()


class LookupSession:
    """In-memory cache for a single CLI or MCP process. Never save tokens to disk."""

    def __init__(self):
        self._cache = OrderedDict()
        self._next_request = 0
        self._blocked_until = 0
        self._remaining = MAX_REQUESTS

    def before_request(self):
        """Serialize requests, including retries, and bound multi-route searches."""
        if not self._remaining:
            raise RequestLimitError("Request limit reached. Narrow the search and try again.")
        self._remaining -= 1
        delay = self._next_request - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self._next_request = time.monotonic() + MIN_INTERVAL

    def run(self, name, arguments, lookup, *, refresh=False, cacheable=True):
        """Cache only complete successes and label any repeated quote with its age."""
        if not isinstance(refresh, bool):
            raise ValueError("refresh must be a boolean")
        key = (name, json.dumps(arguments, sort_keys=True, separators=(",", ":")))
        now = time.monotonic()
        previous = self._cache.get(key)
        if cacheable and previous and not refresh:
            saved, data = previous
            if now - saved < CACHE_SECONDS:
                self._cache.move_to_end(key)
                return {**deepcopy(data), "cache_age_seconds": int(now - saved)}
        if now < self._blocked_until:
            raise AccessError("Google Flights access is paused after a refusal. Retry later.")

        self._cache.pop(key, None)
        self._remaining = MAX_REQUESTS
        token = _ACTIVE.set(self)
        try:
            result = lookup()
        except AccessError:
            self._blocked_until = time.monotonic() + COOLDOWN
            raise
        finally:
            _ACTIVE.reset(token)
        if cacheable and not result.get("partial"):
            self._cache[key] = (now, deepcopy(result))
            if len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return result
