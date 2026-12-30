import type { Kind, Outcome, Pattern, Payment, RiskWord, Status } from "../api/client";

/** Payment times have no time zone. Reading them all as UTC keeps every difference exact. */
export function moment(text: string): Date {
  return new Date(/Z|[+-]\d\d:\d\d$/.test(text) ? text : `${text}Z`);
}

const format = (options: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", ...options });
const DAY = format({ day: "numeric", month: "long" });
const SHORT = format({ day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const FULL = format({ day: "numeric", month: "long", year: "numeric" });
const HERE = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });

export const day = (text: string) => DAY.format(moment(text));
export const fullDay = (text: string) => FULL.format(moment(text));
export const at = (text: string) => SHORT.format(moment(text));
export const here = (text: string) => HERE.format(new Date(text));
export const hoursBetween = (from: string, to: string) => (moment(to).getTime() - moment(from).getTime()) / 3_600_000;
export const hours = (value: number) => `${value.toFixed(1)} hours`;
export const seconds = (value: number) => (value < 10 ? `${value.toFixed(1)} s` : `${Math.round(value).toLocaleString("en-US")} s`);

export function usd(value: number): string {
  return value > 0 && value < 1 ? "under $1" : `$${Math.round(value).toLocaleString("en-US")}`;
}
export const number = (value: number) => value.toLocaleString("en-US");
export const total = (payments: Payment[]) => payments.reduce((sum, payment) => sum + payment.about_usd, 0);
export const count = (value: number, one: string, many = `${one}s`) => `${value.toLocaleString("en-US")} ${value === 1 ? one : many}`;
export const percent = (value: number | null | undefined) => (value == null ? "Unknown" : `${(100 * value).toFixed(1)}%`);
const WORDS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"];
export const word = (value: number) => WORDS[value] ?? String(value);
export const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

export const PATTERNS: Record<Pattern, { name: string; what: string; normal: string }> = {
  passed: {
    name: "Passed on",
    what: "An account receives money and sends on a similar amount within 72 hours",
    normal: "Payroll, rent and suppliers are often paid soon after money comes in. Check who was paid, and why.",
  },
  collected: {
    name: "Collected",
    what: "Several accounts pay the same account",
    normal: "Shops, landlords and clubs collect money from many people every day. Check if the senders look like customers.",
  },
  back: {
    name: "Came back",
    what: "The money returns to an account it came from, after at least three payments",
    normal: "Companies in one group lend money to each other and get it back. Check if the owners belong together.",
  },
  spread: {
    name: "Spread out",
    what: "One account pays several other accounts",
    normal: "Paying wages or suppliers looks the same. Check if the receivers look like staff or suppliers.",
  },
  split: {
    name: "Split and joined",
    what: "Money is split over several accounts and meets again at one account",
    normal: "A group of companies with one owner may move money like this. Check who owns the accounts in the middle.",
  },
  none: {
    name: "No pattern",
    what: "The model flagged these payments, but our rules found no known pattern",
    normal: "A first payment to a new partner is often just new business. Look at the reasons the model gave.",
  },
};
export const PATTERN_ORDER: Pattern[] = ["passed", "collected", "back", "spread", "split", "none"];

export const KINDS: Record<Kind, { step: string; matters: string; explains: string }> = {
  split: {
    step: "Split and joined",
    matters: "Splitting money hides its size and its path. When the parts meet again at one account, chance is less likely.",
    explains: PATTERNS.split.normal,
  },
  loop: {
    step: "Came back",
    matters: "Money that travels in a circle has no clear business purpose. It can make old money look like new income.",
    explains: PATTERNS.back.normal,
  },
  collected: {
    step: "Collected",
    matters: "Many small senders and one receiver can hide where a large sum came from.",
    explains: PATTERNS.collected.normal,
  },
  spread: {
    step: "Spread out",
    matters: "Sending money to many accounts makes it harder to follow.",
    explains: PATTERNS.spread.normal,
  },
  held: {
    step: "Passed on",
    matters: "An account that only passes money on may exist to hide where the money came from.",
    explains: PATTERNS.passed.normal,
  },
  in_out: {
    step: "In and out",
    matters: "When most of the money leaves again quickly, the account may be used only as a stop on the way.",
    explains: "A small balance is normal for a business that pays its bills on time.",
  },
  before_after: {
    step: "What changed",
    matters: "A sudden change can mean that an account is now used for something else.",
    explains: "Seasons, a large order or a new customer also change how an account is used.",
  },
  amounts: {
    step: "Payments",
    matters: "An unusual amount, or the first payment to someone new, deserves a question.",
    explains: "New business starts with a first payment, and invoices can be large.",
  },
  customers: {
    step: "Who they are",
    matters: "The payments should fit the customer's trade and size.",
    explains: "A long history with the bank makes a fake account less likely, but it does not explain the payments.",
  },
  watchlist: {
    step: "Watchlist",
    matters: "A match needs a check by a person. It is never proof of identity.",
    explains: "Many people share a name. Compare the birth year before you conclude anything.",
  },
  flagged: {
    step: "Flagged payments",
    matters: "The risk model found these payments unusual.",
    explains: "The model is wrong for some payments. That is why a person decides.",
  },
};

export const RISKS: Record<RiskWord, string> = { high: "High", medium: "Medium", low: "Low" };
export const OUTCOMES: Record<Outcome, { name: string; what: string }> = {
  escalate: { name: "Escalate", what: "Send it on as suspected laundering" },
  monitor: { name: "Monitor", what: "Keep watching these accounts" },
  close: { name: "Close", what: "There is an innocent explanation" },
};
export const STATUSES: Record<Status, string> = {
  new: "Not investigated", queued: "Waiting for an agent", investigating: "Agents at work",
  awaiting_review: "Ready for your decision", deciding: "Saving the decision", closed: "Closed",
  monitoring: "Monitored", escalated: "Escalated", failed: "The investigation failed",
};
export const AGENTS: Record<string, string> = {
  "routine checks": "Routine checks", planner: "Planner", "money trail": "Money trail", behaviour: "Behaviour",
  customer: "Customer", defence: "Defence", investigator: "Investigator", "Pattern rules": "Pattern rules",
};
export const agentName = (agent: string) => AGENTS[agent.replace(/ specialist$/, "")] ?? sentence(agent);
