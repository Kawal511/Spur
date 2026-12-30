import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import type { Outcome } from "../api/client";
import { useDecide } from "../api/hooks";
import { ClaimText, headline, sideOf, useNames } from "../components/evidence";
import { Card, Pairs, Panel } from "../components/ui";
import { at, here, OUTCOMES } from "../lib/format";
import { useOpened } from "./CaseFrame";

const MIN_REASON = 5;

export function Decide() {
  const { found, evidence } = useOpened(), names = useNames(found.case_id);
  const base = `/cases/${found.case_id}`, open = found.status === "awaiting_review";
  return (
    <div className="cols">
      <div className="stack">
        {open ? <DecisionForm /> : found.decision ? (
          <Panel title={found.decision.outcome ? OUTCOMES[found.decision.outcome].name : "The draft was rejected"} sub={`${found.decision.username}, ${here(found.decision.decided_at)}`}>
            <Pairs rows={[["Reason", found.decision.reason]]} />
            {found.report && <><h3 style={{ margin: "20px 0 6px" }}>Report</h3><p><ClaimText text={found.report.summary} names={names} /></p></>}
          </Panel>
        ) : <Card tone="blue" calm title="There is nothing to decide yet"><p><Link to={base}>Go to the overview</Link></p></Card>}
      </div>
      <div className="stack">
        <Card tone="yellow" over="A draft, not a decision" title={found.recommendation ? `AI suggests: ${found.recommendation}` : "The AI has no suggestion"}>
          <p>{found.report?.open_question ? `Still open: ${found.report.open_question}` : "The suggestion rests on claims that passed the check. The decision is yours."}</p>
        </Card>
        <Panel title="Evidence" flush>
          {evidence.map((part) => <Link key={part.view.kind} className="pick" to={`${base}/evidence/${part.view.kind}`}><b>{headline(part.view)}</b><br /><span className="small">{sideOf(part)}</span></Link>)}
        </Panel>
        <Card tone="blue" calm title="What we do not know">
          <ul className="plain stack" style={{ gap: 8 }}><li>What the payments were for. Notes are written by the payer.</li><li>What happened after {at(found.visible_until)}</li></ul>
        </Card>
      </div>
    </div>
  );
}

function DecisionForm() {
  const { found } = useOpened(), decide = useDecide(found.case_id), navigate = useNavigate();
  const draft = found.report?.summary ?? "", names = useNames(found.case_id);
  const [outcome, setOutcome] = useState<Outcome | "">(""), [reason, setReason] = useState(""), [summary, setSummary] = useState(draft);
  const [problem, setProblem] = useState("");
  const mentioned = [...new Set(summary.match(/\bA-\d+\b/g))].filter((id) => names.has(Number(id.slice(2))));
  const done = { onSuccess: () => navigate(`/cases/${found.case_id}`) };
  const ready = (needsOutcome: boolean) => {
    const text = needsOutcome && !outcome ? "Choose what should happen with this case." : reason.trim().length < MIN_REASON ? "Write a short reason, so others can follow your decision." : "";
    setProblem(text);
    if (text) document.getElementById(needsOutcome && !outcome ? "escalate" : "reason")?.focus();
    return !text;
  };
  const save = (event: FormEvent) => {
    event.preventDefault();
    if (!ready(true) || !outcome) return;
    const same = outcome === found.recommendation && summary.trim() === draft.trim();
    decide.mutate({ action: same ? "approve" : "edit", reason: reason.trim(), outcome, summary: summary.trim() || draft }, done);
  };
  return (
    <form className="panel stack" style={{ padding: 20, gap: 24 }} onSubmit={save} noValidate>
      <fieldset>
        <legend><h2>What should happen with this case?</h2></legend>
        <div className="stack" style={{ gap: 8 }}>
          {(["escalate", "monitor", "close"] as const).map((value) => (
            <label key={value} className="option">
              <input id={value} type="radio" name="outcome" value={value} checked={outcome === value} onChange={() => { setOutcome(value); setProblem(""); }} />
              <span><b>{OUTCOMES[value].name}</b><br /><span className="dim">{OUTCOMES[value].what}</span></span>
            </label>
          ))}
        </div>
      </fieldset>
      <div>
        <label className="name" htmlFor="reason">Your reason</label>
        <textarea id="reason" className="field" rows={4} maxLength={2000} aria-describedby="reason-help" value={reason} onChange={(event) => setReason(event.target.value)} />
        <p id="reason-help" className="small" style={{ marginTop: 6 }}>Saved in the case history with your name and the time</p>
      </div>
      <div>
        <label className="name" htmlFor="summary">Report</label>
        <textarea id="summary" className="field" rows={6} maxLength={5000} value={summary} onChange={(event) => setSummary(event.target.value)} />
        {mentioned.length > 0 && <p className="small" style={{ marginTop: 6 }}>{mentioned.map((id) => `${id} is ${names.get(Number(id.slice(2)))}`).join(", ")}</p>}
      </div>
      {(problem || decide.isError) && <p role="alert" className="wrong">{problem || decide.error?.message}</p>}
      <div className="row">
        <button type="submit" className="btn main" disabled={decide.isPending}>{decide.isPending ? "Saving" : "Save decision"}</button>
        <button type="button" className="btn side" disabled={decide.isPending} onClick={() => ready(false) && decide.mutate({ action: "reject", reason: reason.trim() }, done)}>Reject the draft</button>
      </div>
      <p className="small">Rejecting throws the draft away and puts the case back in the queue. It also needs a reason.</p>
    </form>
  );
}
