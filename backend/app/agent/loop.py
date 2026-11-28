"""A tool-calling agent loop written by hand (no LangChain / LangGraph).

The LLM only decides WHICH tool to call and writes the reply. The tools run in our code,
with the viewer taken from the server-side session (ToolContext), never from the LLM.
"""

import json
import logging
from typing import Any

from groq import Groq
from groq.types.chat import ChatCompletionAssistantMessageParam, ChatCompletionMessageParam

from app.agent.tools import TOOL_SCHEMAS, TOOLS, ToolContext

logger = logging.getLogger(__name__)

MAX_ITERATIONS = 5
GIVE_UP_REPLY = "Sorry, I could not finish that request. Please try again or contact support."

SYSTEM_PROMPT = (
    "You are the customer support assistant of a Finnish web shop. "
    "Use the tools to look up orders, return eligibility and stock; never guess order data. "
    "Return decisions come from the check_return_eligibility tool, not from you. "
    "If a tool returns an error, explain it to the customer in plain words. "
    "Answer briefly. Always reply in the same language as the customer's latest message. "
)


def run_tool(ctx: ToolContext, name: str, arguments_json: str) -> dict[str, Any]:
    """Run one tool requested by the LLM. (20.4 makes this robust against bad input.)"""
    func = TOOLS[name]
    args = json.loads(arguments_json)
    return func(ctx, **args)


def run_agent(
    client: Groq,
    model: str,
    ctx: ToolContext,
    messages: list[ChatCompletionMessageParam],
    max_iterations: int = MAX_ITERATIONS,
) -> str:
    """Run the loop until the model answers without tool calls. Appends to `messages`."""
    for iteration in range(1, max_iterations + 1):
        response = client.chat.completions.create(
            model=model, messages=messages, tools=TOOL_SCHEMAS, tool_choice="auto", temperature=0.2
        )
        message = response.choices[0].message

        # (1) Keep the model's turn in the history, tool calls included.
        assistant: ChatCompletionAssistantMessageParam = {
            "role": "assistant",
            "content": message.content or "",
        }
        if message.tool_calls:
            assistant["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.function.name, "arguments": call.function.arguments},
                }
                for call in message.tool_calls
            ]
        messages.append(assistant)

        # (2) No tool calls: the model has written its answer.
        if not message.tool_calls:
            return message.content or ""

        # (3) Run every requested tool and send each result back with the matching id.
        for call in message.tool_calls:
            logger.info("iteration=%s tool=%s", iteration, call.function.name)
            result = run_tool(ctx, call.function.name, call.function.arguments)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result, default=str),
                }
            )

    # (4) Safety net: never loop forever.
    logger.warning("Agent gave up after %s iterations", max_iterations)
    return GIVE_UP_REPLY
