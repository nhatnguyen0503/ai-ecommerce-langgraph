"""Interactive multi-turn chat with the hand-written agent. Run from backend/:

    uv run python -m scripts.chat                          # as aino@example.fi
    uv run python -m scripts.chat --email liisa@example.fi

Commands: /reset (forget the conversation), /history (show messages), /quit
"""

import argparse

from groq.types.chat import ChatCompletionMessageParam
from sqlalchemy import select

from app.agent.llm import make_client
from app.agent.loop import SYSTEM_PROMPT, PendingAction, resume_agent, run_agent
from app.agent.tools import ToolContext
from app.config import get_settings
from app.database import SessionLocal
from app.logging_config import setup_logging
from app.models import User
from app.repositories.order_repository import OrderRepository
from app.services.order_service import OrderService


def new_conversation() -> list[ChatCompletionMessageParam]:
    return [{"role": "system", "content": SYSTEM_PROMPT}]


def print_history(messages: list[ChatCompletionMessageParam]) -> None:
    for i, m in enumerate(messages[1:], start=1):  # skip the system prompt
        print(f"  {i:>2}. {m['role']:<9} {str(m.get('content') or m.get('tool_calls'))[:100]}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with the support agent.")
    parser.add_argument("--email", default="aino@example.fi", help="seeded customer to chat as")
    args = parser.parse_args()

    settings = get_settings()
    setup_logging(settings.log_level)
    client = make_client()

    with SessionLocal() as db:
        viewer = db.scalar(select(User).where(User.email == args.email))
        if viewer is None:
            print(f"No user {args.email}. Start the app once so the seed creates demo users.")
            return
        ctx = ToolContext(
            service=OrderService(OrderRepository(db), settings.return_window_days),
            viewer=viewer,
        )
        messages = new_conversation()
        print(f"Chatting as user id={viewer.id}. Commands: /reset /history /quit")

        while True:
            try:
                text = input("\nyou> ").strip()
            except (EOFError, KeyboardInterrupt):  # Ctrl+D / Ctrl+C
                print()
                break
            if not text:
                continue
            if text == "/quit":
                break
            if text == "/reset":
                messages = new_conversation()
                print("Conversation clear!")
            if text == "/history":
                print_history(messages)
                continue

            messages.append({"role": "user", "content": text})
            reply = run_agent(client, settings.groq_model, ctx, messages)
            while isinstance(reply, PendingAction):
                print(f"agent wants to: {reply.summary}")
                approved = input("Confirm? (y/n) ").strip().lower() in {"y", "yes"}
                reply = resume_agent(client, settings.groq_model, ctx, messages, reply, approved)
            print(f"agent> {reply}")
            print(f" [{len(messages)} messages in history]")


if __name__ == "__main__":
    main()
