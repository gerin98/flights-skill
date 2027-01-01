"""Validate and display Google Flights quotes in the requested currency."""

from base64 import b64decode
import math
from typing import get_args

from fast_flights.pb.flights_pb2 import ItinerarySummary  # pylint: disable=no-name-in-module
from fast_flights.types import Currency
from google.protobuf.message import DecodeError

from .google import ResponseError


CURRENCIES = tuple(sorted(get_args(Currency)))


def check_quote_currency(token, currency):
    """Reject a conflict when Google embeds a currency in the itinerary summary."""
    if not isinstance(token, str):
        return
    try:
        raw = token.replace("-", "+").replace("_", "/")
        wire = b64decode(raw + "=" * (-len(raw) % 4), validate=True)
        summary = ItinerarySummary.FromString(wire)
    except (ValueError, DecodeError):
        return
    if summary.price.currency and summary.price.currency != currency:
        raise ResponseError("Google returned a different currency than requested")


def format_price(amount, currency):
    """Show an explicit code outside USD. The amount comes directly from Google."""
    if amount is None:
        return None
    if (isinstance(amount, bool) or not isinstance(amount, (int, float))
            or amount < 0 or isinstance(amount, float) and not math.isfinite(amount)):
        raise ResponseError("Google Flights returned an invalid fare amount")
    prefix = "$" if currency == "USD" else currency + " "
    return f"{prefix}{amount:,}"
