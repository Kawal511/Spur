import { Link, useSearchParams } from "react-router-dom";
import type { Pattern, RiskWord } from "../api/client";
import { useCases, useCounts } from "../api/hooks";
import { CaseChart } from "../components/drawings";
import { Card, caseName, Choice, Failed, Loading, Risk, statusName, Title } from "../components/ui";
import { count, number, PATTERN_ORDER, PATTERNS, RISKS, usd } from "../lib/format";
import { tally } from "./HomePage";

const SIZE = 8;
const ORDERS = { risk: "Highest risk", amount: "Largest amount", fastest: "Shortest time held", newest: "Newest", oldest: "Oldest" };

export function Cases() {
  const [chosen, setChosen] = useSearchParams();
  const pattern = (chosen.get("pattern") ?? "") as Pattern | "", risk = (chosen.get("risk") ?? "") as RiskWord | "";
  const order = chosen.get("order") ?? "risk", page = Math.max(0, Number(chosen.get("page")) || 0);
  const choose = (values: Record<string, string>) => {
    const next = new URLSearchParams(chosen);
    if (!("page" in values)) next.delete("page");
    for (const [key, value] of Object.entries(values)) value ? next.set(key, value) : next.delete(key);
    setChosen(next);
  };
  const counts = useCounts({});
  const cases = useCases({ pattern, risk }, order, SIZE, page * SIZE);
  const about = pattern ? PATTERNS[pattern] : null, total = cases.data?.total ?? 0;
  return (
    <>
      <div className="crumbs"><Link to="/">Home</Link> / Cases</div>
      <header style={{ margin: "4px 0 20px" }}>
        <Title page={about?.name ?? "All cases"}>{about?.name ?? "All cases"}</Title>
        <p className="dim" style={{ marginTop: 4 }}>{about?.what ?? "Flagged payments that belong together form one case"}</p>
      </header>
      <div style={{ marginBottom: 16 }}>
        <Choice label="Pattern" value={pattern} choose={(value) => choose({ pattern: value, risk: "" })}
          options={[{ value: "", name: "All patterns" }, ...PATTERN_ORDER.map((key) => ({ value: key, name: PATTERNS[key].name }))]} />
      </div>
      {about && <div style={{ marginBottom: 20 }}><Card tone="blue" calm title="This can be normal"><p>{about.normal}</p></Card></div>}
      <div className="between" style={{ marginBottom: 12, gap: "8px 24px" }}>
        <Choice label="Risk" value={risk} choose={(value) => choose({ risk: value })}
          options={[{ value: "", name: `All ${number(tally(counts.data, pattern))}` }, ...(["high", "medium", "low"] as const).map((value) => ({ value, name: `${RISKS[value]} ${number(tally(counts.data, pattern, value))}` }))]} />
        <div className="row"><label htmlFor="order" className="dim">Sort by</label>
          <select id="order" className="field" value={order} onChange={(event) => choose({ order: event.target.value })}>
            {Object.entries(ORDERS).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
          </select></div>
      </div>
      {cases.isPending ? <Loading what="cases" /> : cases.isError ? <Failed error={cases.error} again={() => void cases.refetch()} /> : (
        <>
          <ul className="two plain">
            {cases.data.cases.map((found) => (
              <li key={found.case_id}>
                <Link className="panel box" to={`/cases/${found.case_id}`}>
                  <span style={{ minWidth: 0 }}>
                    <b>{caseName(found)}</b><br /><span className="small">Case {found.case_id}, {statusName(found).toLowerCase()}</span>
                    <span style={{ display: "block", margin: "12px 0" }}>{found.key_fact}<br /><span className="dim">{usd(found.flagged_usd ?? 0)} in {count(found.alerts, "flagged payment")}</span></span>
                    <Risk percent={found.risk_percent} word={found.risk_word} />
                  </span>
                  <CaseChart found={found} />
                </Link>
              </li>
            ))}
          </ul>
          <div className="between" style={{ marginTop: 16 }}>
            <span className="dim" role="status">{total === 0 ? "No case fits. Choose another pattern or risk." : `Showing ${page * SIZE + 1} to ${Math.min((page + 1) * SIZE, total)} of ${number(total)}`}</span>
            <div className="row">
              {page > 0 && <button type="button" className="btn side" onClick={() => choose({ page: String(page - 1) })}>Previous {SIZE}</button>}
              {(page + 1) * SIZE < total && <button type="button" className="btn side" onClick={() => choose({ page: String(page + 1) })}>Next {SIZE} cases</button>}
            </div>
          </div>
        </>
      )}
    </>
  );
}
