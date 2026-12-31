import { Link } from "react-router-dom";
import type { CaseDetail } from "../api/client";
import { useGraph, useInvestigate } from "../api/hooks";
import { Trace, TraceKey } from "../components/drawings";
import { ClaimText, headline, PaymentTable, sideOf, useNames } from "../components/evidence";
import { Card, Failed, Loading, Pairs, Panel, Table } from "../components/ui";
import { at, count, here, hours, hoursBetween, OUTCOMES, total, usd } from "../lib/format";
import { useOpened } from "./CaseFrame";

export function Overview() {
  const { found, evidence } = useOpened();
  const graph = useGraph(found.case_id), names = useNames(found.case_id);
  const payments = graph.data?.payments ?? [];
  const reasons = new Map<string, number>();
  for (const alert of found.alert_list) for (const reason of alert.reasons) reasons.set(reason, (reasons.get(reason) ?? 0) + 1);
  const accounts = (graph.data?.accounts ?? []).map((one) => {
    const came = payments.filter((p) => p.to_account_id === one.account_id), left = payments.filter((p) => p.from_account_id === one.account_id);
    const first = came[0], last = left.at(-1);
    return { ...one, in: total(came), out: total(left), held: first && last && last.occurred_at >= first.occurred_at ? hoursBetween(first.occurred_at, last.occurred_at) : null };
  }).sort((a, b) => b.in + b.out - a.in - a.out);
  return (
    <div className="cols">
      <div className="stack">
        <Panel title="Money trace" extra={<TraceKey />}>
          {graph.isPending ? <Loading what="payments" /> : graph.isError ? <Failed error={graph.error} again={() => void graph.refetch()} /> : (
            <><p style={{ marginBottom: 16, maxWidth: 680 }}>{found.key_fact}. The flagged payments come to {usd(found.flagged_usd ?? 0)}.</p><Trace payments={payments} names={names} /></>
          )}
        </Panel>
        {accounts.length > 0 && (
          <Panel title="Accounts in this case" sub="Counts only the payments drawn above" flush>
            <Table name="Accounts in this case" head={["Account", "Received", "Sent on", "First in to last out"]} numbers={[1, 2, 3]} keys={accounts.map((one) => one.account_id)}
              rows={accounts.map((one) => [<>{one.owner}<br /><span className="small">{one.bank}</span></>, usd(one.in), usd(one.out), one.held === null ? "Does not apply" : hours(one.held)])} />
          </Panel>
        )}
        {payments.length > 0 && <Panel title="Payments" sub={count(payments.length, "payment")} extra={<span className="small">Yellow rows are flagged</span>} flush><PaymentTable name="Payments in this case" payments={payments} marked /></Panel>}
      </div>
      <div className="stack">
        <State found={found} first={evidence[0]?.view.kind} />
        {evidence.length > 0 && (
          <Panel title="Evidence" flush>
            {evidence.map((part) => {
              const side = sideOf(part);
              return (
                <Link key={part.view.kind} className="pick" to={`/cases/${found.case_id}/evidence/${part.view.kind}`}>
                  <b>{headline(part.view)}</b><br />
                  <span className="small" style={side.startsWith("Points to laundering") ? { color: "var(--red-text)" } : undefined}>{side}</span>
                </Link>
              );
            })}
          </Panel>
        )}
        <Panel title="Why the model flagged it" sub={`Reasons, counted over ${count(found.alert_list.length, "flagged payment")}`}>
          <Pairs rows={[...reasons].sort((a, b) => b[1] - a[1]).slice(0, 5).map(([reason, times]) => [reason, `${times} of ${found.alert_list.length}`])} />
        </Panel>
        <Panel title="Good to know"><Pairs rows={[["The data ends", at(found.visible_until)],
          ...(found.synthetic ? [["Customer details", "Synthetic"] as [string, string]] : []),
          ...(found.score_is_chance ? [] : [["Risk score", "Counts warning signs, not a chance of laundering"] as [string, string]])]} /></Panel>
      </div>
    </div>
  );
}

/** What this case needs now, for each state that a case can be in. */
function State({ found, first }: { found: CaseDetail; first?: string | undefined }) {
  const investigate = useInvestigate(found.case_id), names = useNames(found.case_id);
  const base = `/cases/${found.case_id}`;
  if (found.status === "new" || found.status === "failed") {
    return (
      <Card tone="yellow" title={found.status === "failed" ? "The investigation failed" : "Nobody has looked at this case yet"} over={found.status === "failed" ? "Nothing is lost" : "Next step"}>
        <p>{found.status === "failed" ? "The agents stopped because of an error. You can start again." : "The agents read the payments, check their claims and write a draft for you."}</p>
        {investigate.isError && <p role="alert" className="wrong" style={{ marginTop: 10 }}>{investigate.error.message}</p>}
        <button type="button" className="btn dark" style={{ marginTop: 16 }} disabled={investigate.isPending} onClick={investigate.begin}>{investigate.isPending ? "Starting" : "Investigate"}</button>
      </Card>
    );
  }
  if (found.status === "queued" || found.status === "investigating") {
    return (
      <Card tone="ink" title={found.status === "queued" ? "Waiting for an agent" : "The agents are at work"}>
        <p>You can watch each step, or do something else. The draft waits for you here.</p>
        <Link className="btn main" style={{ marginTop: 16 }} to={`${base}/agents`}>Watch them work</Link>
      </Card>
    );
  }
  if (found.status === "awaiting_review") {
    return (
      <Card tone="yellow" over="A draft, not a decision" title={found.recommendation ? `AI suggests: ${found.recommendation}` : "The AI has no suggestion"}>
        <p><ClaimText text={found.report?.summary ?? ""} names={names} /></p>
        {found.report?.notices.map((notice) => <p key={notice} style={{ marginTop: 10 }}><b>Note:</b> {notice}</p>)}
        <div className="row" style={{ marginTop: 16 }}>
          {first && <Link className="btn dark" to={`${base}/evidence/${first}`}>Check the evidence</Link>}
          <Link className="btn side" to={`${base}/decide`}>Decide</Link>
        </div>
      </Card>
    );
  }
  if (found.status === "deciding" || !found.decision) return <Card tone="ink" title="Saving the decision"><p>This takes a few seconds.</p></Card>;
  const { decision } = found;
  return (
    <Card tone="ink" over="Decided" title={decision.outcome ? OUTCOMES[decision.outcome].name : "The draft was rejected"}>
      <p>{decision.reason}</p><p style={{ marginTop: 10 }}>{decision.username}, {here(decision.decided_at)}</p>
    </Card>
  );
}
