"""Long-lived pieces of the support graph, created once when the API starts."""

from dataclasses import dataclass

from app.agent.refund.context import SupportLLM
from app.agent.refund.graph import RefundGraph


@dataclass(frozen=True)
class AgentRuntime:
    graph: RefundGraph  # compiled once, with the app's checkpointer
    llm: SupportLLM  # one client, so HTTP connections to the LLM are reused
