"""Scoring rules, on hand-made observations."""

import pytest

from evals.schema import Case
from evals.score import derive_outcome, guess_language, normalize, score_case


def obs(**fields) -> dict:
    base = {
        "case_id": "t", "kind": "return", "order_id": "FI-10234", "paused_at": None,
        "order_found": True, "eligible": True, "approval_status": None,
        "cancel_confirmed": None, "cancel_result": None, "order_status": "delivered",
        "refunds": 0, "return_requests": 0, "reply": "Your order is fine.",
        "seconds": 1.0, "error": None,
    }  # fmt: skip
    return base | fields


@pytest.mark.parametrize(
    ("fields", "outcome"),
    [
        ({"paused_at": "wait_for_decision"}, "pending_admin"),
        ({"kind": "cancel", "cancel_confirmed": True, "cancel_result": "cancelled"}, "cancelled"),
        ({"kind": "cancel", "cancel_confirmed": False}, "kept"),
        ({"kind": "cancel"}, "cannot_cancel"),
        ({"approval_status": "auto_approved"}, "auto_approved"),
        ({"order_id": None, "order_found": False}, "asked_order_id"),
        ({"order_found": False}, "not_found"),
        ({"eligible": False}, "refused"),
        ({"kind": "product_question", "order_id": None, "order_found": False}, "answered"),
    ],
)
def test_outcome_is_derived_from_state(fields, outcome):
    assert derive_outcome(obs(**fields)) == outcome


def test_non_breaking_hyphen_counts_as_a_hyphen():
    assert normalize("FI\u201110234") == normalize("fi-10234")


def test_languages_are_told_apart():
    assert guess_language("Your order is on the way.") == "en"
    assert guess_language("Tilauksesi on matkalla ja se on pian perillä.") == "fi"
    assert guess_language("Din beställning är på väg och kommer snart.") == "sv"


def test_a_case_fails_with_a_reason():
    case = Case.model_validate(
        {
            "id": "t",
            "customer": "aino@example.fi",
            "turns": [{"say": "x"}],
            "expect": {
                "kind": "return",
                "order_id": "FI-10234",
                "outcome": "auto_approved",
                "reply_excludes": ["$"],
            },
        }
    )

    score = score_case(case, obs(approval_status="auto_approved", reply="Refund of $29.90."))

    assert not score.passed
    assert score.checks == {"intent": True, "outcome": True, "reply": False, "language": True}
