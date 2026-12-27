"""Chat and admin endpoints over HTTP, with the real graph, InMemorySaver and a scripted LLM."""

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.refund.context import Intent
from app.agent.refund.graph import build_graph
from app.agent.refund.runtime import AgentRuntime
from app.dependencies import get_agent_runtime
from app.main import app
from app.models import Order, ReturnRequest, User
from app.security import create_access_token
from app.seed import ADMIN_EMAIL, SAMPLE_ORDERS


class ScriptedLLM:
    """Returns whatever intent the test sets; replies with a fixed text."""

    def __init__(self) -> None:
        self.intent = Intent()

    def extract_intent(self, messages):
        return self.intent

    def write_reply(self, messages, facts: str) -> str:
        return "reply"


@pytest.fixture
def llm() -> ScriptedLLM:
    return ScriptedLLM()


@pytest.fixture
def api(client, db, llm):
    """The app with the seed users and orders, and the graph swapped for an in-memory one."""
    roles = {ADMIN_EMAIL: "admin"} | {o["customer_email"]: "customer" for o in SAMPLE_ORDERS}
    for email, role in roles.items():
        db.add(User(email=email, hashed_password="not-used", role=role))
    db.commit()
    ids = {user.email: user.id for user in db.query(User)}
    for data in SAMPLE_ORDERS:
        if db.get(Order, data["id"]) is None:  # conftest's db already has FI-10234
            db.add(Order(**data, user_id=ids[data["customer_email"]]))
    db.commit()

    runtime = AgentRuntime(graph=build_graph(InMemorySaver()), llm=llm)
    app.dependency_overrides[get_agent_runtime] = lambda: runtime
    yield client
    app.dependency_overrides.pop(get_agent_runtime, None)


def auth(db, email: str) -> dict[str, str]:
    user = db.query(User).filter_by(email=email).one()
    token = create_access_token(subject=str(user.id), role=user.role)
    return {"Authorization": f"Bearer {token}"}


def chat(api, db, email: str, message: str, thread_id: str | None = None):
    body: dict = {"message": message}
    if thread_id:
        body["thread_id"] = thread_id
    return api.post("/chat", json=body, headers=auth(db, email))


# --- customers ---------------------------------------------------------------------


def test_chat_needs_a_login(api):
    assert api.post("/chat", json={"message": "hi"}).status_code == 401


def test_first_message_starts_a_thread(api, db, llm):
    llm.intent = Intent(order_id="FI-10239", kind="order_status")

    response = chat(api, db, "aino@example.fi", "Where is FI-10239?")

    assert response.status_code == 200
    body = response.json()
    assert len(body["thread_id"]) == 36  # a server-made UUID
    assert body["reply"] == "reply"
    assert body["waiting_for"] is None


def test_someone_elses_thread_is_not_found(api, db, llm):
    llm.intent = Intent(order_id="FI-10239", kind="order_status")
    thread_id = chat(api, db, "aino@example.fi", "Where is FI-10239?").json()["thread_id"]

    response = chat(api, db, "liisa@example.fi", "hi", thread_id=thread_id)

    assert response.status_code == 404


def test_unknown_fields_are_rejected(api, db):
    response = api.post(
        "/chat",
        json={"message": "hi", "role": "admin"},
        headers=auth(db, "aino@example.fi"),
    )

    assert response.status_code == 422


def test_too_long_message_is_rejected(api, db):
    assert chat(api, db, "aino@example.fi", "x" * 2001).status_code == 422


def test_cancel_waits_for_the_customer_then_cancels(api, db, llm):
    llm.intent = Intent(order_id="FI-10239", kind="cancel")

    first = chat(api, db, "aino@example.fi", "Cancel FI-10239").json()
    assert first["waiting_for"] == "customer_confirmation"
    assert first["question"]["order_id"] == "FI-10239"

    second = api.post(
        f"/chat/{first['thread_id']}/confirm",
        json={"confirmed": True},
        headers=auth(db, "aino@example.fi"),
    )

    assert second.status_code == 200
    assert second.json()["waiting_for"] is None
    assert db.get(Order, "FI-10239").status == "cancelled"


def test_confirm_without_a_question_is_a_conflict(api, db, llm):
    llm.intent = Intent(order_id="FI-10239", kind="order_status")
    thread_id = chat(api, db, "aino@example.fi", "Where is FI-10239?").json()["thread_id"]

    response = api.post(
        f"/chat/{thread_id}/confirm",
        json={"confirmed": True},
        headers=auth(db, "aino@example.fi"),
    )

    assert response.status_code == 409


# --- admin -------------------------------------------------------------------------


def start_large_return(api, db, llm) -> int:
    """Liisa asks to return 219 EUR: the graph waits for an admin. Returns the request id."""
    llm.intent = Intent(order_id="FI-10236", kind="return")
    body = chat(api, db, "liisa@example.fi", "I want to return FI-10236").json()
    assert body["waiting_for"] == "admin_approval"
    return body["question"]["return_request_id"]


def test_admin_lists_and_decides_a_large_return(api, db, llm):
    request_id = start_large_return(api, db, llm)
    admin = auth(db, ADMIN_EMAIL)

    pending = api.get("/admin/returns", headers=admin).json()
    decision = api.post(
        f"/admin/returns/{request_id}/decision", json={"approved": True}, headers=admin
    )

    assert [r["id"] for r in pending] == [request_id]
    assert decision.status_code == 200
    assert decision.json()["customer_reply"] == "reply"
    assert db.get(ReturnRequest, request_id).status == "awaiting_return"  # Posti label made


def test_customer_cannot_decide(api, db, llm):
    request_id = start_large_return(api, db, llm)

    response = api.post(
        f"/admin/returns/{request_id}/decision",
        json={"approved": True},
        headers=auth(db, "liisa@example.fi"),
    )

    assert response.status_code == 403
    assert db.get(ReturnRequest, request_id).status == "pending"


def test_deciding_twice_is_a_conflict(api, db, llm):
    request_id = start_large_return(api, db, llm)
    admin = auth(db, ADMIN_EMAIL)
    url = f"/admin/returns/{request_id}/decision"

    api.post(url, json={"approved": False}, headers=admin)
    second = api.post(url, json={"approved": True}, headers=admin)

    assert second.status_code == 409
    assert db.get(ReturnRequest, request_id).status == "rejected"
