import type { Evidence, Finding, Run } from "../api/client";
import { count, OUTCOMES, sentence } from "./format";

/** One turn in the team conversation. Everything in it was recorded while the run happened. */
export type Message = {
  key: string; role: string; tag: string; look: "ai" | "code" | "result";
  work: string[]; say: string; asks: { to: string; text: string }[]; claims: Finding[]; writes: boolean; views: Evidence[]; done: boolean;
};
export type Timed = { message: Message; start: number; talk: number; extras: number; end: number };

const ROLES = {
  single: ["Routine checks", "Investigator", "Check", "Report writer"],
  team: ["Routine checks", "Planner", "Money trail", "Behaviour", "Customer", "Defence", "Check", "Judge"],
};
export const rolesOf = (run: Run) => ROLES[run.system];
const SPECIALISTS: Record<string, string> = { "money trail": "Money trail", behaviour: "Behaviour", customer: "Customer" };
const LOOKS: Record<string, string> = {
  "money trail": "Reading where the money came from and went", behaviour: "Comparing the accounts with their own past", customer: "Reading who owns the accounts",
};
const base = (key: string, role: string, tag: string, look: Message["look"] = "ai"): Message =>
  ({ key, role, tag, look, work: [], say: "", asks: [], claims: [], writes: false, views: [], done: true });

/** Turn the recorded steps, tools and claims of a run into a conversation. */
export function conversation(run: Run, evidence: Evidence[]): Message[] {
  const messages: Message[] = [];
  const prepared = run.steps.find((step) => step.step === "prepare");
  const early = (tool: Run["tools"][number]) => !prepared || Date.parse(tool.called_at) <= Date.parse(prepared.happened_at);
  const extra = run.tools.filter((tool) => !early(tool)).map((tool) => tool.text);
  const rounds = run.steps.filter((step) => step.step.startsWith("verify-") || step.step === "verify").map((step) => Number(step.step.split("-")[1] ?? 0));
  const inRound = (number: number, round: number) => number > (rounds[round] ?? 0) && number <= (rounds[round + 1] ?? Infinity);
  const claimsOf = (agent: string, round = 0) => run.findings.filter((claim) => claim.agent === agent && inRound(claim.number, round));
  const used = new Set<Evidence>();
  const viewsOf = (agent: string) => {
    const mine = evidence.filter((part) => !used.has(part) && part.claims[0]?.agent === agent).slice(0, 1);
    mine.forEach((part) => used.add(part));
    return mine;
  };
  for (const step of run.steps) {
    const [name = "", part = "1"] = step.step.split("-"), round = Number(part) - 1;
    if (name === "prepare") {
      const tools = run.tools.filter(early), claims = claimsOf("routine checks");
      messages.push({
        ...base(step.step, "Routine checks", "Code, not AI", "code"), work: tools.map((tool) => tool.text), claims, views: viewsOf("routine checks"),
        say: `I ran ${count(tools.length, "check")}${claims.length ? ` and found ${count(claims.length, "sign")} that you should know` : ". They give the agents their facts"}.`,
      });
    } else if (name === "plan") {
      const asks = Object.entries(step.questions).map(([to, text]) => ({ to: SPECIALISTS[to] ?? sentence(to), text }));
      messages.push({
        ...base(step.step, "Planner", "To the specialists"), work: ["Reading the results of the checks", ...(round === 0 ? extra : [])], asks,
        say: round === 0 ? "I have a question for each of you." : "The answer is not clear yet. Please look again.",
      });
    } else if (name in SPECIALISTS) {
      messages.push({ ...base(step.step, SPECIALISTS[name]!, "To the planner"), work: [LOOKS[name]!, "Writing claims"], writes: true, claims: claimsOf(name, round), views: viewsOf(name), say: `${sentence(step.message.replace(/^The .* specialist wrote/, "I wrote"))} for your question.` });
    } else if (name === "defence") {
      messages.push({ ...base(step.step, "Defence", "Speaks for the customer"), work: ["Reading the claims against the customer", "Looking for innocent reasons"], writes: true, claims: claimsOf("defence", round), say: "I looked for the strongest innocent explanation." });
    } else if (name === "verify") {
      const passed = run.findings.filter((claim) => claim.verified).length;
      if (run.system === "single") messages.push({ ...base("investigator", "Investigator", "To the report writer"), work: ["Reading the results of the checks", ...extra, "Writing claims"], writes: true, claims: claimsOf("investigator"), views: viewsOf("investigator"), say: `I wrote ${count(claimsOf("investigator").length, "claim")}.` });
      messages.push({ ...base(step.step, "Check", "Code, and a second AI model", "code"), work: ["Comparing every number with the records", "Asking a second AI model if each claim follows"], say: `${step.message}. ${passed < run.findings.length ? "The report cannot use the refused ones." : "The report can use all of them."}` });
    } else if (name === "report") {
      const verdict = run.recommendation ? `I suggest: ${OUTCOMES[run.recommendation].name.toLowerCase()}. ` : "I have no suggestion. ";
      messages.push({ ...base(step.step, run.system === "team" ? "Judge" : "Report writer", "To you", "result"), work: ["Weighing the claims that passed", "Writing the draft"], say: `${verdict}${run.summary ?? ""}` });
    }
  }
  return messages;
}

/** Who works right now, for a run that is not finished. */
export function atWork(run: Run): string[] {
  if (run.status === "queued") return [];
  if (run.status !== "running") return [];
  const names = run.steps.map((step) => step.step.split("-")[0]);
  const last = names.at(-1);
  if (!last) return ["Routine checks"];
  if (run.system === "single") return last === "verify" ? ["Report writer"] : last === "report" ? [] : ["Investigator"];
  if (last === "prepare") return ["Planner"];
  const planned = names.lastIndexOf("plan");
  if (planned < 0) return ["Planner"];
  if (last === "verify") return ["Judge"];
  if (last === "defence") return ["Check"];
  if (last === "report") return [];
  const asked = Object.keys(run.steps[planned]!.questions), answered = names.slice(planned + 1);
  const waiting = asked.filter((name) => !answered.includes(name)).map((name) => SPECIALISTS[name] ?? sentence(name));
  return waiting.length ? waiting : ["Defence"];
}

export const PACE = { work: 620, letter: 14, ask: 420, claims: 1200, view: 700, rest: 400 };

/** Give every turn a start and an end, slow enough to read. Later turns never move earlier ones. */
export function timeline(messages: Message[]): Timed[] {
  let clock = 0;
  return messages.map((message) => {
    const start = clock, talk = start + message.work.length * PACE.work;
    const extras = talk + Math.min(message.say.length, 220) * PACE.letter;
    const end = extras + message.asks.length * PACE.ask + (message.writes || message.claims.length ? PACE.claims : 0) + (message.look === "code" || message.writes ? PACE.view : 0);
    clock = end + PACE.rest;
    return { message, start, talk, extras, end };
  });
}
