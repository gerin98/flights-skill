"""Identify Google Flights response failures without exposing URLs or page contents."""

import json
import re
from urllib.parse import urlsplit


class ResponseError(ValueError):
    """A transient failure that may recover on another view of the same query."""


class AccessError(RuntimeError):
    """An interstitial or refusal that should stop retries, including metro fan-out."""


def check_response(url, status):
    """Distinguish a rate limit or consent page from an empty result."""
    target = urlsplit(url)
    if target.hostname == "consent.google.com":
        raise AccessError("Google requested consent. Open Google Flights manually.")
    if target.path == "/sorry" or target.path.startswith("/sorry/"):
        raise AccessError(
            f"Google Flights returned a traffic challenge (/sorry/, HTTP {status}). Retry later."
        )
    if status in (403, 429):
        raise AccessError(f"Google Flights access blocked (HTTP {status}). Retry later.")
    if status >= 400:
        raise ResponseError(f"Google Flights returned HTTP {status}")
    if target.path == "/sgsync":
        raise ResponseError(f"Google returned a session page (/sgsync, HTTP {status})")
    if target.hostname != "www.google.com" or not target.path.startswith("/travel/flights"):
        raise AccessError(f"Unexpected redirect away from Google Flights (HTTP {status})")


def callback_data(parser):
    """Read ds:1, including Google's application-level errors on HTTP 200 pages."""
    script = parser.css_first(r"script.ds\:1")
    if script is None:
        body = parser.body
        if body is not None and "unusual traffic" in body.text().lower():
            raise AccessError("Google reported unusual traffic. Retry later.")
        raise ResponseError("Google Flights response contains no flight data (missing ds:1)")
    marker = re.search(r"\bdata\s*:\s*", script.text())
    if not marker:
        raise ResponseError("Google Flights response contains no flight data in ds:1")
    data = script.text()[marker.end():]
    try:
        payload, end = json.JSONDecoder().raw_decode(data)
    except json.JSONDecodeError as error:
        raise ResponseError("Google Flights returned malformed ds:1 JSON") from error
    if re.search(r"\berrorHasStatus\s*:\s*true\b", data[end:]):
        code = payload[0] if isinstance(payload, list) and payload else None
        detail = f", code {code}" if isinstance(code, int) else ""
        raise ResponseError(f"Google Flights returned an error (ds:1{detail})")
    return payload
