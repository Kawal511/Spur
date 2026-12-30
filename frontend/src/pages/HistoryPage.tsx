import { useHistory } from "../api/hooks";
import { ClaimText, useNames } from "../components/evidence";
import { Failed, Loading, Panel, Table } from "../components/ui";
import { count, here } from "../lib/format";
import { useOpened } from "./CaseFrame";

export function HistoryPage() {
  const { found } = useOpened(), history = useHistory(found.case_id), names = useNames(found.case_id);
  if (history.isPending) return <Loading what="the history" />;
  if (history.isError) return <Failed error={history.error} again={() => void history.refetch()} />;
  if (!history.data.length) return <Panel title="History"><p>Nothing has happened in this case yet.</p></Panel>;
  return (
    <Panel title="History" sub={`${count(history.data.length, "event")}, newest first. Entries are only added, never changed.`} flush>
      <Table name="History of this case" head={["Time", "What happened", "Who"]} keys={history.data.map((e) => e.event_id).reverse()}
        rows={[...history.data].reverse().map((event) => [
          <span className="nowrap">{here(event.happened_at)}</span>,
          <><ClaimText text={event.message} names={names} />{typeof event.detail.reason === "string" && <><br /><span className="small">Reason: {event.detail.reason}</span></>}
            {typeof event.detail.question === "string" && <><br /><span className="small">{event.detail.question}</span></>}</>,
          event.username ?? "Spur",
        ])} />
    </Panel>
  );
}
