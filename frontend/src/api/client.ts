import type { components } from "./schema";

type Schemas = components["schemas"];
export type Case = Schemas["CaseSummary"];
export type CaseDetail = Schemas["CaseDetail"];
export type CasePage = Schemas["CasePage"];
export type Counts = Schemas["Counts"];
export type Home = Schemas["Home"];
export type Graph = Schemas["Graph"];
export type Payment = Schemas["PaymentView"];
export type Evidence = Schemas["Evidence"];
export type View = Schemas["View"];
export type Finding = Schemas["FindingView"];
export type Run = Schemas["RunView"];
export type RunSummary = Schemas["RunSummary"];
export type Question = Schemas["QuestionView"];
export type Decision = Schemas["DecisionInput"];
export type HistoryEvent = Schemas["EventView"];
export type Results = Schemas["Results"];
export type Me = Schemas["SignedIn"];
export type User = Schemas["User"];
export type NewUser = Schemas["NewUser"];
export type Pattern = NonNullable<Case["pattern"]>;
export type RiskWord = Case["risk_word"];
export type Status = Case["status"];
export type Outcome = NonNullable<Case["recommendation"]>;
export type Kind = View["kind"];

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

let csrfToken = "";
let signedOut = () => {};

/** Changes to data need a token that only our own page knows. */
export function rememberToken(token: string): void {
  csrfToken = token;
}

export function onSignedOut(action: () => void): void {
  signedOut = action;
}

/** Call the API. An error always carries a sentence that can be shown to a person. */
export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  let answer: Response;
  try {
    answer = await fetch(`/api${path}`, {
      method,
      headers: {
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        ...(method === "GET" ? {} : { "X-CSRF-Token": csrfToken }),
      },
      body: body === undefined ? null : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "Spur cannot be reached. Check your connection, then try again.");
  }
  if (answer.status === 204) return undefined as T;
  const content: unknown = await answer.json().catch(() => null);
  if (answer.ok) return content as T;
  if (answer.status === 401 && !path.startsWith("/auth")) signedOut();
  throw new ApiError(answer.status, problem(content));
}

function problem(content: unknown): string {
  const detail = (content as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return "Something you typed is too short, too long or not allowed.";
  return "Something went wrong. Try again in a moment.";
}

export function query(values: Record<string, string | number | null | undefined>): string {
  const used = Object.entries(values).filter(([, value]) => value !== null && value !== undefined && value !== "");
  return used.length ? `?${new URLSearchParams(used.map(([key, value]) => [key, String(value)]))}` : "";
}
