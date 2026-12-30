import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import axe from "axe-core";
import { MemoryRouter } from "react-router-dom";
import { expect, vi } from "vitest";
import type { CaseDetail, Evidence, Finding, Graph, Payment, Run } from "../api/client";
import { App } from "../App";

export const payment = (id: number, from: number, to: number, at: string, money: number, extra: Partial<Payment> = {}): Payment => ({
  transaction_id: id, occurred_at: at, from_account_id: from, to_account_id: to, paid: String(money), paid_currency: "US Dollar", received: String(money),
  received_currency: "US Dollar", payment_format: "ACH", note: null, is_alert: true, from_owner: `Owner ${from}`, to_owner: `Owner ${to}`, about_usd: money, ...extra,
});
export const claim = (number: number, agent: string, extra: Partial<Finding> = {}): Finding => ({
  number, agent, claim: `A-1 paid A-2 in T-${number}`, stance: "suspicious", evidence: [], computed_values: {}, confidence: 0.9, verified: true, problem: null, ...extra,
});
export const PAYMENTS = [payment(1, 1, 2, "2022-09-07T12:27:00", 6959), payment(2, 2, 3, "2022-09-08T10:02:00", 6959)];
const step = (event_id: number, name: string, message: string, questions = {}) => ({ event_id, step: name, message, questions, happened_at: `2026-12-31T10:00:0${event_id}Z` });

export const RUN: Run = {
  run_id: "r1", case_id: 7, name: "Owner 1", system: "team", status: "awaiting_review", created_at: "2026-12-31T10:00:00Z", started_at: "2026-12-31T10:00:00Z", seconds: 73,
  claims: 3, passed: 2, recommendation: "escalate", summary: "A-2 passed the money on.", waiting: null,
  steps: [
    step(1, "prepare", "Read the alerts"), step(2, "plan-1", "Planned the work", { customer: "Who owns A-2?" }), step(3, "customer-1", "The customer specialist wrote 1 claim"),
    step(4, "defence-1", "The defence looked for innocent reasons"), step(5, "verify-0", "Checked 3 claims against the records: 2 passed"), step(6, "report", "Wrote a draft report"),
  ],
  tools: [
    { number: 1, agent: "routine checks", tool: "case_overview", text: "Reading the flagged payments of the case", called_at: "2026-12-31T10:00:00Z" },
    { number: 2, agent: "planner", tool: "list_payments", text: "Reading the payments of Owner 2", called_at: "2026-12-31T10:00:01.500Z" },
  ],
  models: [{ agent: "planner", provider: "fake", model: "openai/fake", cached: false, input_tokens: 10, output_tokens: 5, milliseconds: 600, called_at: "2026-12-31T10:00:02Z" }],
  findings: [claim(1, "routine checks"), claim(2, "customer", { stance: "neutral" }), claim(3, "defence", { verified: false, problem: "Uses the word 'all' without proof" })],
};
export const EVIDENCE: Evidence[] = [
  { view: { kind: "held", why: "A time line, because this is about how long the money stayed", payments: PAYMENTS, accounts: [], facts: [] }, claims: [claim(1, "routine checks")], found_by: ["routine checks"] },
];
export const CASE: CaseDetail = {
  case_id: 7, status: "awaiting_review", risk_percent: 99.7, risk_word: "high", alerts: 2, accounts: 3, first_alert_at: "2022-09-07T12:27:00", last_alert_at: "2022-09-08T10:02:00",
  recommendation: "escalate", name: "Owner 1", pattern: "passed", key_fact: "Held the money for 21.6 hours", flagged_usd: 13918, size: 2, hours: 21.6, run_id: "r1", system: "team",
  models: [], usage: { model_calls: 1, input_tokens: 10, output_tokens: 5 }, alert_list: [{ transaction_id: 1, risk_percent: 99.7, reasons: ["First payment"] }], decision: null,
  report: { version: 1, written_by: "AI agent", is_draft: true, recommendation: "escalate", open_question: null, summary: "A-2 passed the money on.", notices: [], created_at: "2026-12-31T10:00:06Z" },
  visible_until: "2022-09-09T10:02:00", disclaimer: "",
};
const GRAPH: Graph = { accounts: [1, 2, 3].map((id) => ({ account_id: id, in_case: true, owner: `Owner ${id}`, bank: "Bank", kind: "Partnership" })), payments: PAYMENTS };
const ANSWERS: Record<string, unknown> = {
  "/auth/me": { username: "ana", role: "analyst", csrf_token: "token" }, "/cases/7": CASE, "/cases/7/graph": GRAPH, "/cases/7/evidence": EVIDENCE, "/cases/7/run": RUN, "/cases/7/audit": [],
  "/cases/7/questions": [], "/overview": { ready: [CASE], ready_total: 1, statuses: { awaiting_review: 1 }, last_run: RUN },
  "/counts": { days: ["2022-09-08"], groups: [{ pattern: "passed", risk: "high", cases: 1 }] }, "/cases": { total: 1, cases: [CASE] }, "/runs": [RUN],
  "/results": { model_version: "m", payments: 10, laundering: 1, models: [{ key: "hybrid", name: "Hybrid", pr_auc: 0.68, precision: 0.59, recall: 0.62 }], decisions: { total: 0, approved: 0, edited: 0, rejected: 0 }, note: "Test" },
};

export type Sent = { path: string; body: unknown; token: string | null };
/** Open the real app at an address, with prepared answers in place of the server. */
export function open(path: string, changes: Record<string, unknown> = {}): { sent: Sent[] } {
  const sent: Sent[] = [], answers = { ...ANSWERS, ...changes };
  vi.stubGlobal("EventSource", class { addEventListener() {} close() {} });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    const [where = ""] = url.replace("/api", "").split("?");
    if (init.method !== "GET") sent.push({ path: where, body: JSON.parse(String(init.body ?? "null")), token: new Headers(init.headers).get("X-CSRF-Token") });
    const found = answers[init.method === "GET" ? where : `${init.method} ${where}`];
    if (found instanceof Response) return found.clone();
    return Response.json(found ?? { detail: "Not here" }, { status: found === undefined ? 404 : 200 });
  }));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
  return { sent };
}

/** Colours cannot be measured without a real browser, so that one rule is checked by hand. */
export async function expectAccessible(): Promise<void> {
  const result = await axe.run(document.body, { rules: { "color-contrast": { enabled: false } } });
  expect(result.violations.map((one) => `${one.id}: ${one.nodes[0]?.html}`)).toEqual([]);
}
