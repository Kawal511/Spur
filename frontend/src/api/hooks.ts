import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import {
  api, ApiError, query, rememberToken,
  type CaseDetail, type CasePage, type Counts, type Decision, type Evidence, type Graph,
  type HistoryEvent, type Home, type Me, type NewUser, type Question, type Results, type Run,
  type RunSummary, type Status, type User,
} from "./client";

export const WORKING: readonly Status[] = ["queued", "investigating", "deciding"];
const get = <T,>(path: string) => () => api<T>(path);

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: async () => {
      try {
        const me = await api<Me>("/auth/me");
        rememberToken(me.csrf_token);
        return me;
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
    staleTime: Infinity,
  });
}

/** Forget everything the last person saw. The sign-in itself is changed, not removed, so the page notices. */
export function startFresh(client: QueryClient, me: Me | null): void {
  client.removeQueries({ predicate: (query) => query.queryKey[0] !== "me" });
  client.setQueryData(["me"], me);
}

export function useSignIn() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (typed: { username: string; password: string }) => api<Me>("/auth/login", "POST", typed),
    onSuccess: (me) => {
      rememberToken(me.csrf_token);
      startFresh(client, me);
    },
  });
}

export function useSignOut() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api<void>("/auth/logout", "POST"),
    onSettled: () => startFresh(client, null),
  });
}

/** The server ends every session, so the sign-in page comes next. */
export function useChangePassword() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (typed: { current: string; new: string }) => api<void>("/auth/password", "POST", typed),
    onSuccess: () => startFresh(client, null),
  });
}

export type Filter = { q?: string | null; pattern?: string | null; risk?: string | null; day?: string | null; status?: string | null };

/** Lists look again every few seconds, but only while an agent works on one of their cases. */
const REFRESH = 3000;
export const useHome = () =>
  useQuery({
    queryKey: ["home"],
    queryFn: get<Home>("/overview"),
    refetchInterval: (state) => (WORKING.some((status) => state.state.data?.statuses[status]) ? REFRESH : false),
  });
export const useRuns = () =>
  useQuery({
    queryKey: ["runs"],
    queryFn: get<RunSummary[]>("/runs?limit=50"),
    refetchInterval: (state) =>
      state.state.data?.some((run) => run.status === "queued" || run.status === "running") ? 2000 : false,
  });
export const useResults = () => useQuery({ queryKey: ["results"], queryFn: get<Results>("/results") });
export const useCounts = (filter: Filter) =>
  useQuery({ queryKey: ["counts", filter], queryFn: get<Counts>(`/counts${query(filter)}`), placeholderData: keepPreviousData });
export const useCases = (filter: Filter, order: string, limit: number, offset = 0) =>
  useQuery({
    queryKey: ["cases", filter, order, limit, offset],
    queryFn: get<CasePage>(`/cases${query({ ...filter, order, limit, offset })}`),
    refetchInterval: (state) => (state.state.data?.cases.some((found) => WORKING.includes(found.status)) ? REFRESH : false),
    placeholderData: keepPreviousData,
  });

const caseKey = (id: number, part: string) => ["case", id, part];
export const useCase = (id: number) =>
  useQuery({ queryKey: caseKey(id, "detail"), queryFn: get<CaseDetail>(`/cases/${id}`) });
export const useGraph = (id: number) =>
  useQuery({ queryKey: caseKey(id, "graph"), queryFn: get<Graph>(`/cases/${id}/graph`), staleTime: Infinity });
export const useEvidence = (id: number) =>
  useQuery({ queryKey: caseKey(id, "evidence"), queryFn: get<Evidence[]>(`/cases/${id}/evidence`) });
export const useRun = (id: number) =>
  useQuery({ queryKey: caseKey(id, "run"), queryFn: get<Run | null>(`/cases/${id}/run`) });
export const useHistory = (id: number) =>
  useQuery({ queryKey: caseKey(id, "audit"), queryFn: get<HistoryEvent[]>(`/cases/${id}/audit`) });
export const useQuestions = (id: number) =>
  useQuery({
    queryKey: caseKey(id, "questions"),
    queryFn: get<Question[]>(`/cases/${id}/questions`),
    refetchInterval: (state) => (state.state.data?.some(isOpen) ? 1000 : false),
  });

export const isOpen = (question: Question) => question.status === "queued" || question.status === "answering";

function useCaseChange<T>(id: number, send: (value: T) => Promise<unknown>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: send,
    onSettled: () => {
      void client.invalidateQueries({ queryKey: ["case", id] });
      for (const key of ["home", "cases", "counts", "runs"]) void client.invalidateQueries({ queryKey: [key] });
    },
  });
}

const useStart = (id: number) => useCaseChange<void>(id, () => api(`/cases/${id}/investigate`, "POST"));
/** Start the agents and go to their page. The pressed button disappears, so staying would lose the keyboard position. */
export function useInvestigate(id: number) {
  const start = useStart(id), go = useNavigate();
  return { ...start, begin: () => start.mutate(undefined, { onSuccess: () => void go(`/cases/${id}/agents`) }) };
}
export const useDecide = (id: number) =>
  useCaseChange<Decision>(id, (decision) => api(`/cases/${id}/decision`, "POST", decision));
export const useAsk = (id: number) =>
  useCaseChange<string>(id, (question) => api(`/cases/${id}/questions`, "POST", { question }));

/** Follow a working case live. The server sends each step, and says when it waits for a person. */
export function useLiveSteps(id: number, status: Status | undefined): void {
  const client = useQueryClient();
  const working = status !== undefined && WORKING.includes(status);
  useEffect(() => {
    if (!working) return;
    const events = new EventSource(`/api/cases/${id}/events`);
    const refresh = () => void client.invalidateQueries({ queryKey: ["case", id] });
    events.addEventListener("step", refresh);
    events.addEventListener("finished", () => {
      events.close();
      refresh();
      for (const key of ["home", "cases", "counts", "runs"]) void client.invalidateQueries({ queryKey: [key] });
    });
    return () => events.close();
  }, [client, id, working]);
}

export const useUsers = () => useQuery({ queryKey: ["users"], queryFn: get<User[]>("/users") });
export function useAddUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (user: NewUser) => api<User>("/users", "POST", user),
    onSuccess: () => client.invalidateQueries({ queryKey: ["users"] }),
  });
}
export function useStopUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api<void>(`/users/${id}/deactivate`, "POST"),
    onSuccess: () => client.invalidateQueries({ queryKey: ["users"] }),
  });
}
