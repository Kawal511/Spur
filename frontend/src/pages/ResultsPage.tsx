import { useResults } from "../api/hooks";
import { Card, Failed, Loading, Pairs, Panel, Table, Title } from "../components/ui";
import { percent } from "../lib/format";

export function ResultsPage() {
  const results = useResults();
  const title = <header style={{ marginBottom: 20 }}><Title>Results</Title><p className="dim" style={{ marginTop: 4 }}>How well the parts of Spur work, measured and stored</p></header>;
  if (results.isPending) return <>{title}<Loading what="the results" /></>;
  if (results.isError) return <>{title}<Failed error={results.error} again={() => void results.refetch()} /></>;
  const { models, payments, laundering, decisions, note } = results.data, best = models.find((model) => model.used);
  const ranked = [...models].sort((a, b) => b.pr_auc - a.pr_auc);
  return (
    <>
      {title}
      <div className="cols">
        <div className="stack">
          {ranked.length > 0 ? (
            <Panel title="Risk models compared" sub={`PR-AUC, from 0 to 1. ${note}`}>
              {ranked.map((model) => (
                <div className="brow" key={model.key}><span>{model.name}{model.used && " (used by Spur)"}</span><i aria-hidden="true" style={{ width: `${100 * model.pr_auc}%`, background: model.used ? "var(--ink)" : "#A9ACA6" }} /><b>{model.pr_auc.toFixed(3)}</b></div>
              ))}
            </Panel>
          ) : <Panel title="Risk models"><p>{results.data.model_version ? note : "No model has been tested yet."}</p></Panel>}
          {ranked.length > 0 && <Panel title="Precision and recall" flush><Table name="Precision and recall" head={["Model", "Precision", "Recall", "PR-AUC"]} numbers={[1, 2, 3]} rows={ranked.map((model) => [model.name, percent(model.precision), percent(model.recall), model.pr_auc.toFixed(3)])} /></Panel>}
        </div>
        <div className="stack">
          {best && best.precision !== null && best.recall !== null && (
            <Card tone="ink" title={`${Math.round(100 * best.precision)} of 100 flagged payments were laundering`} over="Risk model">
              <p>It found {Math.round(100 * best.recall)} of every 100 laundering payments, in {payments?.toLocaleString("en-US")} payments with {laundering?.toLocaleString("en-US")} laundering ones.</p>
            </Card>
          )}
          <Card tone="blue" calm title="The agents have no final result yet"><p>Their final exam has not been run. Its numbers appear here afterwards, and nothing is estimated before that.</p></Card>
          <Panel title="What people decided">
            {decisions.total ? <Pairs rows={[["Decisions", decisions.total], ["Draft approved", decisions.approved], ["Draft changed", decisions.edited], ["Draft rejected", decisions.rejected]]} /> : <p>Nobody has decided a case yet.</p>}
          </Panel>
        </div>
      </div>
    </>
  );
}
