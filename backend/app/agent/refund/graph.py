"""The refund graph (see docs for the diagram)."""

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore

from app.agent.refund import nodes
from app.agent.refund.context import GraphContext
from app.agent.refund.state import AgentState

RefundGraph = CompiledStateGraph[AgentState, GraphContext, AgentState, AgentState]


def build_graph(
    checkpointer: BaseCheckpointSaver | None = None,
    store: BaseStore | None = None,
) -> RefundGraph:
    graph = StateGraph(AgentState, context_schema=GraphContext)

    graph.add_node("extract_intent", nodes.extract_intent)
    graph.add_node("lookup_order", nodes.lookup_order)
    graph.add_node("check_eligibility", nodes.check_eligibility)
    graph.add_node("approval_gate", nodes.approval_gate)
    graph.add_node("escalate_for_approval", nodes.escalate_for_approval)
    graph.add_node("acknowledge", nodes.respond)  # tells the customer before the pause
    graph.add_node("wait_for_decision", nodes.wait_for_decision)
    graph.add_node("finalize", nodes.finalize)
    graph.add_node("respond", nodes.respond)
    graph.add_node("confirm_cancel", nodes.confirm_cancel)
    graph.add_node("apply_cancellation", nodes.apply_cancellation)

    graph.add_edge(START, "extract_intent")
    graph.add_conditional_edges("extract_intent", nodes.route_after_extract)
    graph.add_conditional_edges("lookup_order", nodes.route_after_lookup)
    graph.add_conditional_edges("check_eligibility", nodes.route_after_eligibility)
    graph.add_conditional_edges("approval_gate", nodes.route_after_approval_gate)
    graph.add_edge("escalate_for_approval", "acknowledge")
    graph.add_edge("acknowledge", "wait_for_decision")
    graph.add_edge("wait_for_decision", "finalize")
    graph.add_edge("confirm_cancel", "apply_cancellation")
    graph.add_edge("apply_cancellation", "respond")
    graph.add_edge("finalize", "respond")
    graph.add_edge("respond", END)
    return graph.compile(checkpointer=checkpointer, store=store)
