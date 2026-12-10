import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Login } from "../pages/Login";
import { mockApi, renderApp } from "./utils";

const entraLogin = vi.fn(async () => {});
vi.mock("../lib/entra", () => ({
  entraToken: vi.fn(async () => null), // not signed in yet
  entraLogin: (...a: unknown[]) => entraLogin(...(a as [])),
  entraLogout: vi.fn(async () => {}),
}));

describe("Entra mode", () => {
  it("offers Microsoft sign-in instead of demo personas", async () => {
    const calls = mockApi({
      "GET /auth/config": { mode: "entra", authority: "https://login.microsoftonline.com/t", client_id: "c", scopes: ["api://x/Access"] },
    });
    renderApp(<Login />, { path: "/login", route: "/login", signedIn: false });
    await userEvent.click(await screen.findByRole("button", { name: "Sign in with Microsoft" }));
    await waitFor(() => expect(entraLogin).toHaveBeenCalledOnce());
    expect(calls.some((c) => c.path === "/auth/personas")).toBe(false);
    expect(screen.queryByText(/demo persona/i)).not.toBeInTheDocument();
  });
});
