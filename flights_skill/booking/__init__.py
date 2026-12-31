"""Read selected fares or inspect the corresponding request offline."""

from .details import get_booking_details
from .request import BookingRequest, prepare_booking_request

__all__ = ["get_booking_details", "BookingRequest", "prepare_booking_request"]
