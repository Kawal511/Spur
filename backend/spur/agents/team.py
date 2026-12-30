"""A team investigates a case: a planner, three specialists at once, a defence and a judge.

Only code runs tools and numbers the evidence, so agents that work at the same time cannot collide.
"""

import logging
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send

from spur.agents import prompts
from spur.agents.base import MAX_EXTRA_CALLS, MAX_TOKENS, CaseAgent, RunState
from spur.verification.claims import ClaimChecker, Draft

logger = logging.getLogger("spur.agent")
SECOND_ROUND_TOKENS = 15_000
OVERVIEW = "case_overview"
READS: dict[str, set[str]] = {
    "money trail": {OVERVIEW, "money_trail", "find_relays", "find_patterns", "list_payments"},
    "behaviour": {OVERVIEW, "account_history", "money_trail", "list_payments"},
    "customer": {OVERVIEW, "customer_profile", "check_watchlist", "find_patterns"},
}
STANDARD_TASKS = {
    "money trail": "Where did the alerted money come from, and where did it go next?",
    "behaviour": "Is the alerted activity normal for these accounts?",
    "customer": "Does the activity fit the owners, and how are the accounts connected?",
}


class TeamState(RunState, total=False):
    tasks: list[dict[str, str]]


class SpecialistInput(RunState, total=False):
    specialist: str
    question: str


class TeamAgent(CaseAgent):
    def build(self, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
        graph = StateGraph(TeamState)
        graph.add_node("prepare", self.prepare)
        graph.add_node("plan", self.plan)
        graph.add_node("specialist", self.specialist)
        graph.add_node("defend", self.defend)
        graph.add_node("verify", self.verify)
        graph.add_node("judge", self.judge)
        graph.add_node("report", self.report)
        graph.add_node("wait_for_analyst", self.wait_for_analyst)
        graph.add_node("record_decision", self.record_decision)
        graph.add_edge(START, "prepare")
        graph.add_edge("prepare", "plan")
        graph.add_conditional_edges("plan", self.hand_out, ["specialist"])
        graph.add_edge("specialist", "defend")
        graph.add_edge("defend", "verify")
        graph.add_edge("verify", "judge")
        graph.add_conditional_edges(
            "judge",
            lambda state: "plan" if self.look_again(state) else "report",
            ["plan", "report"],
        )
        graph.add_edge("report", "wait_for_analyst")
        graph.add_edge("wait_for_analyst", "record_decision")
        graph.add_edge("record_decision", END)
        return graph.compile(checkpointer=checkpointer)

    def plan(self, state: TeamState) -> TeamState:
        """Choose the questions and extra tool calls, then run those calls in code."""
        round_number = state["steps"] + 1
        ledger = self.ledger(state)
        calls_left = MAX_EXTRA_CALLS + state["routine"] - len(ledger)
        verdict = state.get("verdict") or {}
        document = {
            "calls_left": calls_left,
            "open_question": verdict.get("open_question", ""),
            "already_found": [finding["claim"] for finding in self.confirmed(state)],
        }
        request = self.request("planner", prompts.PLAN, [prompts.PLAN_FORM], document, ledger)
        plan, tokens = self.fill(state, request, prompts.Plan)
        if plan is None and round_number == 1 and not tokens:
            raise RuntimeError("No AI model could be used for the plan")
        tasks = {task.specialist: task.question for task in plan.tasks} if plan else STANDARD_TASKS
        wanted = [tool_inputs(order) for order in plan.tool_calls[:calls_left]] if plan else []
        added, refused = self.run_requested(state, wanted, "planner")
        if refused:
            logger.info("Run %s: %s", state["run_id"], "; ".join(refused))
        self.tell(
            state, f"plan-{round_number}",
            f"Planned the work for {len(tasks)} specialists"
            if round_number == 1
            else "Took a second look at the open question",
            questions=tasks,
        )  # fmt: skip
        return {
            "ledger": [entry.model_dump() for entry in added], "steps": round_number,
            "tokens": tokens, "tasks": [{"specialist": s, "question": q} for s, q in tasks.items()],
        }  # fmt: skip

    def hand_out(self, state: TeamState) -> list[Send]:
        """Give each specialist only the evidence for its job. They all run at the same time."""
        sends = []
        for task in state["tasks"]:
            reads = READS[task["specialist"]]
            part = {
                "run_id": state["run_id"],
                "case_id": state["case_id"],
                "steps": state["steps"],
                "ledger": [entry for entry in state["ledger"] if entry["tool"] in reads],
            }
            sends.append(Send("specialist", part | task))
        return sends

    def specialist(self, state: SpecialistInput) -> RunState:
        name = state["specialist"]
        document = {"job": prompts.SPECIALIST_JOBS[name], "question": state["question"]}
        request = self.request(
            f"{name} specialist", prompts.SPECIALIST, [prompts.FEW], document, self.ledger(state)
        )
        answer, tokens = self.fill(state, request, prompts.FewFindings)
        if answer is None:
            notice = f"The {name} specialist gave no usable answer, so that part may be missing."
            return {"notices": [notice], "tokens": tokens}
        count = len(answer.findings)
        self.tell(
            state, f"{name}-{state['steps']}",
            f"The {name} specialist wrote {count} claim{'s' if count > 1 else ''}",
        )  # fmt: skip
        return {"drafts": drafts(name, answer), "tokens": tokens}

    def defend(self, state: TeamState) -> RunState:
        """Answer the accusations that code accepted. With none, a defence would be a waste."""
        if "defence" in state.get("without", []):
            return {}
        fresh = state.get("drafts", [])[len(state["findings"]) :]
        ledger = self.ledger(state)
        checker = ClaimChecker(ledger, self.toolbox(state))
        checked = [checker.check(Draft.model_validate(item["draft"])) for item in fresh]
        accusations = [
            item.draft.claim
            for item in checked
            if item.problem is None and item.draft.stance == "suspicious"
        ]
        if not accusations:
            return {}
        request = self.request(
            "defence", prompts.DEFEND, [prompts.FEW], {"accusations": accusations}, ledger
        )
        answer, tokens = self.fill(state, request, prompts.FewFindings)
        if answer is None:
            notice = "The defence agent gave no usable answer, so read the accusations with care."
            return {"notices": [notice], "tokens": tokens}
        self.tell(state, f"defence-{state['steps']}", "The defence looked for innocent reasons")
        return {"drafts": drafts("defence", answer), "tokens": tokens}

    def judge(self, state: TeamState) -> TeamState:
        """Weigh the checked findings of both sides."""
        if not self.confirmed(state):
            return {"verdict": self.nothing_found()}
        highest = self.highest_score(self.toolbox(state))
        verdict, tokens = self.write(
            state, "judge", prompts.JUDGE_CASE, prompts.JudgeCase, prompts.JUDGE_FORM, highest
        )
        return {"verdict": verdict, "tokens": tokens}

    def look_again(self, state: TeamState) -> bool:
        """One second round, only if the data may answer the open question and tokens are left."""
        verdict = state["verdict"] or {}
        return (
            state["steps"] == 1
            and verdict["recommendation"] == "monitor"
            and verdict.get("data_could_answer", False)
            and state["tokens"] + SECOND_ROUND_TOKENS <= MAX_TOKENS
        )

    def report(self, state: TeamState) -> RunState:
        return self.finish(state, state["verdict"] or self.nothing_found())


def drafts(agent: str, answer: prompts.FewFindings) -> list[dict[str, Any]]:
    return [{"agent": agent, "draft": draft.model_dump()} for draft in answer.findings]


def tool_inputs(order: prompts.ToolOrder) -> tuple[str, dict[str, Any]]:
    inputs = {"account": order.account}
    if order.tool == "list_payments":
        inputs |= {"direction": order.direction, "order": order.order}
    return order.tool, inputs
