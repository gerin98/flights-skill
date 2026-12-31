"""Compatibility import for the offline fare request builder."""

from flights_skill.booking.request import BookingRequest, prepare_booking_request

__all__ = ["BookingRequest", "prepare_booking_request"]
