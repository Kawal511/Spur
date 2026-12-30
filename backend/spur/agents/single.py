"""One agent investigates a case alone, code and a second model check it, and a person decides."""

import logging

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import ValidationError

from spur.agents import prompts
from spur.agents.base import MAX_EXTRA_CALLS, MAX_TOKENS, CaseAgent, RunState
from spur.llm.types import BadReply, ModelRefused, ToolRequest

logger = logging.getLogger("spur.agent")
AGENT = "investigator"
MAX_STEPS = 4


class SingleAgent(CaseAgent):
    def build(self, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
        graph = StateGraph(RunState)
        graph.add_node("prepare", self.prepare)
        graph.add_node("investigate", self.investigate)
        graph.add_node("use_tools", self.use_tools)
        graph.add_node("verify", self.verify)
        graph.add_node("report", self.report)
        graph.add_node("wait_for_analyst", self.wait_for_analyst)
        graph.add_node("record_decision", self.record_decision)
        graph.add_edge(START, "prepare")
        graph.add_edge("prepare", "investigate")
        graph.add_conditional_edges(
            "investigate",
            lambda state: "use_tools" if state["requested"] else "verify",
            ["use_tools", "verify"],
        )
        graph.add_edge("use_tools", "investigate")
        graph.add_edge("verify", "report")
        graph.add_edge("report", "wait_for_analyst")
        graph.add_edge("wait_for_analyst", "record_decision")
        graph.add_edge("record_decision", END)
        return graph.compile(checkpointer=checkpointer)

    def investigate(self, state: RunState) -> RunState:
        """Let the agent choose tools or finish. On its last turn it can only finish."""
        ledger = self.ledger(state)
        step = state["steps"] + 1
        room = MAX_EXTRA_CALLS + state["routine"] - len(ledger)
        used_up = room <= 0 or state.get("tokens", 0) >= MAX_TOKENS
        must_submit = step >= MAX_STEPS or used_up
        tools = [prompts.SUBMIT]
        if not must_submit:
            tools = [*self.toolbox(state).definitions(), prompts.SUBMIT]
        request = self.request(
            AGENT, prompts.INVESTIGATE, tools,
            {
                "steps_left": MAX_STEPS - step, "must_submit": must_submit,
                "problems": state["refused"],
            },
            ledger,
        )  # fmt: skip
        notices = []
        try:
            reply = self.client.ask(request, state["run_id"])  # type: ignore[arg-type]
        except (BadReply, ModelRefused) as problem:
            if step == 1:
                raise
            logger.warning("Run %s stopped early: %s", state["run_id"], problem)
            return {
                "steps": step, "requested": [],
                "notices": ["The investigation stopped early: the AI model gave no usable answer."],
            }  # fmt: skip
        tokens = reply.input_tokens + reply.output_tokens
        update: RunState = {"steps": step, "tokens": tokens, "requested": [], "refused": []}
        finals = [call for call in reply.tool_calls if call.name == "submit_findings"]
        searches = [call for call in reply.tool_calls if call.name != "submit_findings"]
        if searches and not must_submit:
            return update | {"requested": [call.model_dump() for call in searches[:room]]}
        try:
            submitted = prompts.SubmitFindings.model_validate(finals[0].arguments)
        except (IndexError, ValidationError) as error:
            if must_submit:
                notices.append("The agent did not submit usable findings.")
                return update | {"notices": notices}
            why = "Call submit_findings with valid findings."
            if isinstance(error, ValidationError):
                first = error.errors()[0]
                why = f"submit_findings was wrong at {first['loc']}: {first['msg']}"
            fix = [{"name": "", "arguments": {"problem": why}}]
            return update | {"requested": fix}
        if used_up:
            notices.append("The agent reached its limit, so it may have missed something.")
        drafts = [{"agent": AGENT, "draft": draft.model_dump()} for draft in submitted.findings]
        return update | {"drafts": drafts, "notices": notices}

    def use_tools(self, state: RunState) -> RunState:
        calls = [ToolRequest.model_validate(item) for item in state["requested"]]
        problems = [call.arguments["problem"] for call in calls if not call.name]
        wanted = [(call.name, call.arguments) for call in calls if call.name]
        added, refused = self.run_requested(state, wanted, AGENT)
        return {
            "ledger": [entry.model_dump() for entry in added], "refused": problems + refused,
            "requested": [],
        }  # fmt: skip

    def report(self, state: RunState) -> RunState:
        """Write the draft from checked findings only."""
        if not self.confirmed(state):
            return self.finish(state, self.nothing_found())
        highest = self.highest_score(self.toolbox(state))
        verdict, tokens = self.write(
            state, "report writer", prompts.REPORT, prompts.WriteReport, prompts.WRITE, highest
        )
        return self.finish(state, verdict, tokens)
