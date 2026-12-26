"""Run the evaluation cases against the real LLM. Each case gets a fresh in-memory database.

Run from backend/ (needs GROQ_API_KEY):

    uv run python -m scripts.run_evals                       # all cases
    uv run python -m scripts.run_evals --case return-small-en
    uv run python -m scripts.run_evals --delay 2             # seconds between cases

Writes what the agent did in every case to evals/results/<time>-raw.json.
Scoring is a separate step (evals/score.py), so changing a rule never costs LLM calls.
"""

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent.refund.context import GraphContext, SupportLLM
from app.agent.refund.graph import build_graph
from app.agent.refund.llm import GroqSupportLLM
from app.config import get_settings
from app.database import Base
from app.logging_config import setup_logging
from app.models import Order, Refund, ReturnRequest, User
from app.repositories.order_repository import OrderRepository
from app.seed import ADMIN_EMAIL, SAMPLE_ORDERS
from app.services.order_service import OrderService
from app.tracing import configure_tracing
from evals.schema import Case, load_cases
from evals.score import report, score_case

EVALS_DIR = Path(__file__).resolve().parent.parent / "evals"
RESULTS_DIR = EVALS_DIR / "results"


@dataclass
class Observation:
    """What the agent did in one case, read from the final state and the database."""

    case_id: str
    kind: str | None = None
    order_id: str | None = None
    paused_at: str | None = None  # node waiting in interrupt(), if the graph paused
    order_found: bool = False
    eligible: bool | None = None
    approval_status: str | None = None
    cancel_confirmed: bool | None = None
    cancel_result: str | None = None
    order_status: str | None = None  # in the database after the case
    refunds: int = 0
    return_requests: int = 0
    reply: str = ""
    seconds: float = 0.0
    error: str | None = None


def fresh_db() -> Session:
    """A new in-memory database with the seed users and orders. Nothing is shared between cases."""
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    roles = {ADMIN_EMAIL: "admin"} | {o["customer_email"]: "customer" for o in SAMPLE_ORDERS}
    for email, role in roles.items():
        db.add(User(email=email, hashed_password="not-used-in-evals", role=role))
    db.commit()
    user_ids = {user.email: user.id for user in db.scalars(select(User))}
    for data in SAMPLE_ORDERS:
        db.add(Order(**data, user_id=user_ids[data["customer_email"]]))
    db.commit()
    return db


def run_case(case: Case, llm: SupportLLM) -> Observation:
    """Play every turn of the case, then record what happened. Never raises."""
    observation = Observation(case_id=case.id)
    db = fresh_db()
    started = time.perf_counter()
    try:
        customer = db.scalar(select(User).where(User.email == case.customer))
        if customer is None:
            raise ValueError(f"unknown customer in case {case.id}")
        settings = get_settings()
        thread_id = f"eval-{case.id}"
        context = GraphContext(
            service=OrderService(OrderRepository(db), window_days=settings.return_window_days),
            viewer=customer,
            llm=llm,
            thread_id=thread_id,
            refund_ceiling_eur=settings.auto_approve_refund_ceiling_eur,
        )
        graph = build_graph(InMemorySaver())
        config: RunnableConfig = {
            "configurable": {"thread_id": thread_id},
            "run_name": "support-graph",
            "tags": ["eval"],
            "metadata": {"case_id": case.id, "thread_id": thread_id},
        }
        for turn in case.turns:
            if turn.say is not None:
                graph.invoke({"messages": [HumanMessage(turn.say)]}, config, context=context)
            else:
                graph.invoke(Command(resume={"confirmed": turn.confirm}), config, context=context)

        snap = graph.get_state(config)
        values = snap.values
        observation.kind = values.get("intent_kind")
        observation.order_id = values.get("order_id")
        observation.paused_at = snap.next[0] if snap.next else None
        observation.order_found = bool(values.get("order"))
        observation.eligible = (values.get("eligibility") or {}).get("eligible")
        observation.approval_status = values.get("approval_status")
        observation.cancel_confirmed = values.get("cancel_confirmed")
        observation.cancel_result = values.get("cancel_result")
        if observation.order_id:
            order = db.get(Order, observation.order_id)
            observation.order_status = order.status if order else None
        observation.refunds = db.scalar(select(func.count()).select_from(Refund)) or 0
        observation.return_requests = (
            db.scalar(select(func.count()).select_from(ReturnRequest)) or 0
        )
        replies = [m for m in values.get("messages", []) if isinstance(m, AIMessage)]
        observation.reply = str(replies[-1].content) if replies else ""
    except Exception as error:  # one broken case must not stop the whole run
        observation.error = f"{type(error).__name__}: {error}"
    finally:
        observation.seconds = round(time.perf_counter() - started, 2)
        db.close()
    return observation


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the evaluation cases with the real LLM.")
    parser.add_argument("--case", help="run only the case with this id")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds between cases")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    settings = get_settings()
    setup_logging("WARNING")  # keep the output readable; traces have the details
    configure_tracing(settings)
    if not settings.groq_api_key.get_secret_value():
        sys.exit("GROQ_API_KEY is not set: evaluations need the real LLM.")

    cases = load_cases(EVALS_DIR / "cases.yaml")
    if args.case:
        cases = [case for case in cases if case.id == args.case]
        if not cases:
            sys.exit(f"No case with id {args.case}.")

    llm = GroqSupportLLM()
    observations = []
    for number, case in enumerate(cases, start=1):
        observation = run_case(case, llm)
        status = "ERROR" if observation.error else "done"
        print(f"[{number:>2}/{len(cases)}] {case.id:<28} {status:<5} {observation.seconds:>5.1f}s")
        observations.append(observation)
        if args.delay and number < len(cases):
            time.sleep(args.delay)

    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-raw.json"
    path.write_text(json.dumps([asdict(o) for o in observations], indent=2, ensure_ascii=False))
    print(f"Saved {len(observations)} observations to {path.relative_to(EVALS_DIR.parent)}")
    print(
        report([score_case(case, asdict(o)) for case, o in zip(cases, observations, strict=True)])
    )


if __name__ == "__main__":
    main()
