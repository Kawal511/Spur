"""One agent investigates a case, code and a second model check it, and a person decides.

LangGraph saves the state after every step, so a stopped run continues where it was.
"""

import json
import logging
import re
from operator import add
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from pydantic import ValidationError

from spur.agents import prompts, records
from spur.db.connection import connect
from spur.llm.client import ModelClient
from spur.llm.types import BadReply, ModelRefused, Request, ToolRequest
from spur.tools.snapshot import load_snapshot
from spur.tools.toolbox import Toolbox, ToolError, ToolResult
from spur.verification.claims import (
    Checked,
    ClaimChecker,
    Draft,
    LedgerEntry,
    evidence_items,
)
from spur.verification.numbers import Allowed, plain_text, unsupported

logger = logging.getLogger("spur.agent")
AGENT = "investigator"
MAX_STEPS = 4
MAX_EXTRA_CALLS = 6
MAX_TOKENS = 40_000
NEVER_CLOSE_FROM = 0.8
OUTCOME_STATUS = {"close": "closed", "monitor": "monitoring", "escalate": "escalated"}

TOOL_MESSAGES = {
    "account_history": "Compared the past and recent activity of {account}",
    "list_payments": "Read the payments of {account}",
    "money_trail": "Followed the money through {account}",
    "find_patterns": "Looked for laundering patterns around the alerts",
    "customer_profile": "Read the customer profile of {account}",
    "check_watchlist": "Checked the account owners against the watchlist",
}


class RunState(TypedDict, total=False):
    run_id: str
    case_id: int
    hidden: list[int]
    ledger: Annotated[list[dict[str, Any]], add]
    routine: int
    refused: list[str]
    steps: int
    tokens: int
    requested: list[dict[str, Any]]
    drafts: list[dict[str, Any]]
    findings: list[dict[str, Any]]
    notices: Annotated[list[str], add]
    decision_id: int


def evidence_view(entry: LedgerEntry, with_rows: bool = True) -> dict[str, Any]:
    """Show a tool result with fact names the agent can copy, such as F2.senders."""
    facts = {f"F{entry.number}.{name}": value for name, value in entry.facts.items()}
    view = {"call": entry.number, "tool": entry.tool, "inputs": entry.inputs, "facts": facts}
    return view | entry.rows if with_rows else view


def compact(document: dict[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"))


class SingleAgent:
    """The steps of one run. Each step loads the case again, so nothing depends on memory."""

    def __init__(self, client: ModelClient, db_name: str | None = None) -> None:
        self.client = client
        self.db_name = db_name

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

    def toolbox(self, state: RunState) -> Toolbox:
        hidden = frozenset(state.get("hidden", []))
        return Toolbox(load_snapshot(state["case_id"], hidden, self.db_name))

    def ledger(self, state: RunState) -> list[LedgerEntry]:
        return [LedgerEntry.model_validate(entry) for entry in state["ledger"]]

    def prepare(self, state: RunState) -> RunState:
        """Do the routine checks in code, so none is forgotten and no model call is spent."""
        toolbox = self.toolbox(state)
        overview = run_tool(toolbox, 1, "case_overview", {})
        top = overview.rows["highest_alerts"][0]
        sides = list(dict.fromkeys([top["from"], top["to"]]))
        calls: list[tuple[str, dict[str, Any]]] = [
            (tool, {"account": account})
            for tool in ("account_history", "money_trail", "customer_profile")
            for account in sides
        ]
        calls += [("find_patterns", {}), ("check_watchlist", {})]
        ledger = [overview]
        ledger += [run_tool(toolbox, n, tool, given) for n, (tool, given) in enumerate(calls, 2)]
        with connect("app", self.db_name) as conn:
            for entry in ledger:
                records.add_ledger_entry(conn, state["run_id"], AGENT, entry)
            records.add_event(
                conn, state["case_id"], "agent_step",
                f"Read the alerts and made the routine checks on {' and '.join(sides)}",
                state["run_id"], step="prepare",
            )  # fmt: skip
        return {
            "ledger": [entry.model_dump() for entry in ledger], "routine": len(ledger),
            "steps": 0, "tokens": 0, "refused": [], "requested": [], "drafts": [], "findings": [],
            "notices": [],
        }  # fmt: skip

    def investigate(self, state: RunState) -> RunState:
        """Let the agent choose tools or finish. On its last turn it can only finish."""
        ledger = self.ledger(state)
        step = state["steps"] + 1
        room = MAX_EXTRA_CALLS + state["routine"] - len(ledger)
        used_up = room <= 0 or state["tokens"] >= MAX_TOKENS
        must_submit = step >= MAX_STEPS or used_up
        tools = [prompts.SUBMIT]
        if not must_submit:
            tools = [*self.toolbox(state).definitions(), prompts.SUBMIT]
        request = self.fit(state, ledger, step, must_submit, tools)
        notices = []
        try:
            reply = self.client.ask(request, state["run_id"])  # type: ignore[arg-type]
        except (BadReply, ModelRefused) as problem:
            if step == 1:
                raise
            logger.warning("Run %s stopped early: %s", state["run_id"], problem)
            return {
                "steps": step, "requested": [], "drafts": [],
                "notices": ["The investigation stopped early: the AI model gave no usable answer."],
            }  # fmt: skip
        tokens = state["tokens"] + reply.input_tokens + reply.output_tokens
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
                return update | {"drafts": [], "notices": notices}
            why = "Call submit_findings with valid findings."
            if isinstance(error, ValidationError):
                first = error.errors()[0]
                why = f"submit_findings was wrong at {first['loc']}: {first['msg']}"
            fix = [{"name": "", "arguments": {"problem": why}}]
            return update | {"requested": fix}
        if used_up:
            notices.append("The agent reached its limit, so it may have missed something.")
        drafts = [draft.model_dump() for draft in submitted.findings]
        return update | {"drafts": drafts, "notices": notices}

    def fit(
        self,
        state: RunState,
        ledger: list[LedgerEntry],
        step: int,
        must_submit: bool,
        tools: list[dict[str, Any]],
    ) -> Request:
        """Leave out the rows of the oldest calls when the evidence is too long. Facts stay."""
        for shortened in range(len(ledger) + 1):
            request = Request(
                agent=AGENT,
                instructions=prompts.INVESTIGATE,
                document=compact({
                    "steps_left": MAX_STEPS - step,
                    "must_submit": must_submit,
                    "problems": state["refused"],
                    "evidence": [
                        evidence_view(entry, index == 0 or index > shortened)
                        for index, entry in enumerate(ledger)
                    ],
                }),
                tools=tools,
            )  # fmt: skip
            if request.estimated_tokens() <= self.client.request_limit:
                break
        return request

    def use_tools(self, state: RunState) -> RunState:
        """Run the requested tools. A refused request is explained to the agent, not hidden."""
        toolbox = self.toolbox(state)
        ledger = self.ledger(state)
        seen = {(entry.tool, compact(entry.inputs)) for entry in ledger}
        added: list[LedgerEntry] = []
        refused: list[str] = []
        with connect("app", self.db_name) as conn:
            for item in state["requested"]:
                call = ToolRequest.model_validate(item)
                if not call.name:
                    refused.append(call.arguments["problem"])
                    continue
                if (call.name, compact(call.arguments)) in seen:
                    refused.append(f"{call.name} was already used with these inputs.")
                    continue
                number = len(ledger) + len(added) + 1
                try:
                    entry = run_tool(toolbox, number, call.name, call.arguments)
                except ToolError as error:
                    refused.append(str(error))
                    continue
                seen.add((call.name, compact(call.arguments)))
                added.append(entry)
                records.add_ledger_entry(conn, state["run_id"], AGENT, entry)
                records.add_event(
                    conn, state["case_id"], "agent_step",
                    TOOL_MESSAGES[call.name].format(**call.arguments), state["run_id"],
                    step=f"tool-{number}", detail={"evidence": f"F{number}"},
                )  # fmt: skip
        return {"ledger": [e.model_dump() for e in added], "refused": refused, "requested": []}

    def verify(self, state: RunState) -> RunState:
        """Code checks every claim first. Claims that pass are then judged by a model."""
        checker = ClaimChecker(self.ledger(state), self.toolbox(state))
        checked = [checker.check(Draft.model_validate(draft)) for draft in state["drafts"]]
        notices, tokens = self.judge(state, checker, checked)
        findings = [
            {
                "number": number,
                **item.draft.model_dump(exclude={"evidence"}),
                "evidence": evidence_items(item.draft.evidence),
                "values": item.values,
                "problem": item.problem,
            }
            for number, item in enumerate(checked, start=1)
        ]
        passed = sum(item.problem is None for item in checked)
        with connect("app", self.db_name) as conn:
            for finding in findings:
                records.add_finding(conn, state["run_id"], AGENT, finding)
            records.add_event(
                conn, state["case_id"], "agent_step",
                f"Checked {len(checked)} claims against the records: {passed} passed",
                state["run_id"], step="verify",
            )  # fmt: skip
        return {"findings": findings, "notices": notices, "tokens": state["tokens"] + tokens}

    def judge(
        self, state: RunState, checker: ClaimChecker, checked: list[Checked]
    ) -> tuple[list[str], int]:
        """Ask a model whether each claim follows from its evidence. No verdict means it fails."""
        open_claims = {n: c for n, c in enumerate(checked, start=1) if c.problem is None}
        if not open_claims:
            return [], 0
        claims = [
            {
                "number": number,
                "claim": item.draft.claim,
                "stance": item.draft.stance,
                "evidence": show(item, checker),
            }
            for number, item in open_claims.items()
        ]
        request = Request(
            agent="claim checker",
            instructions=prompts.CHECK,
            document=compact({"claims": claims}),
            tools=[prompts.JUDGE],
        )
        try:
            reply = self.client.ask(request, state["run_id"])  # type: ignore[arg-type]
            answer = prompts.JudgeClaims.model_validate(reply.tool_calls[0].arguments)
        except (BadReply, ModelRefused, ValidationError):
            return ["Claims were checked by code only: the second check did not work."], 0
        verdicts = {verdict.number: verdict for verdict in answer.verdicts}
        for number, item in open_claims.items():
            verdict = verdicts.get(number)
            if verdict is None:
                item.problem = "The second check gave no answer for this claim"
            elif not verdict.supported:
                item.problem = f"Does not follow from the evidence: {verdict.why}"
        return [], reply.input_tokens + reply.output_tokens

    def report(self, state: RunState) -> RunState:
        """Write the draft from checked findings only, then apply the rule for high scores."""
        findings = [f for f in state["findings"] if f["problem"] is None]
        toolbox = self.toolbox(state)
        highest = max(alert.score for alert in toolbox.data.alerts.values())
        notices = list(state["notices"])
        recommendation: str | None = None
        summary = "The agent found nothing that could be confirmed. Please review the case by hand."
        if findings:
            recommendation, summary, problem = self.draft_report(state, findings, highest)
            if problem:
                notices.append(problem)
        else:
            notices.append("There is no recommendation, because no claim passed the checks.")
        if recommendation == "close" and not any(f["stance"] == "innocent" for f in findings):
            recommendation = "monitor"
            notices.append(
                "The agent suggested closing this case, but no confirmed finding shows normal "
                "behaviour, so the recommendation was changed to monitor."
            )
        if recommendation == "close" and highest >= NEVER_CLOSE_FROM:
            recommendation = "monitor"
            notices.append(
                f"The agent suggested closing this case, but the risk model gave an alert "
                f"{100 * highest:.1f}%. Cases at {100 * NEVER_CLOSE_FROM:.0f}% or more are never "
                "recommended for closing, so please compare both views."
            )
        with connect("app", self.db_name) as conn:
            records.add_report(conn, state["run_id"], 1, recommendation, summary, notices)
            conn.execute(
                "UPDATE ops.agent_runs SET missing = %s WHERE run_id = %s",
                (notices, state["run_id"]),
            )
            records.add_event(
                conn, state["case_id"], "agent_step", "Wrote a draft report for the analyst",
                state["run_id"], step="report", detail={"recommendation": recommendation},
            )  # fmt: skip
        return {"notices": notices[len(state["notices"]) :]}

    def draft_report(
        self, state: RunState, findings: list[dict[str, Any]], highest: float
    ) -> tuple[str | None, str, str | None]:
        """Return recommendation, summary and any problem. Unsupported numbers void the text."""
        plain = " ".join(finding["claim"].rstrip(".") + "." for finding in findings)
        view = [{k: f[k] for k in ("claim", "stance", "confidence")} for f in findings]
        request = Request(
            agent="report writer",
            instructions=prompts.REPORT,
            document=compact({
                "highest_risk_percent": round(100 * highest, 1), "findings": view,
            }),
            tools=[prompts.WRITE],
        )  # fmt: skip
        try:
            reply = self.client.ask(request, state["run_id"])  # type: ignore[arg-type]
            answer = prompts.WriteReport.model_validate(reply.tool_calls[0].arguments)
        except (BadReply, ModelRefused, ValidationError):
            return None, plain, "The report writer did not work, so the checked claims are listed."
        allowed = Allowed({len(findings)}, percents={round(100 * highest, 1)})
        for finding in findings:
            allowed.add_text(finding["claim"])
            allowed.add_count(f for f in findings if f["stance"] == finding["stance"])
        for kind in "TA":
            allowed.add_count(set(re.findall(rf"\b{kind}-\d+", plain)))
        if wrong := unsupported(answer.summary, allowed):
            why = f"The written summary contained unconfirmed values ({', '.join(wrong)}), so the"
            return answer.recommendation, plain, f"{why} checked claims are listed instead."
        return answer.recommendation, plain_text(answer.summary), None

    def wait_for_analyst(self, state: RunState) -> RunState:
        """Only pause here: LangGraph repeats this whole step when the run continues."""
        return {"decision_id": interrupt({"case_id": state["case_id"]})}

    def record_decision(self, state: RunState) -> RunState:
        """Apply the decision that the API already saved. Repeating this changes nothing."""
        with connect("app", self.db_name) as conn:
            action, outcome, summary, user_id = conn.execute(
                """SELECT action, outcome, summary, user_id FROM ops.decisions
                   WHERE decision_id = %s AND run_id = %s""",
                (state["decision_id"], state["run_id"]),
            ).fetchone()
            draft, notices = conn.execute(
                "SELECT summary, notices FROM ops.reports WHERE run_id = %s AND version = 1",
                (state["run_id"],),
            ).fetchone()
            if action == "edit":
                records.add_report(
                    conn, state["run_id"], 2, outcome, summary or draft, notices, user_id
                )
            status = OUTCOME_STATUS[outcome] if outcome else "new"
            conn.execute(
                """UPDATE ops.cases SET status = %s, updated_at = now()
                   WHERE case_id = %s AND status = 'deciding'""",
                (status, state["case_id"]),
            )
            conn.execute(
                """UPDATE ops.agent_runs SET status = 'completed', finished_at = now()
                   WHERE run_id = %s AND finished_at IS NULL""",
                (state["run_id"],),
            )
            message = (
                f"The case is now {status}"
                if outcome
                else "The draft was rejected, so the case is back in the queue"
            )
            records.add_event(
                conn, state["case_id"], "case_updated", message, state["run_id"], user_id,
                step="decision",
            )  # fmt: skip
        return {}


def run_tool(toolbox: Toolbox, number: int, name: str, inputs: dict[str, Any]) -> LedgerEntry:
    result = toolbox.run(name, inputs)
    return LedgerEntry(
        number=number, tool=name, inputs=inputs, facts=result.facts,
        records=sorted(result.records), rows=result.rows,
    )  # fmt: skip


def show(item: Checked, checker: ClaimChecker) -> list[dict[str, Any]]:
    """Give the claim checker whole tool results, because a single number is easy to misread."""
    shown: list[dict[str, Any]] = []
    for call in dict.fromkeys(name.split(".")[0] for name in item.values):
        entry = checker.ledger[int(call[1:])]
        view = evidence_view(entry, with_rows=False)
        shown.append(view | {"note": entry.rows.get("note", "")})
    for name in item.draft.evidence:
        if name.startswith("T-"):
            shown.append(checker.toolbox.row(checker.payments[int(name[2:])], ToolResult()))
    return shown
