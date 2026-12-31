import { Link, Outlet, useLocation, useOutletContext, useParams } from "react-router-dom";
import { ApiError, type CaseDetail, type Evidence } from "../api/client";
import { useCase, useEvidence, useLiveSteps } from "../api/hooks";
import { caseFacts, caseName, CaseTitle, Failed, Loading, Risk, statusName } from "../components/ui";
import { KINDS } from "../lib/format";
import { NotFound } from "./NotFound";

export type Opened = { found: CaseDetail; evidence: Evidence[] };
export const useOpened = () => useOutletContext<Opened>();
export const useCaseId = () => Number(useParams().id);

/** Loads a case for any page about it, and explains what is wrong if that fails. */
export function useCaseOr(id: number) {
  const found = useCase(id);
  useLiveSteps(id, found.data?.status);
  if (!Number.isInteger(id) || (found.error instanceof ApiError && [404, 422].includes(found.error.status))) return { found: null, instead: <NotFound /> };
  if (found.isError) return { found: null, instead: <Failed error={found.error} again={() => void found.refetch()} /> };
  if (!found.data) return { found: null, instead: <Loading what="the case" /> };
  return { found: found.data, instead: null };
}

/** The top of every case page: who it is about, and one step for each question. */
export function CaseFrame() {
  const id = useCaseId(), { pathname } = useLocation();
  const { found, instead } = useCaseOr(id);
  const evidence = useEvidence(id);
  if (!found) return instead;
  const base = `/cases/${id}`, parts = evidence.data ?? [];
  const steps = [
    { to: base, name: "Overview" },
    ...parts.map((part) => ({ to: `${base}/evidence/${part.view.kind}`, name: KINDS[part.view.kind].step })),
    ...(found.report ? [{ to: `${base}/decide`, name: found.status === "awaiting_review" ? "Decide" : "Decision" }] : []),
  ];
  const here = steps.findIndex((step) => step.to === pathname.replace(/\/$/, ""));
  return (
    <>
      <div className="crumbs"><Link to="/">Home</Link> / <Link to="/cases">Cases</Link></div>
      <header className="between" style={{ marginTop: 4 }}>
        <div>
          <CaseTitle id={id} page={`${caseName(found)}${here > 0 ? `, ${steps[here]!.name}` : ""}`}>{caseName(found)}</CaseTitle>
          <div className="facts"><Risk percent={found.risk_percent} word={found.risk_word} /><span>{statusName(found)}</span><span>{caseFacts(found)}</span></div>
        </div>
        <div className="row">
          {found.run_id && <Link className="btn side" to={`${base}/agents`}>Agents</Link>}
          {found.report && <Link className="btn side" to={`${base}/ask`}>Ask a question</Link>}
          <Link className="btn side" to={`${base}/history`} aria-current={pathname.endsWith("/history") ? "page" : undefined}>History</Link>
        </div>
      </header>
      {steps.length > 1 ? (
        <nav className="rail" aria-label="Steps in this case">
          <ol className="plain">
            {steps.map((step, i) => (
              <li key={step.to} className={i < here ? "done" : undefined}>
                <Link to={step.to} aria-current={i === here ? "step" : undefined}>
                  <span className="mark"><span className="dot" />{i < steps.length - 1 && <span className="line" />}</span>{step.name}
                </Link>
              </li>
            ))}
          </ol>
        </nav>
      ) : <div style={{ height: 20 }} />}
      <Outlet context={{ found, evidence: parts } satisfies Opened} />
    </>
  );
}
