"""Build selected itinerary requests offline. No requests are sent."""

from .request import BookingRequest, prepare_booking_request

__all__ = ["BookingRequest", "prepare_booking_request"]
