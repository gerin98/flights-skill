"""Shared Google Flights request fields and response diagnostics."""

import json
import logging
import re
from urllib.parse import urlsplit


# Only the opt-in smoke test sends these diagnostics to the console.
SEARCH_LOG = logging.getLogger("flights.search.diagnostics")


# Google uses place IDs for metro areas and airport codes for individual airports.
# https://github.com/punitarani/fli/blob/main/fli/models/google_flights/explore.py
_METROS = {"NYC": "/m/02_286", "PAR": "/m/05qtj"}


def location_filter(code):
    """Encode an airport or metro in the Explore and booking request format."""
    place = [_METROS[code], 4] if code in _METROS else [code, 0]
    return [[place]]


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


def page_signals(parser):
    """Identify common Google interstitials without copying page text into logs."""
    signals = []
    if parser.css_first("form#captcha-form, #recaptcha"):
        signals.append("captcha")
    body = parser.body
    if body is not None:
        # Inline scripts may contain translations for errors the user never sees.
        body = body.clone()
        body.strip_tags(["script", "style", "template"])
        text = " ".join(body.text(separator=" ", strip=True).lower().split())
        for marker, label in (
            ("unusual traffic", "unusual traffic"),
            ("before you continue to google", "consent"),
            ("oops, something went wrong", "error page"),
            ("find and book cheap flights worldwide", "flights home"),
            ("no results returned", "no results"),
            ("no flights found", "no flights"),
        ):
            if marker in text:
                signals.append(label)
    return signals


def _field_type(value):
    # Only describe structure. Never stringify arbitrary data or dictionary keys.
    if value is None:
        return "null"
    if isinstance(value, list):
        return f"list[{len(value)}]"
    if isinstance(value, dict):
        return f"object[{len(value)}]"
    return type(value).__name__


def payload_shape(payload):
    """Summarize the fields a search parser needs, without exposing their values."""
    kind = _field_type(payload)
    if not isinstance(payload, list):
        return kind
    fields = ",".join(_field_type(item) for item in payload[:8])
    # Some short responses begin with a small integer. Its meaning is unverified
    # unless the callback explicitly declares an error status.
    first = payload[0] if payload else None
    prefix = ""
    if (len(payload) < 8 and isinstance(first, int) and not isinstance(first, bool)
            and 0 <= first <= 16):
        prefix = f" first_int={first}"
    return f"{kind} fields=[{fields}]{prefix}"


def callback_data(parser):
    """Read ds:1, including Google's application-level errors on HTTP 200 pages."""
    script = parser.css_first(r"script.ds\:1")
    if script is None:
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
        detail = ""
        if isinstance(code, int) and not isinstance(code, bool) and 0 <= code <= 999:
            detail = f", code {code}"
        raise ResponseError(f"Google Flights returned an error (ds:1{detail})")
    return payload
