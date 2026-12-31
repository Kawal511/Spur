import { Fragment, type ReactNode } from "react";
import type { Evidence, Finding, Payment, View } from "../api/client";
import { useEvidence, useGraph } from "../api/hooks";
import { at, count, fullDay, hoursBetween, hours, sentence, usd, word } from "../lib/format";
import { Amounts, Fan, Held, InOut, Loop, relay, Split } from "./drawings";
import { Pairs, Table, type Cell } from "./ui";

/** Owner names by account number, from the case and from all its evidence. */
export function useNames(id: number): Map<number, string> {
  const graph = useGraph(id), evidence = useEvidence(id);
  return new Map([
    ...(evidence.data ?? []).flatMap((part) => part.view.accounts.map((one) => [one.account_id, one.owner] as const)),
    ...(graph.data?.accounts ?? []).map((one) => [one.account_id, one.owner] as const),
  ]);
}

/** Claims name accounts by number. People read names, so the number moves into a tooltip. */
export function ClaimText({ text, names }: { text: string; names: Map<number, string> }) {
  const parts = text.split(/(\b[AT]-\d+\b)/);
  return <>{parts.map((part, i) => <Fragment key={i}>{i % 2 ? readable(part, names) : part}</Fragment>)}</>;
}

function readable(id: string, names: Map<number, string>): ReactNode {
  const number = Number(id.slice(2));
  if (id.startsWith("T-")) return `payment ${number}`;
  const name = names.get(number);
  return name ? <span title={`Account ${number}`}>{name}</span> : `account ${number}`;
}

const SIDES: Record<Finding["stance"], string> = {
  suspicious: "Points to laundering", innocent: "Points to an innocent reason", neutral: "For neither side",
};
export const sideOf = (part: Evidence): string => {
  if (!part.claims.length) return "Not judged by the agents";
  const stances = new Set(part.claims.map((claim) => claim.stance));
  if (stances.has("suspicious")) return stances.has("innocent") ? "Points to both sides" : SIDES.suspicious;
  return stances.has("innocent") ? SIDES.innocent : SIDES.neutral;
};
export const stanceName = (stance: Finding["stance"]) => SIDES[stance];

const hubOf = (payments: Payment[], side: "from_account_id" | "to_account_id") => {
  const seen = new Map<number, number>();
  for (const p of payments) seen.set(p[side], (seen.get(p[side]) ?? 0) + 1);
  const best = [...seen].sort((a, b) => b[1] - a[1])[0]?.[0];
  return payments.find((p) => p[side] === best);
};

/** The headline of a page is written by our code from the records, not by the AI. */
export function headline(view: View): string {
  const { payments, facts } = view, first = payments[0], last = payments.at(-1);
  const one = facts[0]?.facts ?? {};
  switch (view.kind) {
    case "split": {
      const from = new Set(payments.map((p) => p.from_account_id));
      const middle = new Set(payments.map((p) => p.to_account_id).filter((account) => from.has(account))).size;
      const source = payments.find((p) => !payments.some((q) => q.to_account_id === p.from_account_id));
      const sink = payments.find((p) => !from.has(p.to_account_id));
      return source && sink ? `${word(middle)} accounts got money from ${source.from_owner} and paid ${sink.to_owner}` : "Money was split and joined again";
    }
    case "loop": return `The money came back after ${count(payments.length, "payment")}`;
    case "collected": {
      const hub = hubOf(payments, "to_account_id");
      const senders = new Set(payments.filter((p) => p.to_account_id === hub?.to_account_id).map((p) => p.from_account_id)).size;
      return hub ? `${word(senders)} accounts paid ${hub.to_owner}` : "Many accounts paid the same one";
    }
    case "spread": {
      const hub = hubOf(payments, "from_account_id");
      const receivers = new Set(payments.filter((p) => p.from_account_id === hub?.from_account_id).map((p) => p.to_account_id)).size;
      return hub ? `${hub.from_owner} paid ${word(receivers).toLowerCase()} accounts` : "One account paid many others";
    }
    case "held": {
      const pair = relay(payments);
      if (!pair) return "The payments behind this claim";
      const same = Math.abs(pair.incoming.about_usd - pair.outgoing.about_usd) < 1;
      return `${pair.incoming.to_owner} sent ${same ? "the same" : "a similar"} amount on after ${hours(hoursBetween(pair.incoming.occurred_at, pair.outgoing.occurred_at))}`;
    }
    case "in_out": return "Money in compared with money out";
    case "before_after": return "Before and after the first flagged payment";
    case "amounts": return payments.length === 1 && first ? `${first.from_owner} paid ${first.to_owner} ${usd(first.about_usd)}` : `${count(payments.length, "payment")} from ${first ? at(first.occurred_at) : ""} to ${last ? at(last.occurred_at) : ""}`;
    case "customers": return view.accounts.length === 1 ? `Who ${view.accounts[0]?.owner} is` : `${word(view.accounts.length)} customers side by side`;
    case "watchlist": return Number(one.possible_matches) ? `${one.possible_matches} possible matches on the watchlist` : "No owner is on the watchlist";
    case "flagged": return "The payments that the risk model flagged";
  }
}

const CHANGES = [
  ["Payments out", "payments_out", String], ["Sent, about", "about_usd_out", usd], ["Paid how many accounts", "receivers", String],
  ["Payments in", "payments_in", String], ["Received, about", "about_usd_in", usd], ["Paid by how many accounts", "senders", String],
  ["Typical payment, about", "typical_payment_usd", usd],
] as const;

function Changes({ view, names }: { view: View; names: Map<number, string> }) {
  return (
    <div className="stack">
      {view.facts.map((set, i) => {
        const show = (key: string, print: (value: number) => string) => (typeof set.facts[key] === "number" ? print(set.facts[key]) : "Nothing");
        const name = names.get(set.account_id ?? 0) ?? "This account";
        return (
          <div key={i}>
            <h3 style={{ padding: "0 20px 6px" }}>{name}</h3>
            <Table name={`${name}, before and since the first flagged payment`} head={["", "Before", "Since"]} numbers={[1, 2]}
              rows={CHANGES.map(([label, key, print]) => [label, show(`${key}_before`, print), show(`${key}_since`, print)])} />
          </div>
        );
      })}
    </div>
  );
}

function Customers({ view }: { view: View }) {
  const rows: [string, (one: View["accounts"][number]) => Cell][] = [
    ["Trade", (one) => one.sector], ["Legal form", (one) => one.kind], ["Turnover", (one) => sentence(one.size)], ["Segment", (one) => one.segment],
    ["Bank", (one) => one.bank], ["Customer since", (one) => one.customer_since ? fullDay(one.customer_since) : "Unknown"], ["Accounts of this owner", (one) => one.owner_accounts],
  ];
  const shown = view.accounts.slice(0, 4);
  return (
    <>
      <Table name="Customer records" head={["", ...shown.map((one) => one.owner)]} rows={rows.map(([name, value]) => [name, ...shown.map(value)])} />
      {view.accounts.length > shown.length && <p className="small" style={{ padding: "0 20px 12px" }}>Shows 4 of {view.accounts.length} customers.</p>}
    </>
  );
}

/** The generative part: the kind of evidence decides what is drawn, and the records fill it in. */
export function Figure({ view, names }: { view: View; names: Map<number, string> }) {
  switch (view.kind) {
    case "split": return <Split payments={view.payments} />;
    case "loop": return <Loop payments={view.payments} />;
    case "collected": return <Fan payments={view.payments} into />;
    case "spread": return <Fan payments={view.payments} into={false} />;
    case "held": return <Held payments={view.payments} />;
    case "amounts": return <Amounts payments={view.payments} />;
    case "in_out": return <InOut view={view} names={names} />;
    case "before_after": return <Changes view={view} names={names} />;
    case "customers": return <Customers view={view} />;
    case "watchlist": case "flagged": return <Facts view={view} />;
  }
}

const FACTS: Record<string, [string, (value: unknown) => string]> = {
  owners_checked: ["Owners checked", String], possible_matches: ["Possible matches", String], alerts: ["Flagged payments", String],
  accounts: ["Accounts", String], alerted_about_usd: ["Flagged money, about", (value) => usd(Number(value))],
  highest_risk_percent: ["Highest risk", (value) => `${value}%`], earlier_payments_between_sides: ["Earlier payments between the two", String],
  matching_payments: ["Payments found", String],
};
function Facts({ view }: { view: View }) {
  const rows = view.facts.flatMap((set) => Object.entries(set.facts)).filter(([key]) => key in FACTS);
  return rows.length ? <Pairs rows={rows.map(([key, value]) => [FACTS[key]![0], FACTS[key]![1](value)])} /> : <p>This claim rests on the list of flagged payments.</p>;
}

/** Tables fill their panel to the edge, drawings keep a margin. */
export const isTable = (view: View) => view.kind === "before_after" || view.kind === "customers";

export function PaymentTable({ name, payments, marked = false }: { name: string; payments: Payment[]; marked?: boolean }) {
  return (
    <Table name={name} head={["Time", "From", "To", "Amount", "Paid", "Flagged", "Note"]} numbers={[3, 4]} keys={payments.map((p) => p.transaction_id)}
      on={marked ? payments.flatMap((p, i) => (p.is_alert ? [i] : [])) : []}
      rows={payments.map((p) => [
        <span className="nowrap">{at(p.occurred_at)}</span>, p.from_owner, p.from_account_id === p.to_account_id ? "Itself" : p.to_owner, usd(p.about_usd),
        `${Number(p.paid).toLocaleString("en-US", { maximumFractionDigits: 6 })} ${p.paid_currency}`, p.is_alert ? "Yes" : "No", p.note ?? "None",
      ])} />
  );
}
