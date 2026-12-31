import type { ReactNode } from "react";
import { Link, Outlet, useLocation } from "react-router-dom";
import type { Me } from "../api/client";
import { useSignOut } from "../api/hooks";

const ICONS = {
  home: <path d="M4 11l8-7 8 7v9h-5v-6H9v6H4z" />,
  cases: <path d="M4 6h16M4 12h16M4 18h10" />,
  agents: <><circle cx="5" cy="12" r="2.4" /><circle cx="19" cy="5" r="2.4" /><circle cx="19" cy="19" r="2.4" /><path d="M7.4 12H11c3 0 2-7 5.6-7M11 12c3 0 2 7 5.6 7" /></>,
  results: <path d="M5 20v-6M12 20V5M19 20v-9" />,
  people: <path d="M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6M16 4.3a3.5 3.5 0 0 1 0 6.4M18 14.4c2.1.8 3.5 2.900 3.500 5.600" />,
  account: <path d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8M4.5 20.5c0-3.9 3.3-6.5 7.5-6.5s7.5 2.6 7.5 6.5" />,
  leave: <path d="M10 4H5v16h5M14 8l4 4-4 4M18 12H9" />,
} satisfies Record<string, ReactNode>;

function Icon({ name }: { name: keyof typeof ICONS }) {
  return (
    <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      {ICONS[name]}
    </svg>
  );
}

export function Mark() {
  return (
    <svg viewBox="0 0 200 200" width="48" height="48" role="img" aria-label="Spur">
      <rect width="200" height="200" rx="50" fill="#FFD60A" />
      <g fill="none" stroke="#16181B" strokeWidth="28"><path d="M66 38V162" /><path d="M66 146V122A44 44 0 0 1 110 78H132" /></g>
      <circle cx="144" cy="78" r="19" fill="#FFD60A" stroke="#16181B" strokeWidth="13" />
    </svg>
  );
}

const TABS = [
  { to: "/", icon: "home", name: "Home" },
  { to: "/cases", icon: "cases", name: "Cases" },
  { to: "/agents", icon: "agents", name: "Agents" },
  { to: "/results", icon: "results", name: "Results" },
] as const;
const ADMIN_TABS = [{ to: "/people", icon: "people", name: "People" }] as const;

export function Shell({ me }: { me: Me }) {
  const signOut = useSignOut();
  const { pathname } = useLocation();
  const inCaseAgents = /^\/cases\/\d+\/(agents|ask)$/.test(pathname);
  return (
    <>
      <a className="skip" href="#content">Skip to the content</a>
      <nav className="dock" aria-label="Main">
        <Link to="/"><Mark /></Link>
        <div className="tabs">
          {(me.role === "admin" ? ADMIN_TABS : TABS).map((tab) => {
            const here = tab.to === "/agents" ? inCaseAgents || pathname === "/agents"
              : tab.to === "/cases" ? pathname.startsWith("/cases") && !inCaseAgents : pathname === tab.to;
            return (
              <Link key={tab.to} to={tab.to} className="tab" aria-current={here ? "page" : undefined}>
                <Icon name={tab.icon} />{tab.name}
              </Link>
            );
          })}
        </div>
        <Link to="/account" className="tab" aria-current={pathname === "/account" ? "page" : undefined}><Icon name="account" />Account</Link>
        <button type="button" className="tab" title={`Signed in as ${me.username}`} onClick={() => signOut.mutate()}>
          <Icon name="leave" /><span className="nowrap">Sign out</span><span className="sr">, signed in as {me.username}</span>
        </button>
      </nav>
      <main className="page" id="content" tabIndex={-1}><Outlet /></main>
    </>
  );
}
