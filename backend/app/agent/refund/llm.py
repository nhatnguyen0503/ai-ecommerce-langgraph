"""Groq implementation of SupportLLM (the graph only knows the Protocol)."""

from langchain_core.messages import AnyMessage, SystemMessage
from langchain_groq import ChatGroq

from app.agent.refund.context import Intent
from app.config import get_settings

EXTRACT_PROMPT = (
    "You read a customer-support chat for a Finnish web shop and classify the latest request.\n"
    "Order codes look like FI-10234.\n"
    "kind is exactly one of:\n"
    "- order_status: where the order is, when it arrives, its status, total or details\n"
    "- return: send an item back or get a refund after delivery\n"
    "- cancel: cancel an order that has not arrived yet\n"
    "- product_question: sizes, stock, product details\n"
    "- other: greetings, thanks, anything unclear\n"
    "If unsure, use other.\n"
    "preferred_language: set it ONLY when the customer explicitly asks to be answered in a "
    "language from now on (e.g. 'please always reply in Finnish'). Otherwise null.\n"
    "forget_preferences: true only when the customer asks to forget their preferences."
)

REPLY_PROMPT = (
    "You are a friendly, concise support agent. Write ONE short reply (2-4 sentences) "
    "using only the FACTS below. Do not invent policies, amounts or dates. "
    "All amounts are in EUR (write e.g. 29.70 EUR, never $). "
    "Reply in the customer's language.\n\nFACTS:\n"
)


class GroqSupportLLM:
    def __init__(self) -> None:
        settings = get_settings()
        self._chat = ChatGroq(
            model_name=settings.groq_model,  # field name; "model" is only an alias
            api_key=settings.groq_api_key,
            temperature=0,
        )

    def extract_intent(self, messages: list[AnyMessage]) -> Intent:
        structured = self._chat.with_structured_output(Intent)
        result = structured.invoke([SystemMessage(EXTRACT_PROMPT), *messages])
        if isinstance(result, Intent):
            return result
        return Intent()  # no order id, no return

    def write_reply(self, messages: list[AnyMessage], facts: str) -> str:
        result = self._chat.invoke([SystemMessage(REPLY_PROMPT + facts), *messages])
        content = result.content
        return content if isinstance(content, str) else str(content)
