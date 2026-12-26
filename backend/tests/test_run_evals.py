"""The eval runner itself, with a fake LLM: fresh data per case, observations filled in."""

from app.agent.refund.context import Intent
from app.models import Order
from evals.schema import Case
from scripts.run_evals import fresh_db, run_case


class ScriptedLLM:
    def __init__(self, intent: Intent) -> None:
        self.intent = intent

    def extract_intent(self, messages):
        return self.intent

    def write_reply(self, messages, facts: str) -> str:
        return "Return code JJFIRET00000001, 29.90 EUR."


def make_case(turns: list[dict]) -> Case:
    return Case.model_validate(
        {
            "id": "t",
            "customer": "aino@example.fi",
            "turns": turns,
            "expect": {"kind": "return", "outcome": "auto_approved"},
        }
    )


def test_fresh_db_has_the_seed_orders():
    db = fresh_db()
    assert db.get(Order, "FI-10234") is not None
    db.close()


def test_small_return_is_observed():
    llm = ScriptedLLM(Intent(order_id="FI-10234", kind="return"))

    observation = run_case(make_case([{"say": "I want to return FI-10234"}]), llm)

    assert observation.error is None
    assert observation.kind == "return"
    assert observation.approval_status == "auto_approved"
    assert observation.return_requests == 1
    assert "JJFIRET" in observation.reply


def test_confirm_turn_resumes_the_graph():
    llm = ScriptedLLM(Intent(order_id="FI-10239", kind="cancel"))

    observation = run_case(make_case([{"say": "Cancel FI-10239"}, {"confirm": True}]), llm)

    assert observation.paused_at is None  # the confirmation was answered
    assert observation.cancel_result == "cancelled"
    assert observation.refunds == 1


def test_unknown_customer_is_recorded_not_raised():
    case = make_case([{"say": "hi"}])
    case.customer = "nobody@example.fi"

    observation = run_case(case, ScriptedLLM(Intent()))

    assert observation.error is not None
