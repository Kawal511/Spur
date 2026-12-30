import { Link } from "react-router-dom";
import { useRuns } from "../api/hooks";
import { Dots, Failed, Loading, Panel, Table, Title } from "../components/ui";
import { here, OUTCOMES, seconds } from "../lib/format";

const STATES = { queued: "In the queue", running: "Working", awaiting_review: "Ready for you", completed: "Decided", failed: "Failed" };

export function Runs() {
  const runs = useRuns();
  return (
    <>
      <header style={{ marginBottom: 20 }}><Title>Agents</Title><p className="dim" style={{ marginTop: 4 }}>Every investigation, newest first. Open one to see how the agents worked.</p></header>
      {runs.isPending ? <Loading what="the investigations" /> : runs.isError ? <Failed error={runs.error} again={() => void runs.refetch()} />
        : !runs.data.length ? <Panel title="No agent has worked yet"><p>Choose a case on the <Link to="/">home page</Link> and press Investigate.</p></Panel> : (
          <Panel title="Investigations" flush>
            <Table name="Investigations" head={["Case", "Now", "Who", "Started", "Time", "Claims that passed", "Suggests"]} numbers={[4, 5]} keys={runs.data.map((run) => run.run_id)}
              rows={runs.data.map((run) => {
                const busy = run.status === "queued" || run.status === "running";
                return [
                  <><Link to={`/cases/${run.case_id}/agents`}>{run.name ?? `Case ${run.case_id}`}</Link><br /><span className="small">Case {run.case_id}</span></>,
                  <span className="nowrap">{STATES[run.status]}{busy && <Dots />}</span>, run.system === "team" ? "Agent team" : "One agent",
                  <span className="nowrap">{here(run.created_at)}</span>, busy || run.seconds === null ? "" : seconds(run.seconds), busy ? "" : `${run.passed} of ${run.claims}`,
                  run.recommendation ? OUTCOMES[run.recommendation].name : busy ? "" : "Nothing",
                ];
              })} />
          </Panel>
        )}
    </>
  );
}
