"""Refund graph demo: the customer turn and the admin decision run as two processes.

Run from backend/:

    uv run python -m scripts.refund_demo start --email liisa@example.fi --thread demo-1 \
        --text "I want to return order FI-10236"
    uv run python -m scripts.refund_demo resume --thread demo-1 \
        --admin-email admin@example.fi --approve
    uv run python -m scripts.refund_demo confirm --thread c-1 --yes
"""

import argparse
import sys

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.refund.checkpointer import open_checkpointer
from app.agent.refund.context import GraphContext
from app.agent.refund.graph import RefundGraph, build_graph
from app.agent.refund.llm import GroqSupportLLM
from app.config import get_settings
from app.database import SessionLocal
from app.logging_config import setup_logging
from app.models import Order, ReturnRequest, User
from app.repositories.order_repository import OrderRepository
from app.services.order_service import OrderService
from app.tracing import configure_tracing


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Refund graph demo: pause in one process, resume in another."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    start = sub.add_parser("start", help="Send one customer message.")
    start.add_argument("--email", required=True)
    start.add_argument("--thread", required=True)
    start.add_argument("--text", required=True)

    resume = sub.add_parser("resume", help="Admin decides, then the graph continues.")
    confirm = sub.add_parser("confirm", help="The customer answers yes/no to cancelling.")
    confirm.add_argument("--thread", required=True)
    answer = confirm.add_mutually_exclusive_group(required=True)
    answer.add_argument("--yes", action="store_true")
    answer.add_argument("--no", action="store_true")
    resume.add_argument("--thread", required=True)
    resume.add_argument("--admin-email", required=True)
    decision = resume.add_mutually_exclusive_group(required=True)
    decision.add_argument("--approve", action="store_true")
    decision.add_argument("--reject", action="store_true")
    return parser.parse_args()


def find_user(db: Session, email: str) -> User:
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None:
        sys.exit("No user with that email.")
    return user


def make_context(db: Session, viewer: User, thread_id: str) -> GraphContext:
    settings = get_settings()
    return GraphContext(
        service=OrderService(OrderRepository(db), window_days=settings.return_window_days),
        viewer=viewer,
        llm=GroqSupportLLM(),
        thread_id=thread_id,
        refund_ceiling_eur=settings.auto_approve_refund_ceiling_eur,
    )


def run_start(
    db: Session, graph: RefundGraph, config: RunnableConfig, args: argparse.Namespace
) -> None:
    """Run the first customer message, then pause for admin decision."""
    viewer = find_user(db, args.email)
    graph.invoke(
        {"messages": [HumanMessage(args.text)]},
        config,
        context=make_context(db, viewer, args.thread),
    )
    snap = graph.get_state(config)
    if snap.next:
        print("Paused for admin approval:", snap.interrupts[0].value)
    else:
        print("Agent:", snap.values["messages"][-1].content)


def pending_question(graph: RefundGraph, config: RunnableConfig) -> dict:
    """The interrupt payload the thread is waiting on, or exit if it is not paused."""
    snap = graph.get_state(config)
    if not snap.next:
        sys.exit("Nothing to resume for this thread.")
    question: dict = snap.interrupts[0].value
    return question


def run_resume(
    db: Session, graph: RefundGraph, config: RunnableConfig, args: argparse.Namespace
) -> None:
    """Run the admin decision, then resume the graph."""
    question = pending_question(graph, config)
    if question["type"] != "admin_approval":
        sys.exit("This thread waits for the customer: use the confirm command.")
    request_id = question["return_request_id"]
    request = db.get(ReturnRequest, request_id)
    assert request is not None, "the graph stored this id, so the row exists"
    order = db.get(Order, request.order_id)
    assert order is not None and order.user_id is not None
    owner = db.get(User, order.user_id)
    assert owner is not None
    admin = find_user(db, args.admin_email)

    ctx = make_context(db, owner, args.thread)
    ctx.service.decide_return_request(request_id, admin, approved=args.approve)
    result = graph.invoke(Command(resume={"approved": args.approve}), config, context=ctx)
    print("Agent:", result["messages"][-1].content)


def run_confirm(
    db: Session, graph: RefundGraph, config: RunnableConfig, args: argparse.Namespace
) -> None:
    """The customer answers the cancel question, then the graph continues."""
    question = pending_question(graph, config)
    if question["type"] != "customer_confirmation":
        sys.exit("This thread waits for an admin: use the resume command.")

    order = db.get(Order, question["order_id"])
    assert order is not None and order.user_id is not None
    owner = db.get(User, order.user_id)
    assert owner is not None

    ctx = make_context(db, owner, args.thread)
    result = graph.invoke(Command(resume={"confirmed": args.yes}), config, context=ctx)
    print("Agent:", result["messages"][-1].content)


def main() -> None:
    args = parse_args()
    settings = get_settings()
    setup_logging(settings.log_level)
    configure_tracing(settings)
    config: RunnableConfig = {
        "configurable": {"thread_id": args.thread},
        "run_name": "support-graph",
        "tags": ["demo", args.command, settings.app_env],
        "metadata": {"thread_id": args.thread},
    }
    with SessionLocal() as db, open_checkpointer() as saver:
        graph = build_graph(saver)
        if args.command == "start":
            run_start(db, graph, config, args)
        elif args.command == "resume":
            run_resume(db, graph, config, args)
        else:
            run_confirm(db, graph, config, args)


if __name__ == "__main__":
    main()
