// Microsoft Entra ID sign-in for the Control Center (auth mode "entra"). Loaded lazily so the
// local dev build never pulls MSAL in. Tokens stay in MSAL's sessionStorage cache; the API
// client only ever sees a short-lived access token for the HealthFlow API scope.
import type { IPublicClientApplication } from "@azure/msal-browser";

export interface EntraConfig {
  mode: "entra";
  authority: string;
  client_id: string;
  scopes: string[];
}

let app: IPublicClientApplication | null = null;

async function client(cfg: EntraConfig): Promise<IPublicClientApplication> {
  if (app) return app;
  const { PublicClientApplication } = await import("@azure/msal-browser");
  app = await PublicClientApplication.createPublicClientApplication({
    auth: { clientId: cfg.client_id, authority: cfg.authority, redirectUri: window.location.origin },
    cache: { cacheLocation: "sessionStorage" },
  });
  return app;
}

/** Completes a redirect sign-in if one is in progress, then returns an API token or null. */
export async function entraToken(cfg: EntraConfig): Promise<string | null> {
  const msal = await client(cfg);
  const redirect = await msal.handleRedirectPromise();
  const account = redirect?.account ?? msal.getActiveAccount() ?? msal.getAllAccounts()[0];
  if (!account) return null;
  msal.setActiveAccount(account);
  try {
    const r = await msal.acquireTokenSilent({ scopes: cfg.scopes, account });
    return r.accessToken;
  } catch {
    return null; // interaction required: the login page offers "Sign in with Microsoft"
  }
}

export async function entraLogin(cfg: EntraConfig): Promise<void> {
  const msal = await client(cfg);
  await msal.loginRedirect({ scopes: cfg.scopes });
}

export async function entraLogout(cfg: EntraConfig): Promise<void> {
  const msal = await client(cfg);
  await msal.logoutRedirect({ postLogoutRedirectUri: window.location.origin });
}
