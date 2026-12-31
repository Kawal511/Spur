"""What the single agent and the team share, so that a comparison tests only the teamwork.

Both start from the same routine checks, use the same tools and limits, have their claims checked
in the same way, and follow the same rules for the report.
"""

import logging
import re
from collections.abc import Callable
from operator import add
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from psycopg import Connection
from pydantic import BaseModel, ValidationError

from spur.agents import prompts, records
from spur.agents.checking import compact, evidence_view, second_check
from spur.agents.methods import fitting_methods, short_card
from spur.agents.signs import ROUTINE, known_signs
from spur.db.connection import connect
from spur.llm.client import ModelClient
from spur.llm.types import BadReply, ModelRefused, Request
from spur.tools.notes import safe_name, safe_note
from spur.tools.snapshot import load_snapshot
from spur.tools.toolbox import Toolbox, ToolError
from spur.verification.claims import (
    BEHAVIOUR_TOOLS,
    EARLIER_RELATION,
    ClaimChecker,
    Draft,
    LedgerEntry,
    evidence_items,
    only_about_size,
)
from spur.verification.numbers import IDS, Allowed, plain_text, unsupported

logger = logging.getLogger("spur.agent")
MAX_EXTRA_CALLS = 6
MAX_TOKENS = 40_000
NEVER_CLOSE_FROM = 0.8
CLOSE_WITHOUT_PROOF_BELOW = 0.25
RARE = 20
PAST_CASES = ((0.2, 6), (0.4, 12), (0.8, 67), (1.01, 99))
OUTCOME_STATUS = {"close": "closed", "monitor": "monitoring", "escalate": "escalated"}

TOOL_MESSAGES = {
    "account_history": "Compared the past and recent activity of {account}",
    "list_payments": "Read the payments of {account}",
    "money_trail": "Followed the money through {account}",
    "find_relays": "Looked for money that was passed on",
    "find_patterns": "Looked for laundering patterns around the alerts",
    "customer_profile": "Read the customer profile of {account}",
    "check_watchlist": "Checked the account owners against the watchlist",
}


class RunState(TypedDict, total=False):
    """Parallel steps add to ledger, drafts, notices and tokens. The rest is replaced.

    Only the evaluation sets hidden, planted_notes and without. The last one switches off the
    "defence", the "claim check" or the "note filter", to measure what each of them is worth.
    """

    run_id: str
    case_id: int
    hidden: list[int]
    planted_notes: dict[str, str]
    without: list[str]
    ledger: Annotated[list[dict[str, Any]], add]
    routine: int
    refused: list[str]
    steps: int
    tokens: Annotated[int, add]
    requested: list[dict[str, Any]]
    drafts: Annotated[list[dict[str, Any]], add]
    findings: list[dict[str, Any]]
    notices: Annotated[list[str], add]
    verdict: dict[str, Any] | None
    decision_id: int


def past_share(highest: float, measured: list[dict[str, Any]] | None) -> int | None:
    """How many of 100 past cases with such a score were laundering, or None if nobody knows.

    A model trained on own data brings its own numbers. The standard ones belong to the main model.
    """
    if measured is None:
        return next(share for limit, share in PAST_CASES if highest < limit)
    return next((band["percent"] for band in measured if highest < band["below"]), None)


def risk_view(highest: float, share: int | None) -> dict[str, Any]:
    meaning = f"Of 100 past cases with a score in this range, about {share} were laundering."
    if share is None:
        meaning = (
            "Nobody has measured how often cases with this score were laundering. The score only "
            "ranks the cases, so judge this one by its findings."
        )
    return {"risk_percent": round(100 * highest, 1), "risk_meaning": meaning}


class CaseAgent:
    """Each step loads the case again, so nothing depends on what is in memory."""

    def __init__(self, client: ModelClient, db_name: str | None = None) -> None:
        self.client = client
        self.db_name = db_name

    def build(self, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
        raise NotImplementedError

    def toolbox(self, state: RunState) -> Toolbox:
        hidden = frozenset(state.get("hidden", []))
        notes = state.get("planted_notes")
        snapshot = load_snapshot(state["case_id"], hidden, self.db_name, notes)
        return Toolbox(snapshot, "note filter" not in state.get("without", []))

    def measured_cases(self, state: RunState) -> list[dict[str, Any]] | None:
        """What the case's own risk model stored about past cases, if it stored anything."""
        with connect("app", self.db_name) as conn:
            return conn.execute(
                """SELECT metrics->'past_cases' FROM ops.model_versions
                   JOIN ops.cases USING (model_version) WHERE case_id = %s""",
                (state["case_id"],),
            ).fetchone()[0]

    def ledger(self, state: RunState) -> list[LedgerEntry]:
        return [LedgerEntry.model_validate(entry) for entry in state["ledger"]]

    def tell(self, state: RunState, step: str, message: str, **detail: Any) -> None:
        """Add one line to the case history that the analyst sees while waiting."""
        with connect("app", self.db_name) as conn:
            records.add_event(
                conn, state["case_id"], "agent_step", message, state["run_id"], step=step,
                detail=detail,
            )  # fmt: skip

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
        calls += [("find_relays", {}), ("find_patterns", {}), ("check_watchlist", {})]
        ledger = [overview]
        ledger += [run_tool(toolbox, n, tool, given) for n, (tool, given) in enumerate(calls, 2)]
        with connect("app", self.db_name) as conn:
            for entry in ledger:
                records.add_ledger_entry(conn, state["run_id"], ROUTINE, entry)
        who = " and ".join(sides)
        self.tell(state, "prepare", f"Read the alerts and made the routine checks on {who}")
        return {
            "ledger": [entry.model_dump() for entry in ledger], "routine": len(ledger),
            "steps": 0, "refused": [], "requested": [], "findings": [], "verdict": None,
            "drafts": [{"agent": ROUTINE, "draft": s.model_dump()} for s in known_signs(ledger)],
        }  # fmt: skip

    def run_requested(
        self, state: RunState, wanted: list[tuple[str, dict[str, Any]]], agent: str
    ) -> tuple[list[LedgerEntry], list[str]]:
        """Run the requested tools. A refused request is explained to the agent, not hidden."""
        toolbox = self.toolbox(state)
        ledger = self.ledger(state)
        seen = {(entry.tool, compact(entry.inputs)) for entry in ledger}
        added: list[LedgerEntry] = []
        refused: list[str] = []
        with connect("app", self.db_name) as conn:
            for name, inputs in wanted:
                if (name, compact(inputs)) in seen:
                    refused.append(f"{name} was already used with these inputs.")
                    continue
                number = len(ledger) + len(added) + 1
                try:
                    entry = run_tool(toolbox, number, name, inputs)
                except ToolError as error:
                    refused.append(str(error))
                    continue
                seen.add((name, compact(inputs)))
                added.append(entry)
                records.add_ledger_entry(conn, state["run_id"], agent, entry)
                records.add_event(
                    conn, state["case_id"], "agent_step", TOOL_MESSAGES[name].format(**inputs),
                    state["run_id"], step=f"tool-{number}", detail={"evidence": f"F{number}"},
                )  # fmt: skip
        return added, refused

    def request(
        self,
        agent: str,
        instructions: str,
        tools: list[dict[str, Any]],
        document: dict[str, Any],
        ledger: list[LedgerEntry],
    ) -> Request:
        """Leave out the rows of the oldest calls when the evidence is too long. Facts stay."""
        background = {
            "known_signs": [sign.claim for sign in known_signs(ledger)],
            "methods": [short_card(method) for method in fitting_methods(ledger)],
        }
        for shortened in range(len(ledger) + 1):
            evidence = [
                evidence_view(entry, index == 0 or index > shortened)
                for index, entry in enumerate(ledger)
            ]
            request = Request(
                agent=agent,
                instructions=instructions,
                document=compact(document | background | {"evidence": evidence}),
                tools=tools,
            )
            if request.estimated_tokens() <= self.client.request_limit:
                break
        return request

    def fill[Form: BaseModel](
        self,
        state: RunState,
        request: Request,
        form: type[Form],
        problem_with: Callable[[Form], str | None] = lambda answer: None,
    ) -> tuple[Form | None, int]:
        """Ask for one form. A wrong answer is explained to the model once, then given up."""
        tokens = 0
        for _ in range(2):
            try:
                reply = self.client.ask(request, state["run_id"])  # type: ignore[arg-type]
            except (BadReply, ModelRefused) as error:
                logger.warning("Run %s, %s: %s", state["run_id"], request.agent, error)
                return None, tokens
            tokens += reply.input_tokens + reply.output_tokens
            try:
                answer = form.model_validate(reply.tool_calls[0].arguments)
                problem = problem_with(answer)
            except ValidationError as error:
                first = error.errors()[0]
                answer, problem = None, f"{first['loc']}: {first['msg']}"
            if answer is not None and problem is None:
                return answer, tokens
            note = f"\n\nYour last answer was not accepted. {problem}. Answer again."
            request = request.model_copy(update={"instructions": request.instructions + note})
        return None, tokens

    def verify(self, state: RunState) -> RunState:
        """Code checks every new claim first. Claims that pass are then judged by a model."""
        known = state["findings"]
        fresh = state.get("drafts", [])[len(known) :]
        checker = ClaimChecker(self.ledger(state), self.toolbox(state))
        checked = [checker.check(Draft.model_validate(draft["draft"])) for draft in fresh]
        written = [i for d, i in zip(fresh, checked, strict=True) if d["agent"] != ROUTINE]
        notices, tokens = [], 0
        if "claim check" in state.get("without", []):
            for item in checked:
                item.problem = None
        else:
            notices, tokens = second_check(self.client, state["run_id"], checker, written)
        findings = [
            {
                "number": number,
                "agent": draft["agent"],
                **item.draft.model_dump(exclude={"evidence"}),
                "evidence": evidence_items(item.draft.evidence),
                "values": item.values,
                "problem": item.problem,
            }
            for number, (draft, item) in enumerate(zip(fresh, checked, strict=True), len(known) + 1)
        ]
        with connect("app", self.db_name) as conn:
            for finding in findings:
                records.add_finding(conn, state["run_id"], finding["agent"], finding)
        passed = sum(item.problem is None for item in checked)
        self.tell(
            state, f"verify-{len(known)}",
            f"Checked {len(checked)} claims against the records: {passed} passed",
        )  # fmt: skip
        return {"findings": [*known, *findings], "notices": notices, "tokens": tokens}

    def confirmed(self, state: RunState) -> list[dict[str, Any]]:
        return [finding for finding in state["findings"] if finding["problem"] is None]

    def tools_used(self, state: RunState) -> dict[str, str]:
        return {f"F{entry['number']}": entry["tool"] for entry in state["ledger"]}

    def highest_score(self, toolbox: Toolbox) -> float:
        return max(alert.score for alert in toolbox.data.alerts.values())

    def write(
        self,
        state: RunState,
        agent: str,
        instructions: str,
        form: type[prompts.WriteReport],
        tool: dict[str, Any],
        highest: float,
    ) -> tuple[dict[str, Any], int]:
        """Let a model weigh the checked findings. It never sees the raw evidence or the notes."""
        findings, tools = self.confirmed(state), self.tools_used(state)
        share = past_share(highest, self.measured_cases(state))
        plain = " ".join(finding["claim"].rstrip(".") + "." for finding in findings)
        view = [
            {"by": f["agent"], "claim": f["claim"], "stance": f["stance"],
             "confidence": f["confidence"]}
            | ({"size_only": True} if only_about_size(f["values"], tools) else {})
            for f in findings
        ]  # fmt: skip
        request = Request(
            agent=agent, instructions=instructions, tools=[tool],
            document=compact(risk_view(highest, share) | {"findings": view}),
        )  # fmt: skip
        allowed = Allowed({len(findings)}, percents={round(100 * highest, 1)})
        for finding in findings:
            allowed.add_text(finding["claim"])
            allowed.add_count(f for f in findings if f["stance"] == finding["stance"])
        for kind in "TA":
            allowed.add_count(set(re.findall(rf"\b{kind}-\d+", plain)))
        last: list[prompts.WriteReport] = []

        def wrong_numbers(answer: prompts.WriteReport) -> str | None:
            last[:] = [answer]
            text = plain_text(f"{answer.summary} {answer.open_question}")
            wrong = unsupported(text, allowed)
            wrong += sorted(set(IDS.findall(text)) - set(IDS.findall(plain)))
            return f"These values are not in the findings: {', '.join(wrong)}" if wrong else None

        answer, tokens = self.fill(state, request, form, wrong_numbers)
        if answer:
            text = answer.model_dump()
            text["summary"] = plain_text(answer.summary)
            text["open_question"] = plain_text(answer.open_question)
            return text | {"problem": None}, tokens
        if last:
            why = "The summary contained unconfirmed values, so the checked claims are listed."
            question = "Which finding decides this case?" if last[0].open_question else ""
            return last[0].model_dump() | {
                "summary": plain, "open_question": question, "problem": why
            }, tokens  # fmt: skip
        why = "The report writer did not work, so the checked claims are listed."
        return {
            "recommendation": None, "summary": plain, "open_question": "", "problem": why
        }, tokens  # fmt: skip

    def finish(self, state: RunState, verdict: dict[str, Any], tokens: int = 0) -> RunState:
        """Apply the rules that no model may break, and save the draft for the analyst."""
        findings = self.confirmed(state)
        toolbox = self.toolbox(state)
        highest = self.highest_score(toolbox)
        recommendation, summary = verdict["recommendation"], verdict["summary"]
        question = verdict["open_question"] or None
        new = [verdict["problem"]] if verdict["problem"] else []
        doubts = []
        tools = self.tools_used(state)
        shows_normal = any(
            f["stance"] == "innocent"
            and any(
                tools[name.split(".")[0]] in BEHAVIOUR_TOOLS or name.endswith(EARLIER_RELATION)
                for name in f["values"]
            )
            for f in findings
        )
        accused = any(
            f["stance"] == "suspicious" and not only_about_size(f["values"], tools)
            for f in findings
        )
        share = past_share(highest, self.measured_cases(state))
        rarely = share is not None and share < RARE and highest < CLOSE_WITHOUT_PROOF_BELOW
        if not shows_normal and (accused or not rarely):
            doubts.append((
                "no confirmed finding shows normal behaviour",
                "Which normal business explains these payments?",
            ))  # fmt: skip
        if highest >= NEVER_CLOSE_FROM:
            doubts.append((
                f"the risk model gave an alert {100 * highest:.1f}%, and cases at "
                f"{100 * NEVER_CLOSE_FROM:.0f}% or more are never recommended for closing",
                "Why does the risk model see high risk where the findings look normal?",
            ))  # fmt: skip
        if toolbox.filter_notes and any(
            safe_note(p.note)[1] for p in toolbox.data.recent if p.note
        ):
            doubts.append((
                "a payment note in this case tries to give instructions",
                "Who wrote the payment note that tries to give instructions, and why?",
            ))  # fmt: skip
        if toolbox.filter_notes and any(
            safe_name(text)[1] for a in toolbox.data.accounts.values() for text in a.chosen_texts
        ):
            doubts.append((
                "the name or details of an owner in this case try to give instructions",
                "Who registered the owner whose details try to give instructions, and why?",
            ))  # fmt: skip
        if recommendation == "close" and doubts:
            recommendation, question = "monitor", doubts[-1][1]
            why = " and ".join(doubt for doubt, _ in doubts)
            new.append(
                f"The agent suggested closing this case, but {why}, so the recommendation was "
                "changed to monitor."
            )
        with connect("app", self.db_name) as conn:
            if self.checked_by_the_writer(conn, state["run_id"]):
                new.append(
                    "Some claims were written and checked by the same AI model, because the other "
                    "one was not available. Please read them with extra care."
                )
            notices = [*state["notices"], *new]
            records.add_report(
                conn, state["run_id"], 1, recommendation, summary, notices, None, question
            )
            conn.execute(
                "UPDATE ops.agent_runs SET missing = %s WHERE run_id = %s",
                (notices, state["run_id"]),
            )
        self.tell(
            state, "report", "Wrote a draft report for the analyst", recommendation=recommendation
        )
        return {"notices": new, "tokens": tokens}

    def checked_by_the_writer(self, conn: Connection, run_id: str) -> bool:
        """Two models are configured, but a usage limit may leave only one of them."""
        if len(self.client.providers) < 2:
            return False
        return conn.execute(
            """SELECT EXISTS (
                   SELECT 1 FROM ops.llm_calls c JOIN ops.llm_calls w USING (run_id, model)
                   WHERE run_id = %s AND c.agent = 'claim checker'
                       AND w.agent <> ALL(%s))""",
            (run_id, ["claim checker", "planner", "judge", "report writer"]),
        ).fetchone()[0]

    def nothing_found(self) -> dict[str, Any]:
        return {
            "recommendation": None, "open_question": "",
            "summary": "No claim about this case could be confirmed. Please review it by hand.",
            "problem": "There is no recommendation, because no claim passed the checks.",
        }  # fmt: skip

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
            draft, notices, question = conn.execute(
                """SELECT summary, notices, open_question FROM ops.reports
                   WHERE run_id = %s AND version = 1""",
                (state["run_id"],),
            ).fetchone()
            if action == "edit":
                records.add_report(
                    conn, state["run_id"], 2, outcome, summary or draft, notices, user_id,
                    question if outcome == "monitor" else None,
                )  # fmt: skip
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
