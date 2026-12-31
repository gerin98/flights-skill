"""Collect fare details for a validated one-way or round-trip booking token."""

from ..search.selection import decode_booking_token, flight_url, selected_query
from .browser import fetch_booking_pages
from .fares import parse_booking_page


def get_booking_details(booking_token: str) -> dict:
    """Return Google's fare tiers for an exact selected itinerary, with a manual booking link."""
    request, selections = decode_booking_token(booking_token)
    url = flight_url(selected_query(request, selections))
    fares, policies, fee_notes = {}, {}, set()
    warnings = []
    for html in fetch_booking_pages(url, warnings=warnings):
        page_fares, page_policies, page_notes = parse_booking_page(html, request.currency)
        for fare in page_fares:
            fares[(fare["book_with"], fare["fare_type"], fare["price"])] = fare
        for policy in page_policies:
            policies[policy["url"]] = policy
        fee_notes.update(page_notes)
    if not fares:
        raise ValueError(
            f"No readable booking fares in {request.currency}. Open booking_url manually."
        )
    return {
        "source": "Google Flights", "currency": request.currency, "search": request.metadata(),
        "selected_flights": selections, "booking_url": url,
        "price_scope": f"{request.trip_type}_all_passengers",
        "booking_options": list(fares.values()), "baggage_policies": list(policies.values()),
        "fee_notes": sorted(fee_notes), "partial": bool(warnings),
        "notes": [
            *warnings,
            "Fare prices and baggage/seat terms are reported by Google for the selected flights. "
            "Baggage amounts are reported separately from fare totals.",
            "Missing bag or seat details are unknown. Exact prices for individual "
            "seats may require the airline seat map. Confirm final availability at checkout.",
            "Open booking_url to choose the fare and book manually. No booking was made.",
        ],
    }
