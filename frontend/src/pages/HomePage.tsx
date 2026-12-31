import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import type { Case, Counts, Pattern, RiskWord } from "../api/client";
import { useCases, useCounts, useHome, useInvestigate } from "../api/hooks";
import { Glyph } from "../components/drawings";
import { Card, caseName, Choice, Failed, Loading, Pairs, Panel, Risk, statusName, suggestion, Table, Title } from "../components/ui";
import { count, day, number, OUTCOMES, PATTERN_ORDER, PATTERNS, RISKS, seconds, usd } from "../lib/format";

const LIMIT = 6;

export function tally(counts: Counts | undefined, pattern: Pattern | "", risk?: RiskWord): number {
  return (counts?.groups ?? []).filter((g) => (!pattern || g.pattern === pattern) && (!risk || g.risk === risk)).reduce((sum, g) => sum + g.cases, 0);
}

export function HomePage() {
  const [chosen, setChosen] = useSearchParams();
  const [limit, setLimit] = useState(LIMIT);
  const pattern = (chosen.get("pattern") ?? "") as Pattern | "", risk = (chosen.get("risk") ?? "") as RiskWord | "";
  const typed = chosen.get("q") ?? "", oneDay = chosen.get("day") ?? "";
  const choose = (values: Record<string, string>) => {
    const next = new URLSearchParams(chosen);
    for (const [key, value] of Object.entries(values)) value ? next.set(key, value) : next.delete(key);
    setLimit(LIMIT);
    setChosen(next, { replace: true });
  };
  const home = useHome();
  const counts = useCounts({ q: typed, day: oneDay });
  const cases = useCases({ q: typed, day: oneDay, pattern, risk }, "risk", limit);
  const strongest = useCases({ status: "new", risk: "high" }, "risk", 1);
  if (home.isPending) return <><Title page="Home">Home</Title><Loading what="your cases" /></>;
  if (home.isError) return <><Title page="Home">Home</Title><Failed error={home.error} again={() => void home.refetch()} /></>;
  const { ready, ready_total: waiting, last_run: last } = home.data;
  const days = counts.data?.days ?? [], high = tally(counts.data, "", "high"), all = tally(counts.data, "");
  const unknown = tally(counts.data, "none", "high");
  const total = cases.data?.total ?? 0;
  return (
    <>
      <header className="hero">
        <div className="hero-main">
          <Title page="Home">{waiting ? `${count(waiting, "case is", "cases are")} ready for your decision` : "No case is waiting for your decision"}</Title>
          {counts.data && (
            <p>
              <button type="button" className="link" onClick={() => choose({ risk: "high", pattern: "" })}>{high.toLocaleString("en-US")} of {count(all, "case")} {high === 1 ? "is" : "are"} high risk</button>.{" "}
              {unknown > 0 && <>In <button type="button" className="link" onClick={() => choose({ risk: "high", pattern: "none" })}>{unknown} of them</button> our rules found no known pattern, so look at those closely.</>}
            </p>
          )}
          <div className="row" role="search">
            <label className="sr" htmlFor="find">Search a name or case number</label>
            <input id="find" type="search" className="field" placeholder="Search a name or case number, such as 174" autoComplete="off" value={typed}
              onChange={(event) => choose({ q: event.target.value, pattern: "", risk: "" })} />
            {days.length > 1 && days.length < 6 && (
              <Choice label="Day of the last flagged payment" value={oneDay} choose={(value) => choose({ day: value })}
                options={[{ value: "", name: "All days" }, ...days.map((value) => ({ value, name: day(value) }))]} />
            )}
          </div>
        </div>
        {ready[0] ? <NextCase found={ready[0]} /> : strongest.data?.cases[0] && <NewCase found={strongest.data.cases[0]} />}
      </header>

      <section className="panel" aria-label="Cases by pattern" style={{ marginBottom: 20 }}>
        <div className="panel-head">
          <div><h2>Cases by pattern</h2><span className="small">Choose what the money did, and see the cases</span></div>
          <span className="key"><span><i style={{ background: "#CF3B14" }} />High risk</span><span><i style={{ background: "#B98900" }} />Medium</span><span><i style={{ background: "#A9ACA6" }} />Low</span></span>
        </div>
        <div className="patterns">
          <div className="pattern-list" role="group" aria-label="Pattern">
            {(["", ...PATTERN_ORDER] as (Pattern | "")[]).map((key) => (
              <button key={key} type="button" className="pattern" aria-pressed={key === pattern} onClick={() => choose({ pattern: key, risk: "" })}>
                {key ? <Glyph pattern={key} /> : <AllGlyph />}
                <span><b>{key ? PATTERNS[key].name : "All cases"}</b><br /><span className="small">{number(tally(counts.data, key, "high"))} high risk</span></span>
                <span className="total">{number(tally(counts.data, key))}</span>
                <Share high={tally(counts.data, key, "high")} medium={tally(counts.data, key, "medium")} low={tally(counts.data, key, "low")} />
              </button>
            ))}
          </div>
          <div style={{ minWidth: 0 }}>
            <div className="case-head">
              <div><h3 style={{ fontSize: 20 }}>{pattern ? PATTERNS[pattern].name : "All cases"}</h3>
                <span className="dim">{pattern ? PATTERNS[pattern].what : "Flagged payments that belong together form one case. The highest risk comes first."}</span></div>
              <div className="between" style={{ gap: 8 }}>
                <Choice label="Risk" value={risk} choose={(value) => choose({ risk: value })}
                  options={[{ value: "", name: `All ${number(tally(counts.data, pattern))}` }, ...(["high", "medium", "low"] as const).map((value) => ({ value, name: `${RISKS[value]} ${number(tally(counts.data, pattern, value))}` }))]} />
                <Link to={`/cases${pattern ? `?pattern=${pattern}` : ""}`}>Compare with charts</Link>
              </div>
            </div>
            <p className="sr" role="status">{count(total, "case")}</p>
            {cases.isPending ? <div className="panel-body"><Loading what="cases" /></div>
              : cases.isError ? <div className="panel-body"><Failed error={cases.error} again={() => void cases.refetch()} /></div>
                : total === 0 ? <div className="panel-body"><p>No case fits.{" "}<button type="button" className="link" onClick={() => choose({ q: "", pattern: "", risk: "", day: "" })}>Show all cases</button></p></div>
                  : (
                    <>
                      <Table name="Cases" head={["Case", "What stands out", "Flagged", "Risk", <span className="sr">Action</span>]} numbers={[2]} keys={cases.data.cases.map((c) => c.case_id)}
                        rows={cases.data.cases.map((found) => [
                          <><Link to={`/cases/${found.case_id}`}>{caseName(found)}</Link><br /><span className="small">Case {found.case_id}, {count(found.accounts, "account")}</span></>,
                          found.key_fact ?? "Not described yet",
                          <>{found.flagged_usd === null ? "Unknown" : usd(found.flagged_usd)}<br /><span className="small">{count(found.alerts, "payment")}</span></>,
                          <Risk percent={found.risk_percent} word={found.risk_word} />,
                          <Action found={found} />,
                        ])} />
                      <div className="between" style={{ padding: "12px 20px 18px" }}>
                        <span className="dim">Showing {Math.min(limit, total)} of {count(total, "case")}</span>
                        {limit < total && limit < 100 && <button type="button" className="btn side little" onClick={() => setLimit(Math.min(limit + LIMIT, 100))}>Show more</button>}
                      </div>
                    </>
                  )}
          </div>
        </div>
      </section>

      <div className="cols">
        <Panel title="Ready for your decision" sub="The AI draft is finished" flush>
          {ready.length ? (
            <Table name="Cases ready for your decision" head={["Case", "Pattern", "Flagged payments", "AI suggests", "Risk"]} keys={ready.map((c) => c.case_id)}
              rows={ready.map((found) => [
                <><Link to={`/cases/${found.case_id}`}>{caseName(found)}</Link><br /><span className="small">Case {found.case_id}, {count(found.accounts, "account")}</span></>,
                found.pattern ? PATTERNS[found.pattern].name : "Unknown", `${usd(found.flagged_usd ?? 0)} in ${found.alerts}`, suggestion(found),
                <Risk percent={found.risk_percent} word={found.risk_word} />,
              ])} />
          ) : <p className="panel-body">Nothing is waiting. Choose a case above and press Investigate.</p>}
        </Panel>
        <Panel title="Last investigation">
          {last ? (
            <Pairs rows={[
              ["Case", <Link to={`/cases/${last.case_id}/agents`}>{last.name ? `${last.name}, case ${last.case_id}` : `Case ${last.case_id}`}</Link>],
              ["Time", last.seconds === null ? "Not finished" : seconds(last.seconds)],
              ["Claims that passed the check", `${last.passed} of ${last.claims}`],
              ["Result", last.recommendation ? OUTCOMES[last.recommendation].name : "None yet"],
            ]} />
          ) : <p>No agent has worked yet.</p>}
        </Panel>
      </div>
    </>
  );
}

function NextCase({ found }: { found: Case }) {
  return (
    <Card tone="yellow" title={caseName(found)} over={`Next case, number ${found.case_id}`}>
      <p style={{ fontSize: 16 }}>{found.key_fact}. The AI suggests {found.recommendation ? `to ${found.recommendation}` : "nothing, so read the evidence"}.</p>
      <div className="row" style={{ marginTop: 16, gap: 16 }}><Link className="btn dark" to={`/cases/${found.case_id}`}>Open case</Link><b>{found.risk_percent.toFixed(1)}% risk</b></div>
    </Card>
  );
}

function NewCase({ found }: { found: Case }) {
  return (
    <Card tone="yellow" title={caseName(found)} over={`Case ${found.case_id}, highest risk, not investigated yet`}>
      <p style={{ fontSize: 16 }}>{found.key_fact}. {usd(found.flagged_usd ?? 0)} in {count(found.alerts, "flagged payment")}.</p>
      <div className="row" style={{ marginTop: 16, gap: 16 }}><Link className="btn dark" to={`/cases/${found.case_id}`}>Open case</Link><b>{found.risk_percent.toFixed(1)}% risk</b></div>
    </Card>
  );
}

export function Action({ found }: { found: Case }) {
  const investigate = useInvestigate(found.case_id);
  if (found.status !== "new" && found.status !== "failed") return <span className="nowrap">{statusName(found)}</span>;
  return (
    <>
      <button type="button" className="btn side little" aria-label={`Investigate ${caseName(found)}`} disabled={investigate.isPending || investigate.isSuccess} onClick={investigate.begin}>
        {investigate.isPending || investigate.isSuccess ? "Waiting" : "Investigate"}
      </button>
      {investigate.isError && <p role="alert" className="wrong">{investigate.error.message}</p>}
    </>
  );
}

const AllGlyph = () => <svg aria-hidden="true" width="48" height="28" viewBox="0 0 96 56" stroke="#16181B" strokeWidth="4"><path d="M34 16H64M34 28H64M34 40H54" /></svg>;

function Share({ high, medium, low }: Record<RiskWord, number>) {
  const parts = [[high, "#CF3B14"], [medium, "#B98900"], [low, "#C5C7C1"]] as const;
  return <span className="share" aria-hidden="true">{parts.filter(([size]) => size > 0).map(([size, color]) => <i key={color} style={{ flex: size, background: color }} />)}</span>;
}
