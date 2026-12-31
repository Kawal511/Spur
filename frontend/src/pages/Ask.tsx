import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import type { CaseDetail, Question } from "../api/client";
import { isOpen, useAsk, useQuestions } from "../api/hooks";
import { Mark } from "../components/Shell";
import { Working } from "../components/conversation";
import { ClaimText, Figure, headline, isTable, PaymentTable, useNames } from "../components/evidence";
import { Card, caseName, Failed, Loading, Panel, CaseTitle } from "../components/ui";
import { at, count, seconds } from "../lib/format";
import { useFollow, usePlay } from "../lib/play";
import { useCaseId, useCaseOr } from "./CaseFrame";

const IDEAS = ["Where did the money go?", "How long did the money stay?", "Who owns these accounts?", "What changed after the first flagged payment?", "Is there an innocent explanation?", "Is anyone on the watchlist?"];
const LETTER = 14;

export function Ask() {
  const id = useCaseId(), { found, instead } = useCaseOr(id);
  if (!found) return instead;
  return (
    <>
      <div className="crumbs"><Link to="/">Home</Link> / <Link to={`/cases/${id}`}>Case {id}</Link></div>
      <header className="between" style={{ margin: "4px 0 20px" }}>
        <div><CaseTitle id={id} page={`Ask about ${caseName(found)}`}>Ask about {caseName(found)}</CaseTitle><p className="dim" style={{ marginTop: 4 }}>You see each step, and the evidence decides how the answer is drawn</p></div>
        <Link className="btn side" to={`/cases/${id}`}>Back to the case</Link>
      </header>
      {found.report ? <Chat found={found} /> : <Card tone="blue" calm title="Investigate this case first"><p>The agent answers only from evidence that was collected and checked. <Link to={`/cases/${id}`}>Go to the case</Link></p></Card>}
    </>
  );
}

function Chat({ found }: { found: CaseDetail }) {
  const questions = useQuestions(found.case_id), ask = useAsk(found.case_id);
  const [text, setText] = useState(""), [sent, setSent] = useState("");
  const list = questions.data ?? [], last = list.at(-1), open = last !== undefined && isOpen(last);
  const watched = useRef(new Set<number>());
  if (last && open) watched.current.add(last.question_id);
  const { box, onScroll, again } = useFollow(true);
  const busy = open || ask.isPending;
  useEffect(() => { if (last?.question === sent) setSent(""); }, [last, sent]);
  const send = (question: string) => {
    if (busy || question.trim().length < 5) return;
    again();
    setSent(question.trim());
    setText("");
    ask.mutate(question.trim(), { onError: () => { setText(question); setSent(""); } });
  };
  const steps = last && open ? stepsOf(last) : [];
  const asked = new Set(list.map((one) => one.question));
  return (
    <div className="cols live">
      <section className="panel" aria-label="Conversation">
        <div className="talk" style={{ height: 560 }} ref={box} onScroll={onScroll} tabIndex={0} role="region" aria-label="Messages">
          {questions.isPending ? <Loading what="your questions" /> : questions.isError ? <Failed error={questions.error} again={() => void questions.refetch()} />
            : !list.length && !sent ? <p className="dim" style={{ maxWidth: 560 }}>Ask your first question. The agent uses only the evidence of this case, and a second AI model checks each statement before you see it.</p>
              : list.map((one) => <Exchange key={one.question_id} question={one} found={found} fresh={watched.current.has(one.question_id)} />)}
          {sent && last?.question !== sent && <><div className="me in"><span className="sr">You asked: </span>{sent}</div><Answer><Working steps={["Sending your question"]} /></Answer></>}
        </div>
        <form className="ask-form" onSubmit={(event: FormEvent) => { event.preventDefault(); send(text); }}>
          <div className="ideas" role="group" aria-label="Suggested questions">
            {IDEAS.filter((idea) => !asked.has(idea)).slice(0, 3).map((idea) => <button key={idea} type="button" className="idea" disabled={busy} onClick={() => send(idea)}>{idea}</button>)}
          </div>
          <div className="ask-line">
            <label className="sr" htmlFor="question">Your question</label>
            <input id="question" className="field" autoComplete="off" maxLength={500} placeholder="Ask about payments, times, notes or customers" value={text} onChange={(event) => setText(event.target.value)} />
            <button type="submit" className="btn main" disabled={busy || text.trim().length < 5}>Ask</button>
          </div>
          {ask.isError && <p role="alert" className="wrong" style={{ marginTop: 10 }}>{ask.error.message}</p>}
        </form>
      </section>
      <div className="stack">
        <section className="card ink first" aria-label="Now">
          <span style={{ color: "#D5D7DA" }}>{busy ? "The agent is working" : "The agent is ready"}</span>
          <p className="now-text" role="status">{busy ? steps.at(-1) ?? "Sending your question" : "Ask the next question"}</p>
        </section>
        <Card tone="blue" calm title="The numbers come from the database"><p>The AI names the evidence. Our code picks a fitting view and draws it from the records, so the AI cannot invent a number in a chart.</p></Card>
        <Panel title="What it cannot answer"><ul className="plain stack" style={{ gap: 12 }}><li>What happened after {at(found.visible_until)}</li><li>What a payment was really for</li><li>Anything about other cases</li></ul></Panel>
      </div>
    </div>
  );
}

/** The steps that really happened so far: each finished AI call is recorded with its time. */
export function stepsOf(question: Question): string[] {
  if (question.status === "queued") return [question.notices.at(-1) ?? "Waiting for the agent"];
  const done = question.steps.map((step) => `${step.agent === "case answers" ? "Wrote a first answer" : "Checked each statement"} with ${step.model.split("/").at(-1)}, ${seconds(step.milliseconds / 1000)}`);
  if (question.status !== "answering") return ["Read the evidence of this case", ...done];
  return ["Reading the evidence of this case", ...done, ...(question.steps.length ? [question.steps.at(-1)?.agent === "case answers" ? "A second AI model checks each statement" : "Saving the answer"] : [])];
}

function Answer({ children }: { children: React.ReactNode }) {
  return <article className="msg in"><span className="ava result" aria-hidden="true" style={{ overflow: "hidden" }}><Mark /></span><div style={{ minWidth: 0 }}><b>Spur agent</b>{children}</div></article>;
}

function Exchange({ question, found, fresh }: { question: Question; found: CaseDetail; fresh: boolean }) {
  return (
    <>
      <div className="me in"><span className="sr">You asked: </span>{question.question}</div>
      <Answer>{isOpen(question) ? <Working steps={stepsOf(question)} /> : <Reply question={question} found={found} fresh={fresh} />}</Answer>
    </>
  );
}

function Reply({ question, found, fresh }: { question: Question; found: CaseDetail; fresh: boolean }) {
  const names = useNames(found.case_id), text = question.answer ?? "I could not answer this because of an error. Please ask again.";
  const { clock } = usePlay(text.length * LETTER + 300, fresh, false);
  const [flat, setFlat] = useState(false), { view } = question, steps = stepsOf(question);
  for (const one of view?.accounts ?? []) names.set(one.account_id, one.owner);
  return (
    <>
      <details className="did"><summary>What I did, {count(steps.length, "step")}</summary><ul className="plain">{steps.map((step, i) => <li key={i}>{step}</li>)}</ul></details>
      <p className="said"><ClaimText text={text.slice(0, clock === Infinity ? undefined : Math.floor(clock / LETTER))} names={names} /></p>
      {view && clock >= text.length * LETTER && (
        <section className="gen in" aria-label={headline(view)}>
          <div className="gen-head"><div><b>{headline(view)}</b><br /><span className="small">{view.why}</span></div>
            {view.payments.length > 0 && !isTable(view) && <button type="button" className="btn side little" onClick={() => setFlat(!flat)}>{flat ? "Show as picture" : "Show as table"}</button>}</div>
          {flat ? <PaymentTable name={headline(view)} payments={view.payments} /> : <div className={`gen-body${isTable(view) ? " flush" : ""}`}><Figure view={view} names={names} /></div>}
        </section>
      )}
      {clock >= text.length * LETTER && question.notices.map((notice) => <p key={notice} className="small" style={{ marginTop: 10 }}><ClaimText text={notice} names={names} /></p>)}
    </>
  );
}
