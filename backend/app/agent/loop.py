"""A tool-calling agent loop written by hand (no LangChain / LangGraph).

The LLM only decides WHICH tool to call and writes the reply. The tools run in our code,
with the viewer taken from the server-side session (ToolContext), never from the LLM.
"""

import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from groq import Groq
from groq.types.chat import ChatCompletionAssistantMessageParam, ChatCompletionMessageParam
from pydantic import ValidationError

from app.agent.tools import TOOL_SCHEMAS, TOOLS, Tool, ToolArgs, ToolContext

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


@dataclass(frozen=True)
class PendingAction:
    """A write tool call waiting for the customer's yes/no."""

    tool_name: str
    arguments_json: str  # validated arguments, re-serialized by Pydantic
    call_id: str  # the tool_call_id the answer must carry
    summary: str  # written by our code from the validated arguments, not by the LLM


AgentReply = str | PendingAction
DECLINED = {"error": "The customer did not confirm the change, so nothing was changed."}
ONE_AT_A_TIME = {"error": "Only one change can be confirmed at a time. Ask again afterwards."}


def parse_args(tool: Tool, arguments_json: str) -> ToolArgs | dict[str, Any]:
    """Validated arguments, or an {"error": ...} dict the LLM can read."""
    try:
        return tool.args_model.model_validate_json(arguments_json or "{}")
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'arguments'}: {err['msg']}"
            for err in exc.errors()
        )
        return {"error": f"Invalid arguments for {tool.name}: {problems}"}


def run_tool(ctx: ToolContext, name: str, arguments_json: str) -> dict[str, Any]:
    """Run one tool requested by the LLM. Never raises: every problem becomes {"error": ...}."""
    # 1. Only tools from the allowlist.
    tool = TOOLS.get(name)
    if tool is None:
        return {"error": f"Unknown tool: {name[:50]}. Available tools: {sorted(TOOLS)}"}

    args = parse_args(tool, arguments_json)
    if isinstance(args, dict):
        return args  # validation error

    try:
        return tool.func(ctx, args)
    except Exception:
        logger.exception("Tool %s failed", name)
        return {"error": "The tool failed. Please try again later."}


def run_agent(
    client: Groq,
    model: str,
    ctx: ToolContext,
    messages: list[ChatCompletionMessageParam],
    max_iterations: int = MAX_ITERATIONS,
) -> AgentReply:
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

        # (3) Run the requested tools. Write tools pause the loop for the customer's yes/no.
        pending: PendingAction | None = None
        for call in message.tool_calls:
            tool = TOOLS.get(call.function.name)
            result: dict[str, Any]
            if tool is not None and tool.confirm_text is not None:
                if pending is not None:
                    result = ONE_AT_A_TIME
                else:
                    args = parse_args(tool, call.function.arguments)
                    if isinstance(args, dict):
                        result = args  # invalid arguments: tell the model, do not ask the customer
                    else:
                        pending = PendingAction(
                            tool_name=tool.name,
                            arguments_json=args.model_dump_json(),
                            call_id=call.id,
                            summary=tool.confirm_text(args),
                        )
                        continue  # its tool message is added after the customer answers
            else:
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

        if pending is not None:
            logger.info("agent paused for confirmation tool=%s", pending.tool_name)
            return pending

    # (4) Safety net: never loop forever.
    logger.warning(
        "Agent gave up after %s iterations total_tokens=%s", max_iterations, total_tokens
    )
    return GIVE_UP_REPLY


def resume_agent(
    client: Groq,
    model: str,
    ctx: ToolContext,
    messages: list[ChatCompletionMessageParam],
    pending: PendingAction,
    approved: bool,
    max_iterations: int = MAX_ITERATIONS,
) -> AgentReply:
    """Continue after the customer answered yes/no to a PendingAction."""
    result = run_tool(ctx, pending.tool_name, pending.arguments_json) if approved else DECLINED
    logger.info("agent resumed tool=%s approved=%s", pending.tool_name, approved)
    messages.append(
        {
            "role": "tool",
            "tool_call_id": pending.call_id,
            "content": json.dumps(result, default=str),
        }
    )
    return run_agent(client, model, ctx, messages, max_iterations)
