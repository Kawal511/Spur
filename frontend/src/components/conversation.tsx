import type { ReactNode } from "react";
import type { Finding } from "../api/client";
import { PACE, type Timed } from "../lib/conversation";
import { ClaimText, Figure, headline, isTable } from "./evidence";
import { Dots } from "./ui";

const ICONS: Record<string, string> = {
  "Routine checks": "M5 12.5l4.5 4.5L19 7", Planner: "M4 6h16M4 12h10M4 18h7", "Money trail": "M4 19c6 0 3-14 9-14h7M16 1l4 4-4 4",
  Behaviour: "M5 20v-6M12 20V4M19 20v-9", Customer: "M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M4 21c0-4 3.6-7 8-7s8 3 8 7",
  Defence: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z", Check: "M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13M15.5 15.5L21 21",
  Judge: "M12 3v18M5 21h14M5 7h14M5 7l-3 7h6zM19 7l-3 7h6z", "Report writer": "M6 3h9l4 4v14H6zM9 12h7M9 16h7", Investigator: "M4 19c6 0 3-14 9-14h7M16 1l4 4-4 4",
};

export function Bubble({ role, tag, look, children }: { role: string; tag: string; look: "ai" | "code" | "result"; children: ReactNode }) {
  return (
    <article className="msg in">
      <span className={`ava ${look}`} aria-hidden="true">
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={ICONS[role] ?? ICONS.Planner} /></svg>
      </span>
      <div style={{ minWidth: 0 }}><b>{role}</b> <span className="small">{tag}</span>{children}</div>
    </article>
  );
}

/** Steps one below the other. Only the last one is still going on. */
export function Working({ steps }: { steps: string[] }) {
  return <ul className="work plain">{steps.map((step, i) => <li key={i} className={i === steps.length - 1 ? "now" : undefined}>{step}{i === steps.length - 1 && <Dots />}</li>)}</ul>;
}

export function Turn({ timed, clock, checked, names }: { timed: Timed; clock: number; checked: boolean; names: Map<number, string> }) {
  const { message, start, talk, extras } = timed;
  if (clock < talk) {
    return <Bubble {...message}><Working steps={message.work.slice(0, Math.floor((clock - start) / PACE.work) + 1)} /></Bubble>;
  }
  const typed = clock >= extras ? message.say : message.say.slice(0, Math.floor((clock - talk) / PACE.letter));
  const asks = message.asks.slice(0, clock >= extras ? Math.floor((clock - extras) / PACE.ask) + 1 : 0);
  const after = extras + message.asks.length * PACE.ask;
  return (
    <Bubble {...message}>
      <p className="said"><ClaimText text={typed} names={names} /></p>
      {asks.length > 0 && <ul className="asks plain">{asks.map((ask) => <li key={ask.to} className="in"><b>To {ask.to}</b><br /><ClaimText text={ask.text} names={names} /></li>)}</ul>}
      {clock >= after && message.claims.length > 0 && <ul className="claims plain" style={{ marginTop: 10 }}>{message.claims.map((claim) => <Claim key={claim.number} claim={claim} checked={checked} names={names} />)}</ul>}
      {clock >= after + PACE.claims && message.views.map((part) => (
        <section key={part.view.kind} className="gen in" aria-label={headline(part.view)}>
          <div className="gen-head"><div><b>{headline(part.view)}</b><br /><span className="small">{part.view.why}</span></div></div>
          <div className={`gen-body${isTable(part.view) ? " flush" : ""}`}><Figure view={part.view} names={names} /></div>
        </section>
      ))}
      <details className="did"><summary>What it did, {message.work.length} {message.work.length === 1 ? "step" : "steps"}</summary><ul className="plain">{message.work.map((step, i) => <li key={i}>{step}</li>)}</ul></details>
    </Bubble>
  );
}

function Claim({ claim, checked, names }: { claim: Finding; checked: boolean; names: Map<number, string> }) {
  const [word, sign, color] = !checked ? ["Not checked yet", "M7 1.5a5.5 5.5 0 1 0 .01 0M7 4v3.3l2.2 1.3", "var(--text-3)"]
    : claim.verified ? ["Passed", "M2 7.5l3.2 3L12 3.5", "var(--ink)"] : ["Refused", "M3 3l8 8M11 3l-8 8", "var(--red-text)"];
  return (
    <li className="in">
      <span><ClaimText text={claim.claim} names={names} />{checked && claim.problem && <><br /><span style={{ color: "var(--red-text)", fontSize: 15 }}><ClaimText text={claim.problem} names={names} /></span></>}</span>
      <span className="row nowrap" style={{ gap: 6, color, fontWeight: 600, fontSize: 15, alignSelf: "flex-start" }}>
        <svg aria-hidden="true" width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="2"><path d={sign} /></svg>{word}
      </span>
    </li>
  );
}
