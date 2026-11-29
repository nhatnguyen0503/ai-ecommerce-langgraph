"""A tool-calling agent loop written by hand (no LangChain / LangGraph).

The LLM only decides WHICH tool to call and writes the reply. The tools run in our code,
with the viewer taken from the server-side session (ToolContext), never from the LLM.
"""

import inspect
import json
import logging
import time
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
    """Run one tool requested by the LLM. Never raises: every problem becomes {"error": ...}."""
    # 1. Only tools from the allowlist.
    func = TOOLS.get(name)
    if func is None:
        return {"error": f"Unknown tool: {name[:50]}. Available tools: {sorted(TOOLS)}"}

    # 2. Argument must be a JSON object. Some models send "" for "no argument".
    try:
        args = json.loads(arguments_json or "{}")
    except json.JSONDecodeError:
        return {"error": "Tool arguments are not valid JSON."}
    if not isinstance(args, dict):
        return {"error": "Tool arguments must be a JSON object."}

    # 3. Names must match the function signature (no missing or extra argument).
    try:
        inspect.signature(func).bind(ctx, **args)
    except TypeError:
        return {"error": f"Wrong arguments for {name}. Check the tool schema."}

    # 4. Run it. A bug or bad value inside the tool must not crash the conversation
    try:
        return func(ctx, **args)
    except Exception:
        logger.exception("Tool %s failed", name)
        return {"error": "The tool failed. Please try again later."}


def run_agent(
    client: Groq,
    model: str,
    ctx: ToolContext,
    messages: list[ChatCompletionMessageParam],
    max_iterations: int = MAX_ITERATIONS,
) -> str:
    """Run the loop until the model answers without tool calls. Appends to `messages`."""
    total_tokens = 0
    for iteration in range(1, max_iterations + 1):
        started = time.perf_counter()
        response = client.chat.completions.create(
            model=model, messages=messages, tools=TOOL_SCHEMAS, tool_choice="auto", temperature=0.2
        )
        llm_ms = (time.perf_counter() - started) * 1000
        usage = response.usage
        tokens = usage.total_tokens if usage else 0
        total_tokens += tokens
        message = response.choices[0].message
        logger.info(
            "agent llm iteration=%s duration_ms=%.0f tokens=%s tool_call=%s",
            iteration,
            llm_ms,
            tokens,
            len(message.tool_calls or []),
        )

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
            logger.info("agent done iterations=%s total_tokens=%s", iteration, total_tokens)
            return message.content or ""

        # (3) Run every requested tool and send each result back with the matching id.
        for call in message.tool_calls:
            started = time.perf_counter()
            result = run_tool(ctx, call.function.name, call.function.arguments)
            logger.info(
                "agent tool name=%s duration_ms=%.0f ok=%s",
                call.function.name,
                (time.perf_counter() - started) * 1000,
                "error" not in result,
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result, default=str),
                }
            )

    # (4) Safety net: never loop forever.
    logger.warning(
        "Agent gave up after %s iterations total_tokens=%s", max_iterations, total_tokens
    )
    return GIVE_UP_REPLY
