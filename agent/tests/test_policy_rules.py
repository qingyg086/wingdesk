"""Policy checks reject unsafe writes and give the agent actionable errors."""

from core.policy_rules import validate_booking, validate_baggage_update


USER = {"membership": "silver", "payment_methods": {
    "cert1": {"source": "certificate"}, "cert2": {"source": "certificate"},
    "card": {"source": "credit_card"}, "gift": {"source": "gift_card"},
}}


def booking(**changes):
    args = {"cabin": "economy", "passengers": [{"first_name": "A"}],
            "total_baggages": 2, "nonfree_baggages": 0,
            "payment_methods": [{"payment_id": "cert1", "amount": 100},
                                {"payment_id": "card", "amount": 50}]}
    args.update(changes)
    return args


def test_payment_limit_blocks_two_certificates():
    args = booking(payment_methods=[{"payment_id": "cert1", "amount": 100},
                                    {"payment_id": "cert2", "amount": 155}])
    assert "at most 1 certificate" in validate_booking(USER, args)
    assert validate_booking(USER, booking()) is None


def test_booking_baggage_allowance_is_per_passenger():
    args = booking(passengers=[{}, {}], total_baggages=5, nonfree_baggages=1)
    assert validate_booking(USER, args) is None  # 2 silver economy passengers: 4 free bags
    assert "must be 1" in validate_booking(USER, booking(**{**args, "nonfree_baggages": 2}))


def test_baggage_update_rejects_wrong_charge_and_uses_new_cabin():
    reservation = {"cabin": "basic_economy", "passengers": [{}]}
    args = {"total_baggages": 2, "nonfree_baggages": 1}
    assert "must be 0" in validate_baggage_update(USER, reservation, args, cabin="economy")
    assert validate_baggage_update(USER, reservation, {**args, "nonfree_baggages": 0}, cabin="economy") is None
