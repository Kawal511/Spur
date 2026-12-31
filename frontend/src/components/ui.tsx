import { useEffect, useRef, type ReactNode } from "react";
import type { Case, RiskWord } from "../api/client";
import { count, day, OUTCOMES, RISKS, STATUSES } from "../lib/format";

/** The page title. It takes the focus when a page opens, so a screen reader starts reading here. */
export function Title({ children, page }: { children: ReactNode; page?: string }) {
  const heading = useRef<HTMLHeadingElement>(null);
  const name = page ?? (typeof children === "string" ? children : "");
  useEffect(() => {
    document.title = name ? `${name} - Spur` : "Spur";
    heading.current?.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }, [name]);
  return <h1 ref={heading} tabIndex={-1}>{children}</h1>;
}

export function Loading({ what }: { what: string }) {
  return <p role="status" className="dim">Loading {what}<Dots /></p>;
}

export function Dots() {
  return <span className="dots" aria-hidden="true"><i /><i /><i /></span>;
}

export function Failed({ error, again }: { error: Error; again?: () => void }) {
  return (
    <section className="card red calm" role="alert">
      <h2>This could not be loaded</h2>
      <div className="card-body">
        <p>{error.message}</p>
        {again && <button type="button" className="btn side" style={{ marginTop: 16 }} onClick={again}>Try again</button>}
      </div>
    </section>
  );
}

export function Panel({ title, sub, extra, children, flush = false, first = false }: {
  title: string; sub?: string; extra?: ReactNode; children: ReactNode; flush?: boolean; first?: boolean;
}) {
  return (
    <section className={`panel${first ? " first" : ""}`} aria-label={title}>
      <div className="panel-head"><div><h2>{title}</h2>{sub && <span className="small">{sub}</span>}</div>{extra}</div>
      {flush ? children : <div className="panel-body">{children}</div>}
    </section>
  );
}

/** Coloured cards have fixed meanings: yellow needs you, red speaks for laundering, blue is the
 * other side or good to know, and ink is a result. */
export function Card({ tone, title, over, calm = false, first = false, children }: {
  tone: "yellow" | "red" | "blue" | "ink"; title: string; over?: string; calm?: boolean; first?: boolean; children?: ReactNode;
}) {
  return (
    <section className={`card ${tone}${calm ? " calm" : ""}${first ? " first" : ""}`} aria-label={title}>
      {over && <div className="over">{over}</div>}
      <h2>{title}</h2>
      {children && <div className="card-body">{children}</div>}
    </section>
  );
}

export function Pairs({ rows }: { rows: [string, ReactNode][] }) {
  return <dl className="pairs">{rows.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
}

const SHAPE: Record<RiskWord, string> = {
  high: "M6 1l5.5 10h-11z", medium: "M6 0l6 6-6 6-6-6z", low: "M6 1a5 5 0 1 0 .01 0z",
};
/** Shown as a shape, a number and a word, so nobody needs to see the colour. */
export function Risk({ percent, word }: { percent: number; word: RiskWord }) {
  return (
    <span className={`risk ${word}`}>
      <svg aria-hidden="true" width="12" height="12" viewBox="0 0 12 12"><path d={SHAPE[word]} fill="currentColor" /></svg>
      {percent.toFixed(1)}% {RISKS[word]}
    </span>
  );
}

export type Cell = ReactNode;
export function Table({ name, head, rows, numbers = [], on = [], keys }: {
  name: string; head: Cell[]; rows: Cell[][]; numbers?: number[]; on?: number[]; keys?: (string | number)[];
}) {
  const style = (column: number) => (numbers.includes(column) ? "n" : undefined);
  return (
    <div className="wide" role="group" aria-label={name} tabIndex={0}>
      <table className={`t${head.length > 3 ? " many" : ""}`}>
        <caption className="sr">{name}</caption>
        <thead><tr>{head.map((cell, i) => <th key={i} scope="col" className={style(i)}>{cell}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, r) => (
            <tr key={keys?.[r] ?? r} className={on.includes(r) ? "on" : undefined}>
              {row.map((cell, i) => (i === 0
                ? <th key={i} scope="row" className={style(i)}>{cell}</th>
                : <td key={i} className={style(i)}>{cell}</td>))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Choice<T extends string>({ label, options, value, choose }: {
  label: string; options: { value: T; name: string }[]; value: T; choose: (value: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="seg">
      {options.map((option) => (
        <button key={option.value} type="button" aria-pressed={option.value === value} onClick={() => choose(option.value)}>{option.name}</button>
      ))}
    </div>
  );
}

export const caseName = (found: Pick<Case, "case_id" | "name">) => found.name ?? `Case ${found.case_id}`;
export const suggestion = (found: Pick<Case, "recommendation">) => (found.recommendation ? OUTCOMES[found.recommendation].name : "Nothing");
export const statusName = (found: Pick<Case, "status">) => STATUSES[found.status];

/** One line about a case: its size and its days. */
export function caseFacts(found: Case): string {
  const first = day(found.first_alert_at);
  const last = day(found.last_alert_at);
  return `${count(found.accounts, "account")}, ${count(found.alerts, "flagged payment")}, ${first === last ? first : `${first} to ${last}`}`;
}

/** The title of a page about one case, with the number that people search for and tell each other. */
export function CaseTitle({ id, page, children }: { id: number; page: string; children: ReactNode }) {
  return <div className="named"><Title page={`Case ${id}, ${page}`}>{children}</Title><span className="case-number">Case {id}</span></div>;
}
