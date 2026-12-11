import { useSession, type Me } from "@/lib/auth/session-store";
import { ApiError, networkError, parseProblem } from "@/lib/api/problem";

async function send(path: string, init: RequestInit = {}, token?: string | null) {
  const headers = new Headers(init.headers);
  // FormData must keep the browser-generated multipart content type (it carries the boundary).
  if (init.body && !(init.body instanceof FormData) && !headers.has("content-type")) {
    headers.set("content-type", "application/json");
  }
  if (token) headers.set("authorization", `Bearer ${token}`);
  try {
    return await fetch(`/api${path}`, { ...init, headers });
  } catch {
    throw networkError();
  }
}

async function readJson<T>(res: Response): Promise<T> {
  if (!res.ok) throw await parseProblem(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

let inflight: Promise<boolean> | null = null;

/** Exchanges the refresh cookie for a new access token and loads /me. */
export function refreshSession(): Promise<boolean> {
  inflight ??= doRefresh().finally(() => {
    inflight = null;
  });
  return inflight;
}

async function doRefresh(): Promise<boolean> {
  try {
    const refreshed = await send("/auth/refresh", { method: "POST", headers: { "x-mp-csrf": "1" } });
    if (!refreshed.ok) {
      useSession.getState().clear();
      return false;
    }
    const { access_token } = (await refreshed.json()) as { access_token: string };
    const me = await readJson<Me>(await send("/me", {}, access_token));
    useSession.getState().setSession(access_token, me);
    return true;
  } catch {
    useSession.getState().clear();
    return false;
  }
}

/** One request with the session's token, refreshed once if the API says it has expired. */
async function authed(path: string, init?: RequestInit): Promise<Response> {
  let res = await send(path, init, useSession.getState().accessToken);
  if (res.status === 401) {
    if (!(await refreshSession())) {
      throw await parseProblem(res);
    }
    res = await send(path, init, useSession.getState().accessToken);
  }
  return res;
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  return readJson<T>(await authed(path, init));
}

/** A text answer, such as an exported file, with the name the API gave it (if any). */
export async function apiFetchText(
  path: string,
): Promise<{ text: string; filename: string | null }> {
  const res = await authed(path);
  if (!res.ok) throw await parseProblem(res);
  const named = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "");
  return { text: await res.text(), filename: named?.[1] ?? null };
}

/** A binary answer, such as a PDF, with the name the API gave it (if any). */
export async function apiFetchBlob(path: string): Promise<{ blob: Blob; filename: string | null }> {
  const res = await authed(path);
  if (!res.ok) throw await parseProblem(res);
  const named = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "");
  return { blob: await res.blob(), filename: named?.[1] ?? null };
}

export async function signIn(
  path: "login" | "register" | "accept-invite",
  body: object,
): Promise<void> {
  const res = await send(`/auth/${path}`, {
    method: "POST",
    body: JSON.stringify(body),
  });
  const { access_token } = await readJson<{ access_token: string }>(res);
  const me = await readJson<Me>(await send("/me", {}, access_token));
  useSession.getState().setSession(access_token, me);
}

/** The two password reset calls: no session involved, the API answers 204. */
export async function passwordReset(
  path: "forgot-password" | "reset-password",
  body: object,
): Promise<void> {
  const res = await send(`/auth/${path}`, { method: "POST", body: JSON.stringify(body) });
  await readJson<void>(res);
}

/** Moves the session to another agency the user belongs to (new token pair, cookie rotated). */
export async function switchTenant(tenantId: string): Promise<void> {
  const { access_token } = await apiFetch<{ access_token: string }>(
    "/auth/switch-tenant",
    { method: "POST", body: JSON.stringify({ tenant_id: tenantId }) },
  );
  const me = await readJson<Me>(await send("/me", {}, access_token));
  useSession.getState().setSession(access_token, me);
}

export async function signOut(): Promise<void> {
  try {
    await send("/auth/logout", { method: "POST" });
  } finally {
    useSession.getState().clear();
  }
}

export { ApiError };
