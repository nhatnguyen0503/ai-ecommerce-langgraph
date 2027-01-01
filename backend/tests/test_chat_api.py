"""Chat and admin endpoints over HTTP, with the real graph, InMemorySaver and a scripted LLM."""

import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.refund.context import Intent
from app.agent.refund.graph import build_graph
from app.agent.refund.runtime import AgentRuntime
from app.dependencies import chat_limiter, get_agent_runtime
from app.main import app
from app.models import Order, ReturnRequest, User
from app.security import create_access_token
from app.seed import ADMIN_EMAIL, SAMPLE_ORDERS
from app.services.chat_service import WAITING_FOR_ADMIN_REPLY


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


def thread_of(db, request_id: int) -> str:
    return db.get(ReturnRequest, request_id).thread_id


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


def test_message_while_waiting_for_admin_does_not_run_the_graph(api, db, llm, monkeypatch):
    thread_id = thread_of(db, start_large_return(api, db, llm))
    monkeypatch.setattr(llm, "extract_intent", lambda messages: pytest.fail("graph ran"))

    body = chat(api, db, "liisa@example.fi", "Any news?", thread_id).json()

    assert body["reply"] == WAITING_FOR_ADMIN_REPLY
    assert body["waiting_for"] == "admin_approval"


def test_decision_still_reaches_the_customer_after_a_message_while_waiting(api, db, llm):
    request_id = start_large_return(api, db, llm)
    chat(api, db, "liisa@example.fi", "Any news?", thread_of(db, request_id))

    decision = api.post(
        f"/admin/returns/{request_id}/decision",
        json={"approved": True},
        headers=auth(db, ADMIN_EMAIL),
    )

    assert decision.json()["customer_reply"] == "reply"  # the graph resumed
    assert db.get(ReturnRequest, request_id).status == "awaiting_return"


def test_stream_while_waiting_for_admin_sends_only_the_status(api, db, llm):
    thread_id = thread_of(db, start_large_return(api, db, llm))

    response = api.post(
        "/chat/stream",
        json={"message": "Any news?", "thread_id": thread_id},
        headers=auth(db, "liisa@example.fi"),
    )

    events = read_events(response)
    assert [name for name, _ in events] == ["thread", "done"]
    assert events[-1][1]["reply"] == WAITING_FOR_ADMIN_REPLY


def read_events(response) -> list[tuple[str, dict]]:
    events = []
    for block in response.text.strip().split("\n\n"):
        name_line, data_line = block.split("\n")
        events.append(
            (name_line.removeprefix("event: "), json.loads(data_line.removeprefix("data: ")))
        )
    return events


def test_stream_reports_each_step_then_the_result(api, db, llm):
    llm.intent = Intent(order_id="FI-10239", kind="order_status")

    response = api.post(
        "/chat/stream",
        json={"message": "Where is FI-10239?"},
        headers=auth(db, "aino@example.fi"),
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = read_events(response)
    names = [name for name, _ in events]
    assert names[0] == "thread" and names[-1] == "done"
    steps = [data["node"] for name, data in events if name == "status"]
    assert steps == ["extract_intent", "lookup_order", "respond"]
    assert events[-1][1]["reply"] == "reply"


def test_stream_on_someone_elses_thread_is_404(api, db, llm):
    llm.intent = Intent(order_id="FI-10239", kind="order_status")
    thread_id = chat(api, db, "aino@example.fi", "Where is FI-10239?").json()["thread_id"]

    response = api.post(
        "/chat/stream",
        json={"message": "hi", "thread_id": thread_id},
        headers=auth(db, "liisa@example.fi"),
    )

    assert response.status_code == 404


def test_stream_sends_reply_pieces_once(api, db):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from langchain_core.messages import AIMessage, AIMessageChunk

    from app.repositories.chat_repository import ChatRepository
    from app.services.chat_service import ChatService

    graph = MagicMock()
    graph.stream.return_value = iter(
        [
            ("messages", (AIMessageChunk("Hel"), {"langgraph_node": "respond"})),
            ("messages", (AIMessageChunk("lo"), {"langgraph_node": "respond"})),
            ("messages", (AIMessage("Hello"), {"langgraph_node": "respond"})),  # the saved copy
            ("messages", (AIMessageChunk('{"kind"'), {"langgraph_node": "extract_intent"})),
        ]
    )
    graph.get_state.return_value = SimpleNamespace(values={"messages": []}, next=(), interrupts=())
    service = ChatService(ChatRepository(db), MagicMock(), SimpleNamespace(graph=graph, llm=None))
    user = db.query(User).filter_by(email="aino@example.fi").one()

    tokens = [
        data["text"] for name, data in service.stream_send(user, "hi", None) if name == "token"
    ]
    assert tokens == ["Hel", "lo"]


def test_chat_is_rate_limited_per_user(api, db, llm, monkeypatch):
    monkeypatch.setattr(chat_limiter, "max_attempts", 2)
    llm.intent = Intent(order_id="FI-10234", kind="order_status")

    first = chat(api, db, "aino@example.fi", "Where is FI-10234?")
    second = chat(api, db, "aino@example.fi", "Where is FI-10234?")
    third = chat(api, db, "aino@example.fi", "Where is FI-10234?")

    assert [first.status_code, second.status_code] == [200, 200]
    assert third.status_code == 429
    assert int(third.headers["Retry-After"]) > 0


def test_one_users_limit_does_not_block_another(api, db, llm, monkeypatch):
    monkeypatch.setattr(chat_limiter, "max_attempts", 1)
    llm.intent = Intent(order_id="FI-10236", kind="order_status")

    chat(api, db, "aino@example.fi", "hi")
    blocked = chat(api, db, "aino@example.fi", "hi")
    other = chat(api, db, "liisa@example.fi", "Where is FI-10236?")

    assert blocked.status_code == 429
    assert other.status_code == 200


# --- history ------------------------------------------------------------------------


def history(api, db, email: str, thread_id: str):
    return api.get(f"/chat/{thread_id}/messages", headers=auth(db, email))


def test_history_returns_the_messages_of_the_thread(api, db, llm):
    llm.intent = Intent(order_id="FI-10239", kind="order_status")
    thread_id = chat(api, db, "aino@example.fi", "Where is FI-10239?").json()["thread_id"]

    response = history(api, db, "aino@example.fi", thread_id)

    assert response.status_code == 200
    body = response.json()
    assert body["messages"] == [
        {"role": "user", "content": "Where is FI-10239?"},
        {"role": "assistant", "content": "reply"},
    ]
    assert body["waiting_for"] is None
    assert "order" not in body  # no internal state in the answer


def test_history_shows_a_pending_cancel_question(api, db, llm):
    llm.intent = Intent(order_id="FI-10239", kind="cancel")
    thread_id = chat(api, db, "aino@example.fi", "Cancel FI-10239").json()["thread_id"]

    body = history(api, db, "aino@example.fi", thread_id).json()

    assert body["waiting_for"] == "customer_confirmation"
    assert body["question"]["order_id"] == "FI-10239"


def test_someone_elses_history_is_404(api, db, llm):
    llm.intent = Intent(order_id="FI-10239", kind="order_status")
    thread_id = chat(api, db, "aino@example.fi", "Where is FI-10239?").json()["thread_id"]

    assert history(api, db, "liisa@example.fi", thread_id).status_code == 404


def test_list_threads_returns_only_the_users_own_threads(api, db, llm):
    llm.intent = Intent(order_id="FI-10239", kind="order_status")
    first = chat(api, db, "aino@example.fi", "Where is FI-10239?").json()["thread_id"]
    second = chat(api, db, "aino@example.fi", "Where is FI-10239?").json()["thread_id"]

    mine = api.get("/chat/threads", headers=auth(db, "aino@example.fi")).json()
    theirs = api.get("/chat/threads", headers=auth(db, "liisa@example.fi")).json()

    assert {t["id"] for t in mine} == {first, second}
    assert theirs == []


def test_reading_history_does_not_count_against_the_chat_limit(api, db, llm, monkeypatch):
    monkeypatch.setattr(chat_limiter, "max_attempts", 1)
    llm.intent = Intent(order_id="FI-10239", kind="order_status")
    thread_id = chat(api, db, "aino@example.fi", "Where is FI-10239?").json()["thread_id"]

    statuses = [history(api, db, "aino@example.fi", thread_id).status_code for _ in range(3)]

    assert statuses == [200, 200, 200]
