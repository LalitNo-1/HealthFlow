import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import type { ApprovalRow, CaseDetail, CaseSummary, Connectors, DeadLetter, ExceptionItem, Flag, Kpis, Scenario } from "./types";

// The Control Center is a live operations view: poll briskly, the backend is local.
const LIVE = 3000;

export const useFlags = () => useQuery({ queryKey: ["flags"], queryFn: () => api<Flag[]>("/control/flags"), refetchInterval: LIVE });
export const useCases = (params: { state?: string; bed_id?: string }) => {
  const q = new URLSearchParams({ limit: "200" });
  if (params.state) q.set("state", params.state);
  if (params.bed_id) q.set("bed_id", params.bed_id);
  return useQuery({ queryKey: ["cases", params], queryFn: () => api<CaseSummary[]>(`/cases?${q}`), refetchInterval: LIVE });
};
export const useCase = (id: string) =>
  useQuery({ queryKey: ["case", id], queryFn: () => api<CaseDetail>(`/cases/${id}`), refetchInterval: LIVE });
export const useExceptions = (params: { mine: boolean; status?: string }) => {
  const q = new URLSearchParams();
  if (params.mine) q.set("mine", "true");
  if (params.status) q.set("status", params.status);
  return useQuery({ queryKey: ["exceptions", params], queryFn: () => api<ExceptionItem[]>(`/exceptions?${q}`), refetchInterval: LIVE });
};
export const useApprovals = () =>
  useQuery({ queryKey: ["approvals"], queryFn: () => api<ApprovalRow[]>("/approvals"), refetchInterval: LIVE });
export const useKpis = (windowHours: number | null) =>
  useQuery({
    queryKey: ["kpis", windowHours],
    queryFn: () => api<Kpis>(`/kpis${windowHours ? `?window_hours=${windowHours}` : ""}`),
    refetchInterval: 5000,
  });
export const useConnectors = () =>
  useQuery({ queryKey: ["connectors"], queryFn: () => api<Connectors>("/connectors"), refetchInterval: LIVE });
export const useDeadLetters = (status: string) =>
  useQuery({
    queryKey: ["dead-letters", status],
    queryFn: () => api<DeadLetter[]>(`/dead-letters${status ? `?status=${status}` : ""}`),
    refetchInterval: LIVE,
  });
export const useScenarios = () =>
  useQuery({ queryKey: ["scenarios"], queryFn: () => api<Scenario[]>("/demo/scenarios"), retry: false, staleTime: 60_000 });
