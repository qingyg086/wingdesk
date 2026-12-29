"""Deterministic checks for the airline rules that must not depend on model recall.

These functions only inspect trusted user/reservation records and proposed tool
arguments. They return a useful tool error so the agent can correct its call.
"""

from collections import Counter
from datetime import datetime, timedelta

from core import timetable

EXTRA_BAG_USD = 35
INSURANCE_USD = 18
MIN_CONNECTION_MINUTES = 60
MAX_CONNECTION_MINUTES = 360
FREE_BAGS = {
    "regular": {"basic_economy": 0, "economy": 1, "business": 2},
    "silver": {"basic_economy": 1, "economy": 2, "business": 3},
    "gold": {"basic_economy": 2, "economy": 3, "business": 3},
}
PAYMENT_LIMITS = {"certificate": 1, "credit_card": 1, "gift_card": 2}
FREE_CANCEL_WINDOW = timedelta(hours=24)
INSURED_REASONS = ("weather", "health")
COMPENSATION_PER_PASSENGER = {"cancelled": 120, "delayed": 60}


def expected_nonfree(total: int, membership: str, cabin: str, passengers: int) -> int:
    """Baggage counts are for the entire order; allowance is per passenger."""
    return max(0, total - FREE_BAGS[membership][cabin] * passengers)


def ancillary_fees(nonfree: int, passengers: int, insured: bool) -> int:
    """New booking extras are charged once for the entire itinerary."""
    return nonfree * EXTRA_BAG_USD + (passengers * INSURANCE_USD if insured else 0)


def validate_booking(user: dict, args: dict) -> str | None:
    """Check payment-method counts and baggage charges before booking."""
    if not user:
        return "Error: user not found; booking was not executed"
    profile = user.get("payment_methods", {})
    counts = Counter()
    seen = set()
    for payment in args.get("payment_methods", []):
        pid = payment.get("payment_id")
        if pid in seen or payment.get("amount", 0) <= 0:
            return "Error: invalid or duplicate payment"
        seen.add(pid)
        method = profile.get(pid)
        if not method:
            return f"Error: payment method {pid} is not in the user's profile; booking was not executed"
        source = method.get("source")
        if source not in PAYMENT_LIMITS:
            return f"Error: unsupported payment method {pid}; booking was not executed"
        counts[source] += 1
        if counts[source] > PAYMENT_LIMITS[source]:
            return (f"Error: at most {PAYMENT_LIMITS[source]} {source} payment method(s) "
                    "per reservation; booking was not executed. Choose allowed payment methods and retry.")
    try:
        total = args["total_baggages"]
        nonfree = args["nonfree_baggages"]
        n_people = len(args["passengers"])
        if not isinstance(total, int) or total < 0 or not isinstance(nonfree, int) or not 1 <= n_people <= 5:
            return "Error: invalid baggage or passenger count; booking was not executed"
        expected = expected_nonfree(total, user["membership"], args["cabin"], n_people)
    except (KeyError, TypeError):
        return "Error: missing membership, cabin, or baggage data; booking was not executed"
    if nonfree != expected:
        return (f"Error: nonfree_baggages must be {expected} for {n_people} passenger(s), "
                f"membership={user['membership']}, cabin={args['cabin']}, total_baggages={total}; "
                "booking was not executed. Recalculate payment and retry.")
    return None


def validate_baggage_update(user: dict, reservation: dict, args: dict, *, cabin: str | None = None) -> str | None:
    """Check the proposed total against the order's free allowance."""
    if not user or not reservation:
        return "Error: user or reservation not found; baggage update was not executed"
    try:
        total = args["total_baggages"]
        nonfree = args["nonfree_baggages"]
        n_people = len(reservation["passengers"])
        if not isinstance(total, int) or total < 0 or not isinstance(nonfree, int) or n_people < 1:
            return "Error: invalid baggage or passenger count; baggage update was not executed"
        effective_cabin = cabin or reservation["cabin"]
        expected = expected_nonfree(total, user["membership"], effective_cabin, n_people)
    except (KeyError, TypeError):
        return "Error: missing membership, cabin, or baggage data; baggage update was not executed"
    if nonfree != expected:
        return (f"Error: nonfree_baggages must be {expected} for {n_people} passenger(s), "
                f"membership={user['membership']}, cabin={effective_cabin}, total_baggages={total}; "
                "baggage update was not executed. Recalculate payment and retry.")
    return None


def has_departed(leg: dict, now: datetime) -> bool:
    return leg["status"] in ("flying", "landed") or (leg["status"] != "cancelled" and leg["departure"] <= now)


def validate_itinerary(origin: str, destination: str, flight_type: str, legs: list[dict]) -> str | None:
    """Legs must connect in order and match the origin, destination and trip type on the order."""
    if origin == destination or flight_type not in ("one_way", "round_trip"):
        return "Error: invalid origin, destination or trip type"
    for previous, leg in zip(legs, legs[1:]):
        if previous["destination"] != leg["origin"]:
            return "Error: flights do not connect; each flight must depart from the previous arrival airport"
        if leg["departure"] < previous["arrival"]:
            return "Error: flights overlap; each flight must depart after the previous one arrives"
        turnaround = flight_type == "round_trip" and leg["origin"] == destination
        if timetable.domestic(leg["origin"]) and not turnaround:
            wait = (leg["departure"] - previous["arrival"]).total_seconds() / 60
            if not MIN_CONNECTION_MINUTES <= wait <= MAX_CONNECTION_MINUTES:
                return "Error: domestic connections require 60 to 360 minutes at the same airport"
    end = origin if flight_type == "round_trip" else destination
    if legs[0]["origin"] != origin or legs[-1]["destination"] != end or (
            flight_type == "round_trip" and destination not in [leg["destination"] for leg in legs[:-1]]):
        return f"Error: flights do not match a {flight_type} trip from {origin} to {destination}"
    return None


def validate_flight_change(reservation: dict, flights: list[dict]) -> str | None:
    """Basic economy may change cabin, but not flights."""
    def key(items):
        return [(f["flight_number"], f["date"]) for f in items]
    if reservation["cabin"] == "basic_economy" and key(flights) != key(reservation["flights"]):
        return "Error: basic economy flights cannot be changed; only a cabin upgrade is allowed"
    return None


def validate_cancellation(reservation: dict, legs: list[dict], reason: str | None, now: datetime) -> str | None:
    """Only unused trips, and only on one of the grounds listed in the cancellation policy."""
    if any(has_departed(leg, now) for leg in legs):
        return "Error: part of this trip has already departed; transfer to a human agent"
    if (now - datetime.fromisoformat(reservation["created_at"]) <= FREE_CANCEL_WINDOW
            or reservation["cabin"] == "business"
            or any(leg["status"] == "cancelled" for leg in legs)
            or (reservation["insurance"] == "yes" and reason in INSURED_REASONS)):
        return None
    return ("Error: not eligible for cancellation. It requires booking within 24 hours, an airline-cancelled flight, "
            "business class, or travel insurance with a weather or health reason")


def validate_compensation(user: dict, reservation: dict, disruptions: set[str], amount) -> str | None:
    """disruptions: kinds of disruption this order qualifies for, established from flight records."""
    if not (user["membership"] in ("silver", "gold") or reservation["insurance"] == "yes"
            or reservation["cabin"] == "business"):
        return "Error: not eligible for compensation; requires silver/gold membership, insurance or business class"
    if not disruptions:
        return ("Error: no compensable disruption on this order. A cancelled flight qualifies directly; "
                "a delayed flight qualifies only after the order was changed or cancelled because of it")
    expected = max(COMPENSATION_PER_PASSENGER[kind] for kind in disruptions) * len(reservation["passengers"])
    if amount != expected:
        return f"Error: compensation for this order must be exactly {expected}"
    return None
