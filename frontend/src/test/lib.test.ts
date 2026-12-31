import { describe, expect, it } from "vitest";
import { mostOf, relay } from "../components/drawings";
import { headline, sideOf } from "../components/evidence";
import { atWork, conversation, timeline } from "../lib/conversation";
import { hoursBetween, usd } from "../lib/format";
import { claim, EVIDENCE, payment, PAYMENTS, RUN } from "./helpers";

describe("the conversation", () => {
  const talk = conversation(RUN, EVIDENCE);

  it("tells the recorded steps in order", () => {
    expect(talk.map((one) => one.role)).toEqual(["Routine checks", "Planner", "Customer", "Defence", "Check", "Judge"]);
    expect(talk[0]!.work).toEqual(["Reading the flagged payments of the case"]);
    expect(talk[1]!.work).toContain("Reading the payments of Owner 2");
    expect(talk[1]!.asks).toEqual([{ to: "Customer", text: "Who owns A-2?" }]);
    expect(talk[2]!.claims.map((one) => one.number)).toEqual([2]);
    expect(talk[5]!.say).toBe("I suggest: escalate. A-2 passed the money on.");
  });

  it("never moves an earlier turn when a new step or claim arrives", () => {
    const early = timeline(conversation({ ...RUN, steps: RUN.steps.slice(0, 3), findings: [], claims: 0, passed: 0 }, []));
    const late = timeline(talk);
    early.slice(1).forEach((turn, i) => expect(turn.end - turn.start).toBe(late[i + 1]!.end - late[i + 1]!.start));
  });

  it("knows who is at work", () => {
    const after = (count: number) => atWork({ ...RUN, status: "running", steps: RUN.steps.slice(0, count) });
    expect([0, 1, 2, 3, 4, 5].map(after)).toEqual([["Routine checks"], ["Planner"], ["Customer"], ["Defence"], ["Check"], ["Judge"]]);
    expect(atWork(RUN)).toEqual([]);
  });
});

describe("evidence", () => {
  it("finds the pair with the closest amounts, in the right order", () => {
    const pair = relay([...PAYMENTS, payment(3, 2, 4, "2022-09-08T11:00:00", 100), payment(4, 2, 5, "2022-09-01T10:00:00", 6959)]);
    expect([pair?.incoming.transaction_id, pair?.outgoing.transaction_id]).toEqual([1, 2]);
    expect(relay([PAYMENTS[1]!, payment(9, 9, 9, "2022-09-09T00:00:00", 1)])).toBeNull();
  });

  it("writes headlines from the records", () => {
    expect(headline(EVIDENCE[0]!.view)).toBe("Owner 2 sent the same amount on after 21.6 hours");
    const split = [payment(1, 1, 2, "2022-09-01T01:00:00", 5), payment(2, 1, 3, "2022-09-01T02:00:00", 5), payment(3, 2, 9, "2022-09-01T03:00:00", 5), payment(4, 3, 9, "2022-09-01T04:00:00", 5)];
    expect(headline({ kind: "split", why: "", payments: split, accounts: [], facts: [] })).toBe("Two accounts got money from Owner 1 and paid Owner 9");
  });

  it("says when the claims disagree", () => {
    const part = (stances: ("suspicious" | "innocent" | "neutral")[]) => sideOf({ ...EVIDENCE[0]!, claims: stances.map((stance, i) => claim(i, "x", { stance })) });
    expect(part(["suspicious", "innocent"])).toBe("Points to both sides");
    expect(part([])).toBe("Not judged by the agents");
    expect(part(["neutral"])).toBe("For neither side");
  });
});

it("reads payment times without a time zone", () => {
  expect(hoursBetween("2022-03-27T00:30:00", "2022-03-27T03:30:00")).toBe(3);
  expect(usd(0.4)).toBe("under $1");
  expect(usd(20780959)).toBe("$20,780,959");
});

it("never rounds a share up to all of the money", () => {
  const parts = [{ name: "A", money: 1_000_000 }, { name: "B", money: 1 }, { name: "C", money: 1 }];
  expect(mostOf(parts)).toEqual({ name: "A", share: "More than 99.9%" });
  expect(mostOf(parts.slice(0, 2))).toBeNull();
});
