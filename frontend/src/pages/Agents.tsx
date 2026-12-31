import { Link } from "react-router-dom";
import type { CaseDetail, Run } from "../api/client";
import { useEvidence, useRun } from "../api/hooks";
import { Bubble, Turn, Working } from "../components/conversation";
import { useNames } from "../components/evidence";
import { Card, caseName, Dots, Failed, Loading, Pairs, Panel, CaseTitle } from "../components/ui";
import { atWork, conversation, PACE, rolesOf, timeline } from "../lib/conversation";
import { count, seconds } from "../lib/format";
import { useFollow, usePlay } from "../lib/play";
import { useCaseId, useCaseOr } from "./CaseFrame";

export function Agents() {
  const id = useCaseId(), { found, instead } = useCaseOr(id), run = useRun(id);
  if (!found) return instead;
  return (
    <>
      <div className="crumbs"><Link to="/">Home</Link> / <Link to={`/cases/${id}`}>Case {id}</Link></div>
      <header className="between" style={{ margin: "4px 0 20px" }}>
        <div><CaseTitle id={id} page={`Agents at work on ${caseName(found)}`}>Agents at work on {caseName(found)}</CaseTitle>
          <p className="dim" style={{ marginTop: 4 }}>Real steps, shown slowly enough to follow. You see what each agent did, not its private thoughts.</p></div>
        {found.report && <div className="row"><Link className="btn side" to={`/cases/${id}`}>Back to the case</Link><Link className="btn main" to={`/cases/${id}/ask`}>Ask the agent</Link></div>}
      </header>
      {run.isPending ? <Loading what="the conversation" /> : run.isError ? <Failed error={run.error} again={() => void run.refetch()} />
        : run.data ? <Conversation key={run.data.run_id} run={run.data} found={found} />
          : <Card tone="blue" calm title="No agent has worked on this case yet"><p><Link to={`/cases/${id}`}>Go to the case</Link> and press Investigate.</p></Card>}
    </>
  );
}

function Conversation({ run, found }: { run: Run; found: CaseDetail }) {
  const evidence = useEvidence(found.case_id), names = useNames(found.case_id);
  const working = run.status === "queued" || run.status === "running";
  const turns = timeline(conversation(run, evidence.data ?? []));
  const end = turns.at(-1)?.end ?? 0, play = usePlay(end, working, working);
  const { box, onScroll, again } = useFollow(play.moving || working);
  const { clock } = play, checkedAt = turns.filter((turn) => turn.message.role === "Check").map((turn) => turn.talk);
  const current = turns.find((turn) => clock < turn.end), caughtUp = clock >= end;
  const active = caughtUp ? atWork(run) : current ? [current.message.role] : [];
  const step = current && clock < current.talk ? current.message.work[Math.max(0, Math.floor((clock - current.start) / PACE.work))] : null;
  const text = run.status === "failed" ? "The investigation stopped because of an error" : caughtUp && run.waiting && working ? run.waiting
    : run.status === "queued" && caughtUp ? "Waiting for a free agent" : step ?? (current ? "Writing to the team" : working ? "Thinking about the evidence" : "The draft is ready for you");
  const states = rolesOf(run).map((role) => {
    const mine = turns.filter((turn) => turn.message.role === role);
    return { role, state: active.includes(role) ? "Working" : mine.length && mine.every((turn) => clock >= turn.end) ? "Done" : working || clock < end ? "Waiting" : "Not needed" };
  });
  const models = run.models.filter((use) => !use.cached), time = models.reduce((sum, use) => sum + use.milliseconds, 0) / 1000;
  return (
    <div className="cols live">
      <section className="panel" aria-label="Team conversation">
        <div className="panel-head" style={{ borderBottom: "1px solid var(--line)" }}><h2>Team conversation</h2></div>
        <div className="talk" ref={box} onScroll={onScroll} tabIndex={0} role="region" aria-label="Messages">
          {turns.filter((turn) => clock >= turn.start).map((turn, i) => {
            const check = checkedAt.find((time) => time > turn.start) ?? checkedAt.at(-1);
            return <Turn key={turn.message.key + i} timed={turn} clock={clock} names={names} checked={check !== undefined && clock >= check} />;
          })}
          {caughtUp && working && active.map((role) => <Bubble key={role} role={role} tag="Working now" look={role === "Check" || role === "Routine checks" ? "code" : "ai"}><Working steps={[run.waiting ?? "Reading the evidence and writing"]} /></Bubble>)}
          {!turns.length && !active.length && <p className="dim">{run.status === "failed" ? "The run stopped before the first message." : <>The first message appears here<Dots /></>}</p>}
        </div>
      </section>
      <div className="stack">
        <section className="card ink first" aria-label="Now">
          <span style={{ color: "#D5D7DA" }}>{active.length ? `${active.join(", ")} ${active.length > 1 || active[0]?.endsWith("checks") ? "are" : "is"} working` : working ? "In the queue" : run.status === "failed" ? "Stopped" : "Finished"}</span>
          <p className="now-text" role="status">{text}</p>
          <div className="bar" aria-hidden="true"><i style={{ width: `${end ? Math.min(100, (100 * clock) / end) : 0}%` }} /></div>
          <div className="row">
            {(!working || !caughtUp) && turns.length > 0 && <button type="button" className="btn main little" onClick={() => { again(); play.toggle(); }}>{play.done ? "Watch it happen" : play.on ? "Pause" : "Continue"}</button>}
            {!caughtUp && <button type="button" className="btn side little" onClick={play.showAll}>Show all</button>}
            {!caughtUp && <button type="button" className="btn side little" aria-pressed={play.fast} onClick={play.faster}>{play.fast ? "Normal speed" : "3 times faster"}</button>}
          </div>
        </section>
        <Panel title="Team" sub={run.system === "team" ? "Many parts to look at, so a team works on it" : "A simple case, so one agent works on it"} flush>
          <ul className="team plain">{states.map(({ role, state }) => <li key={role} className={state === "Working" ? "active" : state === "Done" ? "over" : undefined}><span>{role}</span><span className="nowrap">{state}{state === "Working" && <Dots />}</span></li>)}</ul>
        </Panel>
        <Panel title="Time and models">
          <Pairs rows={[
            ["Whole run", run.seconds === null || working ? "Not finished" : seconds(run.seconds)], ["AI models at work", seconds(time)], ["AI calls", models.length], ["Tool calls", run.tools.length],
            ["Text read by the AI", count(models.reduce((sum, use) => sum + use.input_tokens, 0), "token")], ["Models", [...new Set(models.map((use) => use.model.split("/").at(-1)))].join(", ") || "None yet"],
          ]} />
        </Panel>
      </div>
    </div>
  );
}
