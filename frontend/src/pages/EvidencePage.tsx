import { Link, useParams } from "react-router-dom";
import { ClaimText, Figure, headline, isTable, PaymentTable, sideOf, stanceName, useNames } from "../components/evidence";
import { Card, Panel } from "../components/ui";
import { agentName, count, KINDS } from "../lib/format";
import { useOpened } from "./CaseFrame";

export function EvidencePage() {
  const { found, evidence } = useOpened(), { kind } = useParams();
  const names = useNames(found.case_id);
  const at = evidence.findIndex((part) => part.view.kind === kind), part = evidence[at];
  const base = `/cases/${found.case_id}`;
  if (!part) return <Card tone="blue" calm title="This evidence is not here"><p>The case may have a new investigation. <Link to={base}>Go to the overview</Link></p></Card>;
  const { view, claims } = part, about = KINDS[view.kind], next = evidence[at + 1], before = evidence[at - 1];
  const figure = <Figure view={view} names={names} />, why = <p className="because"><b>{view.why.split(",")[0]}</b>,{view.why.split(",").slice(1).join(",")}. Our rules chose this view from the evidence.</p>;
  const suspicious = claims.some((claim) => claim.stance === "suspicious");
  return (
    <div className="cols">
      <div className="stack">
        <Panel title={headline(view)} sub={`Evidence ${at + 1} of ${evidence.length}, ${sideOf(part).toLowerCase()}`} flush={isTable(view)}>
          {figure}{isTable(view) ? <div style={{ padding: "0 20px 18px" }}>{why}</div> : why}
        </Panel>
        {claims.length > 0 ? (
          <Panel title="What the agents say about it" sub="Each claim was compared with the records">
            <ul className="claims plain">
              {claims.map((claim) => <li key={claim.number}><span><ClaimText text={claim.claim} names={names} /></span><span className="small">{agentName(claim.agent)}, {stanceName(claim.stance).toLowerCase()}</span></li>)}
            </ul>
          </Panel>
        ) : <Card tone="blue" calm title="No agent wrote about this shape"><p>Our pattern rules found it. A shape alone proves nothing, so look at the payments yourself.</p></Card>}
        {view.payments.length > 0 && <Panel title="The payments behind it" flush><PaymentTable name="The payments behind this evidence" payments={view.payments} /></Panel>}
      </div>
      <div className="stack">
        {suspicious ? <Card tone="red" calm title="Why it matters"><p>{about.matters}</p></Card> : <Panel title="Why it matters"><p>{about.matters}</p></Panel>}
        <Card tone="blue" calm title="What could explain it"><p>{about.explains}</p>{view.payments.some((p) => p.note) && <p style={{ marginTop: 10 }}>Anyone who pays can write a note, so a note proves nothing.</p>}</Card>
        <Panel title="How it was checked">
          <dl className="pairs">
            <div><dt>Found by</dt><dd>{part.found_by.map(agentName).join(", ")}</dd></div>
            <div><dt>Claims that passed the check</dt><dd>{claims.length}</dd></div>
            <div><dt>Rests on</dt><dd>{view.payments.length ? count(view.payments.length, "payment") : count(view.accounts.length || view.facts.length, "record")}</dd></div>
          </dl>
        </Panel>
        <div className="row">
          {next ? <Link className="btn main" to={`${base}/evidence/${next.view.kind}`}>Next evidence</Link>
            : found.report && <Link className="btn main" to={`${base}/decide`}>{found.status === "awaiting_review" ? "Go to the decision" : "See the decision"}</Link>}
          <Link className="btn side" to={before ? `${base}/evidence/${before.view.kind}` : base}>Back</Link>
        </div>
      </div>
    </div>
  );
}
