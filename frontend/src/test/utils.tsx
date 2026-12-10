import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { vi } from "vitest";
import { AuthProvider } from "../lib/auth";

export type Handler = (url: string, init: RequestInit) => unknown;

/** Stub fetch with a route table: { "GET /cases": body | (url, init) => body }. Records calls. */
export function mockApi(routes: Record<string, unknown>) {
  const calls: { method: string; path: string; body: unknown; headers: Headers }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init: RequestInit = {}) => {
    const method = (init.method ?? "GET").toUpperCase();
    const path = input.replace(/^\/api/, "");
    const headers = new Headers(init.headers);
    calls.push({ method, path, body: init.body ? JSON.parse(String(init.body)) : undefined, headers });
    const key = Object.keys(routes).find((k) => {
      const [m, p] = k.split(" ");
      return m === method && (p === path || (p.endsWith("*") && path.startsWith(p.slice(0, -1))));
    });
    if (!key) return new Response(JSON.stringify({ detail: `no mock for ${method} ${path}` }), { status: 404 });
    const v = routes[key];
    const out = typeof v === "function" ? (v as Handler)(path, init) : v;
    if (out instanceof Response) return out;
    return new Response(JSON.stringify(out), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  return calls;
}

export const PERSONA = { staff_id: "SYN-STAFF-903", display_name: "Demo Clinical Staff", roles: ["clinical_staff"] };

export function renderApp(ui: ReactElement, { path = "/", route = "/", signedIn = true } = {}) {
  if (signedIn) sessionStorage.setItem("careflow.token", "test-token");
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, refetchInterval: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[route]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <AuthProvider>
          <Routes>
            <Route path={path} element={ui} />
            <Route path="*" element={<div>elsewhere</div>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}
