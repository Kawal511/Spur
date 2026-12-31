import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { onSignedOut } from "./api/client";
import { startFresh, useMe } from "./api/hooks";
import { Shell } from "./components/Shell";
import { Failed, Loading } from "./components/ui";
import { Account } from "./pages/Account";
import { Agents } from "./pages/Agents";
import { Ask } from "./pages/Ask";
import { CaseFrame } from "./pages/CaseFrame";
import { Cases } from "./pages/Cases";
import { Decide } from "./pages/Decide";
import { EvidencePage } from "./pages/EvidencePage";
import { HistoryPage } from "./pages/HistoryPage";
import { HomePage } from "./pages/HomePage";
import { NotFound } from "./pages/NotFound";
import { Overview } from "./pages/Overview";
import { People } from "./pages/People";
import { ResultsPage } from "./pages/ResultsPage";
import { Runs } from "./pages/Runs";
import { SignIn } from "./pages/SignIn";

export function App() {
  const me = useMe(), client = useQueryClient();
  useEffect(() => onSignedOut(() => startFresh(client, null)), [client]);
  if (me.isPending) return <main className="page"><Loading what="Spur" /></main>;
  if (me.isError) return <main className="page"><Failed error={me.error} again={() => void me.refetch()} /></main>;
  if (!me.data) return <SignIn />;
  if (me.data.role === "admin") {
    return (
      <Routes>
        <Route element={<Shell me={me.data} />}>
          <Route path="/people" element={<People me={me.data} />} />
          <Route path="/account" element={<Account me={me.data} />} />
          <Route path="*" element={<Navigate to="/people" replace />} />
        </Route>
      </Routes>
    );
  }
  return (
    <Routes>
      <Route element={<Shell me={me.data} />}>
        <Route path="/" element={<HomePage />} />
        <Route path="/cases" element={<Cases />} />
        <Route path="/cases/:id" element={<CaseFrame />}>
          <Route index element={<Overview />} />
          <Route path="evidence/:kind" element={<EvidencePage />} />
          <Route path="decide" element={<Decide />} />
          <Route path="history" element={<HistoryPage />} />
        </Route>
        <Route path="/cases/:id/agents" element={<Agents />} />
        <Route path="/cases/:id/ask" element={<Ask />} />
        <Route path="/agents" element={<Runs />} />
        <Route path="/account" element={<Account me={me.data} />} />
        <Route path="/results" element={<ResultsPage />} />
        <Route path="/people" element={<Navigate to="/" replace />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}
