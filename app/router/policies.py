"""Read-only policy library and order-level baggage/insurance estimates."""
from functools import lru_cache
from typing import Literal

from fastapi import APIRouter, Depends, Query

from core.policy_retrieval import corpus
from core.policy_rules import (EXTRA_BAG_USD, FREE_BAGS, INSURANCE_USD, ancillary_fees,
                               expected_nonfree)
from router.auth import current_user

router = APIRouter(prefix="/policies", dependencies=[Depends(current_user)])


@lru_cache(maxsize=1)
def library():
    rows, fingerprint = corpus()
    sections = []
    for row in rows:
        body = row["text"].partition("\n")[2]
        sections.append({"title": row["title"], "section": row["section"], "body": body,
                         "source": row["source"], "id": row["id"]})
    return {"version": fingerprint[:12], "sections": sections}


@router.get("")
def policies():
    return library()


@router.get("/estimate")
def estimate(membership: Literal["regular", "silver", "gold"],
             cabin: Literal["basic_economy", "economy", "business"],
             passengers: int = Query(ge=1, le=5), bags: int = Query(ge=0, le=999),
             insured: bool = False):
    paid = expected_nonfree(bags, membership, cabin, passengers)
    per_person = FREE_BAGS[membership][cabin]
    return {"per_person": per_person, "allowance": per_person * passengers, "paid": paid,
            "bag_fee": EXTRA_BAG_USD * paid, "insurance_fee": INSURANCE_USD * passengers if insured else 0,
            "total": ancillary_fees(paid, passengers, insured), "currency": "USD"}
