"""Chat with the support graph over HTTP: thread ownership, turns and admin decisions."""

import logging
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal, cast

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command

from app.agent.refund.context import GraphContext
from app.agent.refund.runtime import AgentRuntime
from app.agent.refund.state import AgentState
from app.config import get_settings
from app.models import ChatThread, User
from app.repositories.chat_repository import ChatRepository
from app.services.order_service import OrderService

logger = logging.getLogger(__name__)

WaitingFor = Literal["customer_confirmation", "admin_approval"]

# Only the customer-facing reply is streamed; extract_intent's JSON never reaches the browser.
REPLY_NODES = {"respond", "acknowledge"}

# Sent instead of running the graph while a return waits for an admin.
WAITING_FOR_ADMIN_REPLY = (
    "Your return request is still being reviewed by our team. "
    "You will see the decision here as soon as it is made."
)


class ThreadNotFoundError(Exception):
    """No such thread for this customer (someone else's thread looks the same: 404)."""


class NotWaitingForCustomerError(Exception):
    """The thread is not waiting for the customer's yes/no (409)."""


@dataclass(frozen=True)
class ChatTurn:
    """What one call returns: the new reply, and who the graph waits for, if anyone."""

    thread_id: str
    reply: str | None
    waiting_for: WaitingFor | None = None
    question: dict[str, Any] | None = None


class ChatService:
    def __init__(
        self, threads: ChatRepository, orders: OrderService, runtime: AgentRuntime
    ) -> None:
        self.threads = threads
        self.orders = orders
        self.runtime = runtime

    # --- customer ---------------------------------------------------------------

    def send(self, user: User, message: str, thread_id: str | None) -> ChatTurn:
        """A customer message. Without a thread id the server starts a new thread."""
        thread = self._own_thread(user, thread_id) if thread_id else self._new_thread(user)
        if (waiting := self._still_with_admin(thread.id)) is not None:
            return waiting
        return self._run({"messages": [HumanMessage(message)]}, thread.id, viewer=user)

    def confirm(self, user: User, thread_id: str, confirmed: bool) -> ChatTurn:
        """The customer's yes/no to the cancel question."""
        thread = self._own_thread(user, thread_id)
        question = self._pending_question(thread.id)
        if question is None or question.get("type") != "customer_confirmation":
            raise NotWaitingForCustomerError(thread.id)
        return self._run(Command(resume={"confirmed": confirmed}), thread.id, viewer=user)

    def stream_send(
        self, user: User, message: str, thread_id: str | None
    ) -> Iterator[tuple[str, dict[str, Any]]]:
        """Like send(), but yields events while the graph runs: thread, status, token, done."""
        thread = self._own_thread(user, thread_id) if thread_id else self._new_thread(user)
        yield "thread", {"thread_id": thread.id}
        if (waiting := self._still_with_admin(thread.id)) is not None:
            yield "done", asdict(waiting)
            return

        before = self._message_count(thread.id)
        graph_input: AgentState = {"messages": [HumanMessage(message)]}
        for mode, payload in self.runtime.graph.stream(
            graph_input,
            self._config(thread.id),
            context=self._context(thread.id, user),
            stream_mode=["tasks", "messages"],
        ):
            if mode == "tasks":
                task = cast(dict[str, Any], payload)
                if "input" in task:  # a node starts (its input is not sent)
                    yield "status", {"node": task["name"]}
            elif mode == "messages":
                chunk, metadata = cast(tuple[BaseMessage, dict[str, Any]], payload)
                is_piece = isinstance(chunk, AIMessageChunk)  # the full AIMessage repeats them
                if is_piece and metadata.get("langgraph_node") in REPLY_NODES and chunk.content:
                    yield "token", {"text": str(chunk.content)}
        yield "done", asdict(self._turn(thread.id, before))

    def list_threads(self, user: User) -> Sequence[ChatThread]:
        return self.threads.list_threads(user.id)

    def history(self, user: User, thread_id: str) -> dict[str, Any]:
        """The customer-visible messages of one of the user's threads, and what it waits for."""
        thread = self._own_thread(user, thread_id)  # someone else's thread -> 404
        values = self.runtime.graph.get_state(self._config(thread.id)).values
        messages = [
            {
                "role": "user" if isinstance(m, HumanMessage) else "assistant",
                "content": str(m.content),
            }
            for m in values.get("messages", [])
            if isinstance(m, HumanMessage | AIMessage) and m.content
        ]
        question = self._pending_question(thread.id)
        return {
            "thread_id": thread.id,
            "messages": messages,
            "waiting_for": question.get("type") if question else None,
            "question": question,
        }

    # --- admin --------------------------------------------------------------------

    def decide_return(self, admin: User, request_id: int, approved: bool) -> ChatTurn | None:
        """Store the decision first (atomic, once), then wake the customer's conversation."""
        self.orders.decide_return_request(request_id, admin, approved)  # raises if not pending
        request = self.orders.repo.get_return_request(request_id)
        assert request is not None, "it was just decided"
        if request.thread_id is None:
            return None  # not opened from a chat: nothing to resume

        question = self._pending_question(request.thread_id)
        if question is None or question.get("type") != "admin_approval":
            logger.warning("decision stored but thread not waiting: request=%s", request_id)
            return None
        order = self.orders.get_order(request.order_id)
        owner = self.orders.repo.session.get(User, order.user_id)
        assert owner is not None, "a chat return always has an owner"
        return self._run(Command(resume={"approved": approved}), request.thread_id, viewer=owner)

    # --- helpers ------------------------------------------------------------------

    def _new_thread(self, user: User) -> ChatThread:
        thread = ChatThread(id=str(uuid.uuid4()), user_id=user.id)
        self.threads.add_thread(thread)
        self.threads.commit()
        logger.info("chat thread created: thread=%s user_id=%s", thread.id, user.id)
        return thread

    def _own_thread(self, user: User, thread_id: str) -> ChatThread:
        thread = self.threads.get_thread(thread_id)
        if thread is None or thread.user_id != user.id:
            raise ThreadNotFoundError(thread_id)  # same error either way: no probing
        return thread

    def _config(self, thread_id: str) -> RunnableConfig:
        return {
            "configurable": {"thread_id": thread_id},
            "run_name": "support-graph",
            "tags": ["api"],
            "metadata": {"thread_id": thread_id},
        }

    def _pending_question(self, thread_id: str) -> dict[str, Any] | None:
        snap = self.runtime.graph.get_state(self._config(thread_id))
        if not snap.next or not snap.interrupts:
            return None
        question: dict[str, Any] = snap.interrupts[0].value
        return question

    def _still_with_admin(self, thread_id: str) -> ChatTurn | None:
        """A fixed status while the thread waits for an admin; None if it does not.

        Running the graph here would start a new turn and drop the pending approval,
        so the admin's decision would never reach the customer.
        """
        question = self._pending_question(thread_id)
        if question is None or question.get("type") != "admin_approval":
            return None
        logger.info("message while waiting for admin: thread=%s", thread_id)
        return ChatTurn(
            thread_id=thread_id,
            reply=WAITING_FOR_ADMIN_REPLY,
            waiting_for="admin_approval",
            question=question,
        )

    def _context(self, thread_id: str, viewer: User) -> GraphContext:
        return GraphContext(
            service=self.orders,
            viewer=viewer,
            llm=self.runtime.llm,
            thread_id=thread_id,
            refund_ceiling_eur=get_settings().auto_approve_refund_ceiling_eur,
        )

    def _message_count(self, thread_id: str) -> int:
        return len(self.runtime.graph.get_state(self._config(thread_id)).values.get("messages", []))

    def _turn(self, thread_id: str, before: int) -> ChatTurn:
        """The newest AI reply of this turn, and who the graph waits for."""
        messages = self.runtime.graph.get_state(self._config(thread_id)).values.get("messages", [])
        new_replies = [m for m in messages[before:] if isinstance(m, AIMessage)]
        question = self._pending_question(thread_id)
        return ChatTurn(
            thread_id=thread_id,
            reply=str(new_replies[-1].content) if new_replies else None,
            waiting_for=question.get("type") if question else None,
            question=question,
        )

    def _run(self, graph_input: Any, thread_id: str, viewer: User) -> ChatTurn:
        before = self._message_count(thread_id)
        self.runtime.graph.invoke(
            graph_input, self._config(thread_id), context=self._context(thread_id, viewer)
        )
        return self._turn(thread_id, before)
