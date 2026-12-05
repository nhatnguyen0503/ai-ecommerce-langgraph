"""Scratch: ask the agent one question as a seeded customer. Run from backend/:

uv run python -m scripts.try_agent "Where is my order FI-10234?"
"""

import sys

from groq.types.chat import ChatCompletionMessageParam
from sqlalchemy import select

from app.agent.llm import make_client
from app.agent.loop import SYSTEM_PROMPT, PendingAction, run_agent
from app.agent.tools import ToolContext
from app.config import get_settings
from app.database import SessionLocal
from app.models import User
from app.repositories.order_repository import OrderRepository
from app.services.order_service import OrderService

VIEWER_EMAIL = "aino@example.fi"  # seeded customer who owns FI-10234


def main() -> None:
    question = sys.argv[1] if len(sys.argv) > 1 else "Can I still return order FI-10234?"
    settings = get_settings()
    with SessionLocal() as db:
        viewer = db.scalar(select(User).where(User.email == VIEWER_EMAIL))
        assert viewer is not None, "Start the app once so the seed creates the demo users"
        service = OrderService(OrderRepository(db), settings.return_window_days)
        ctx = ToolContext(service=service, viewer=viewer)

        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ]
        answer = run_agent(make_client(), settings.groq_model, ctx, messages)

    for m in messages[1:]:  # skip the long system prompt
        print(m)
        print("-" * 60)
    if isinstance(answer, PendingAction):
        print("NEEDS CONFIRMATION:", answer.summary, "(use scripts.chat to confirm)")
    else:
        print("ANSWER:", answer)


if __name__ == "__main__":
    main()
