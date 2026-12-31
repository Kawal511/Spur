import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { CASE, EVIDENCE, expectAccessible, open, payment, RUN } from "./helpers";

const signedOut = Response.json({ detail: "Please sign in." }, { status: 401 });

describe("every page", () => {
  it.each([
    ["/", "1 case is ready for your decision"], ["/cases?pattern=passed", "Passed on"], ["/cases/7", "Owner 1"], ["/cases/7/evidence/held", "Owner 1"], ["/cases/7/decide", "Owner 1"],
    ["/cases/7/history", "Owner 1"], ["/cases/7/agents", "Agents at work on Owner 1"], ["/cases/7/ask", "Ask about Owner 1"], ["/agents", "Agents"], ["/results", "Results"], ["/nowhere", "This page does not exist"],
  ])("%s opens and is accessible", async (path, title) => {
    open(path);
    const heading = await screen.findByRole("heading", { level: 1, name: title });
    await waitFor(() => expect(screen.queryByText(/^Loading/)).toBeNull());
    expect(document.activeElement).toBe(heading);
    await expectAccessible();
  });
});

describe("signing in", () => {
  it("shows what is wrong, then opens the app", async () => {
    const user = userEvent.setup();
    open("/", { "/auth/me": signedOut, "POST /auth/login": Response.json({ detail: "The username or password is wrong. Try again." }, { status: 401 }) });
    await user.type(await screen.findByLabelText("Username"), "ana");
    await user.type(screen.getByLabelText("Password"), "wrong{Enter}");
    expect((await screen.findByRole("alert")).textContent).toBe("The username or password is wrong. Try again.");
    expect(document.activeElement).toBe(screen.getByLabelText("Password"));
    await expectAccessible();
  });

  it("switches to the app after the right password", async () => {
    const user = userEvent.setup();
    open("/", { "/auth/me": signedOut, "POST /auth/login": { username: "ana", role: "analyst", csrf_token: "new" } });
    await user.type(await screen.findByLabelText("Username"), "ana");
    await user.type(screen.getByLabelText("Password"), "right{Enter}");
    await screen.findByRole("heading", { level: 1, name: "1 case is ready for your decision" });
  });

  it("goes back to the sign-in page when the session has ended", async () => {
    open("/", { "/overview": signedOut });
    await screen.findByRole("heading", { name: "Sign in" });
  });

  it("sends an analyst home from the people page", async () => {
    open("/people");
    await screen.findByRole("heading", { level: 1, name: "1 case is ready for your decision" });
  });

  it("shows an administrator only the people page", async () => {
    open("/cases/7", { "/auth/me": { username: "root", role: "admin", csrf_token: "t" }, "/users": [{ user_id: 1, username: "root", role: "admin", active: true }, { user_id: 2, username: "ana", role: "analyst", active: true }] });
    await screen.findByRole("heading", { level: 1, name: "People" });
    expect(await screen.findByRole("button", { name: "Stop sign-in of ana" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Stop sign-in of root" })).toBeNull();
    await expectAccessible();
  });
});

describe("changing the password", () => {
  const change = async (again: string) => {
    const user = userEvent.setup(), { sent } = open("/account", { "POST /auth/password": new Response(null, { status: 204 }) });
    await user.type(await screen.findByLabelText("Current password"), "old password here");
    await user.type(screen.getByLabelText("New password"), "a much better sentence");
    await user.type(screen.getByLabelText("New password again"), again);
    await expectAccessible();
    await user.click(screen.getByRole("button", { name: "Change password" }));
    return sent;
  };

  it("sends both passwords and returns to the sign-in page", async () => {
    const sent = await change("a much better sentence");
    expect(sent).toEqual([{ path: "/auth/password", body: { current: "old password here", new: "a much better sentence" }, token: "token" }]);
    await screen.findByRole("heading", { name: "Sign in" });
  });

  it("stops if the new passwords differ", async () => {
    expect(await change("a much better sentense")).toEqual([]);
    expect(screen.getByRole("alert").textContent).toBe("The two new passwords are different.");
  });
});

describe("deciding", () => {
  const decide = async (work: (user: ReturnType<typeof userEvent.setup>) => Promise<void>) => {
    const user = userEvent.setup(), { sent } = open("/cases/7/decide", { "POST /cases/7/decision": { decision_id: 1, message: "ok" } });
    await screen.findByLabelText("Your reason");
    await work(user);
    await user.click(screen.getByRole("button", { name: "Save decision" }));
    return sent;
  };

  it("asks for an outcome and a reason first", async () => {
    expect(await decide(async () => {})).toEqual([]);
    expect(screen.getByRole("alert").textContent).toBe("Choose what should happen with this case.");
    expect(document.activeElement).toBe(screen.getByRole("radio", { name: /Escalate/ }));
  });

  it("approves an unchanged draft, with the token", async () => {
    const sent = await decide(async (user) => {
      await user.click(screen.getByRole("radio", { name: /Escalate/ }));
      await user.type(screen.getByLabelText("Your reason"), "The amounts match");
    });
    expect(sent).toEqual([{ path: "/cases/7/decision", token: "token", body: { action: "approve", outcome: "escalate", reason: "The amounts match", summary: CASE.report!.summary } }]);
  });

  it("saves another outcome as an edit", async () => {
    const sent = await decide(async (user) => {
      await user.click(screen.getByRole("radio", { name: /Close/ }));
      await user.type(screen.getByLabelText("Your reason"), "This is payroll");
    });
    expect(sent[0]!.body).toMatchObject({ action: "edit", outcome: "close" });
  });

  it("shows what the server says when it refuses", async () => {
    const user = userEvent.setup();
    open("/cases/7/decide", { "POST /cases/7/decision": Response.json({ detail: "This case has no draft waiting for a decision." }, { status: 409 }) });
    await user.type(await screen.findByLabelText("Your reason"), "Not enough evidence");
    await user.click(screen.getByRole("button", { name: "Reject the draft" }));
    expect((await screen.findByRole("alert")).textContent).toBe("This case has no draft waiting for a decision.");
  });
});

describe("the agents", () => {
  it("shows checked and refused claims, with names in place of numbers", async () => {
    open("/cases/7/agents");
    const talk = await screen.findByRole("region", { name: "Messages" });
    await within(talk).findByText("Refused");
    expect(within(talk).getByText("Uses the word 'all' without proof")).toBeTruthy();
    expect(await within(talk).findAllByTitle("Account 2")).not.toHaveLength(0);
    expect(talk.textContent).not.toMatch(/A-\d/);
  });

  it("plays a running case from the start", async () => {
    open("/cases/7/agents", { "/cases/7": { ...CASE, status: "investigating", report: null }, "/cases/7/run": { ...RUN, status: "running", steps: RUN.steps.slice(0, 2), findings: [] } });
    expect(await screen.findByRole("button", { name: "Pause" })).toBeTruthy();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Show all" }));
    expect((await screen.findAllByText("Customer is working"))).toHaveLength(1);
  });
});

it("asks a question and offers no second one while it is open", async () => {
  const user = userEvent.setup(), question = { question_id: 1, question: "Where did the money go?", status: "answering", answer: null, evidence: [], notices: [], username: "ana", asked_at: "2026-12-31T10:00:00Z", answered_at: null, steps: [{ agent: "case answers", model: "openai/gpt", milliseconds: 600 }], view: null };
  const { sent } = open("/cases/7/ask", { "POST /cases/7/questions": { question_id: 1, message: "ok" }, "/cases/7/questions": [question] });
  await waitFor(() => expect(screen.getByRole("status").textContent).toBe("A second AI model checks each statement"));
  expect(screen.getByText(/Wrote a first answer with gpt, 0.6 s/)).toBeTruthy();
  await user.type(screen.getByLabelText("Your question"), "Who owns this?{Enter}");
  expect(sent).toEqual([]);
});

it("goes to the agents after Investigate, and keeps the keyboard position", async () => {
  const user = userEvent.setup();
  const { sent } = open("/cases/7", { "/cases/7": { ...CASE, status: "new", report: null }, "/cases/7/evidence": [], "POST /cases/7/investigate": { run_id: "r1", message: "ok" } });
  await user.click(await screen.findByRole("button", { name: "Investigate" }));
  const heading = await screen.findByRole("heading", { level: 1, name: "Agents at work on Owner 1" });
  expect(document.activeElement).toBe(heading);
  expect(sent.map((one) => one.path)).toEqual(["/cases/7/investigate"]);
});

it.each(["/cases/7", "/cases/7/evidence/held", "/cases/7/decide", "/cases/7/history", "/cases/7/agents", "/cases/7/ask"])("%s shows the case number beside the title", async (path) => {
  open(path);
  const heading = await screen.findByRole("heading", { level: 1 });
  expect(within(heading.parentElement!).getByText("Case 7")).toBeTruthy();
  expect(document.title).toMatch(/^Case 7, /);
});

describe("a chart with lines of very different size", () => {
  const show = (kind: "collected" | "split", payments: ReturnType<typeof payment>[]) =>
    open(`/cases/7/evidence/${kind}`, { "/cases/7/evidence": [{ ...EVIDENCE[0]!, view: { ...EVIDENCE[0]!.view, kind, payments } }] });
  const paid = (id: number, from: number, to: number, money: number) => payment(id, from, to, `2022-09-07T1${id}:00:00`, money);
  const text = () => document.querySelector("main")!.textContent;

  it("names the account behind most of the money and explains the thin lines", async () => {
    show("collected", [paid(1, 1, 9, 20_691_450), paid(2, 2, 9, 21_860), paid(3, 3, 9, 67_649)]);
    await screen.findByText(/drawn wider than their true size/);
    expect(text()).toContain("99.6% of the money came from Owner 1.");
    await expectAccessible();
  });

  it("does the same for money that is split and joined", async () => {
    show("split", [paid(1, 1, 2, 90_000), paid(2, 1, 3, 90), paid(3, 1, 4, 90), paid(4, 2, 9, 90_000), paid(5, 3, 9, 90), paid(6, 4, 9, 90)]);
    await screen.findByText(/drawn wider than their true size/);
    expect(text()).toContain("99.8% of the money went through Owner 2.");
  });

  it("says nothing if the amounts are alike", async () => {
    show("collected", [paid(1, 1, 9, 100), paid(2, 2, 9, 110), paid(3, 3, 9, 120)]);
    await screen.findByRole("img", { name: /received money from 3 accounts/ });
    expect(text()).not.toMatch(/of the money came from|drawn wider/);
  });
});

it("says that no agent judged a shape without filling the page with a box", async () => {
  open("/cases/7/evidence/held", { "/cases/7/evidence": [{ ...EVIDENCE[0]!, claims: [], found_by: ["pattern rules"] }] });
  await screen.findByText(/not judged by the agents/);
  expect(screen.getByText("Claims by the agents").nextSibling?.textContent).toBe("None");
  expect(screen.queryByText("What the agents say about it")).toBeNull();
});
