"""A stand-in for a real model: free, instant and always the same.

It follows fixed rules, so it proves that the application works, never that an agent is good.
"""

import json
from typing import Any

from spur.llm.types import BadReply, Reply, Request, ToolRequest


class FakeModel:
    name = "fake"
    model = "fixed-rules-1"
    requests_per_minute = 1_000_000
    tokens_per_minute = 1_000_000_000

    def ask(self, request: Request) -> Reply:
        document = json.loads(request.document)
        answers = {
            "investigator": investigate,
            "claim checker": check_claims,
            "report writer": write_report,
            "planner": make_plan,
            "money trail specialist": specialise,
            "behaviour specialist": specialise,
            "customer specialist": specialise,
            "defence": defend,
            "judge": judge_case,
            "case answers": answer_question,
            "report judge": judge_report,
        }
        if request.agent not in answers:
            raise BadReply(f"The fake model does not know the agent {request.agent}")
        calls = [
            ToolRequest(name=name, arguments=inputs)
            for name, inputs in answers[request.agent](document)
        ]
        return Reply(
            tool_calls=calls, input_tokens=request.estimated_tokens(), output_tokens=len(calls) * 50
        )


Calls = list[tuple[str, dict[str, Any]]]


def investigate(document: dict[str, Any]) -> Calls:
    """Look at the largest payments once, then turn the facts into simple sentences."""
    evidence = document["evidence"]
    searched = any(call["tool"] == "list_payments" for call in evidence)
    if not searched and not document["must_submit"]:
        account = evidence[0]["highest_alerts"][0]["from"]
        return [("list_payments", {"account": account, "order": "largest"})]
    return [("submit_findings", {"findings": simple_findings(evidence)})]


def simple_findings(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    findings = []
    for call in evidence:
        number = call["call"]
        facts = {name.split(".", 1)[1]: value for name, value in call["facts"].items()}
        if call["tool"] == "case_overview":
            findings.append({
                "claim": f"The risk model gave the strongest alert {facts['highest_risk_percent']}%"
                         f" across {facts['alerts']} alerts",
                "stance": "suspicious" if facts["highest_risk_percent"] >= 50 else "neutral",
                "evidence": [f"F{number}.highest_risk_percent", f"F{number}.alerts"],
                "confidence": 0.8,
            })  # fmt: skip
        elif call["tool"] == "money_trail" and "percent_of_received_sent_on_within_24h" in facts:
            percent = facts["percent_of_received_sent_on_within_24h"]
            quick = percent >= 50
            account = call["inputs"]["account"]
            findings.append({
                "claim": f"{account} sent on {percent}% of the money it received within 24 hours",
                "stance": "suspicious" if quick else "innocent",
                "evidence": [f"F{number}.percent_of_received_sent_on_within_24h", account],
                "confidence": 0.7,
            })  # fmt: skip
        elif call["tool"] == "find_patterns":
            findings.append({
                "claim": f"The search found {facts['shapes_found']} network shapes around the"
                         " alerts",
                "stance": "suspicious" if facts["shapes_found"] else "innocent",
                "evidence": [f"F{number}.shapes_found"],
                "confidence": 0.6,
            })  # fmt: skip
        elif call["tool"] == "check_watchlist" and facts["possible_matches"]:
            findings.append({
                "claim": f"The watchlist check found {facts['possible_matches']} possible matches",
                "stance": "suspicious",
                "evidence": [f"F{number}.possible_matches"],
                "confidence": 0.5,
            })  # fmt: skip
    return findings


def make_plan(document: dict[str, Any]) -> Calls:
    """Ask every specialist once. In a second round, look at more payments with one of them."""
    first = document["evidence"][0]["highest_alerts"][0]
    question = "What do the routine checks show about these accounts?"
    names = ["money trail", "behaviour", "customer"]
    account = first["to"] if document["open_question"] else first["from"]
    return [("make_plan", {
        "tasks": [
            {"specialist": name, "question": question}
            for name in (names[:1] if document["open_question"] else names)
        ],
        "tool_calls": [{"tool": "list_payments", "account": account, "order": "largest"}],
    })]  # fmt: skip


def specialise(document: dict[str, Any]) -> Calls:
    return [("submit_findings", {"findings": simple_findings(document["evidence"])[-3:]})]


def defend(document: dict[str, Any]) -> Calls:
    """Point to payments from before the first alert, if there were any."""
    history = next(call for call in document["evidence"] if call["tool"] == "account_history")
    name = f"F{history['call']}.payments_out_before"
    account, count = history["inputs"]["account"], history["facts"][name]
    return [("submit_findings", {"findings": [{
        "claim": f"{account} made {count} payments before the first alert",
        "stance": "innocent" if count else "neutral", "evidence": [name], "confidence": 0.5,
    }]})]  # fmt: skip


def check_claims(document: dict[str, Any]) -> Calls:
    verdicts = [
        {"number": claim["number"], "supported": True, "why": "Fixed answer from the fake model"}
        for claim in document["claims"]
    ]
    return [("judge_claims", {"verdicts": verdicts})]


def write_report(document: dict[str, Any]) -> Calls:
    findings = document["findings"]
    against = sum(finding["stance"] == "suspicious" for finding in findings)
    choice = "escalate" if against >= 2 else "monitor" if against else "close"
    question = "Who are the owners of the receiving account?" if choice == "monitor" else ""
    summary = ". ".join(finding["claim"] for finding in findings) + "."
    return [("write_report", {
        "recommendation": choice, "summary": summary, "open_question": question,
    })]  # fmt: skip


def judge_case(document: dict[str, Any]) -> Calls:
    _, answer = write_report(document)[0]
    return [("judge_case", answer | {"data_could_answer": answer["recommendation"] == "monitor"})]


def judge_report(document: dict[str, Any]) -> Calls:
    answers = dict.fromkeys(document["questions"], True)
    return [("rate_report", answers | {"why": "Fixed answer from the fake model"})]


def answer_question(document: dict[str, Any]) -> Calls:
    """Give the same true sentence for every question: the first money trail, or the alerts."""
    evidence = document["evidence"]
    for call in evidence:
        name = f"F{call['call']}.percent_of_received_sent_on_within_24h"
        if call["tool"] == "money_trail" and name in call["facts"]:
            account = call["inputs"]["account"]
            percent = call["facts"][name]
            claim = f"{account} sent on {percent}% of the money it received within 24 hours"
            cited = [name, account]
            break
    else:
        name = f"F{evidence[0]['call']}.alerts"
        claim, cited = f"The case has {evidence[0]['facts'][name]} alerts", [name]
    return [("answer_question", {"statements": [{"claim": claim, "evidence": cited}]})]
