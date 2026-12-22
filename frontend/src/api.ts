// Thin client for the IAES API. Every write sends X-Actor (the "acting as" name);
// there is no authentication yet, so the API records whoever the user says they are.

export const API_URL: string = (import.meta.env.VITE_API_URL as string | undefined) ?? "http://localhost:8000";

const ACTOR_KEY = "iaes.actor";

export function getActor(): string {
  return localStorage.getItem(ACTOR_KEY) ?? "";
}

export function setActor(actor: string): void {
  localStorage.setItem(ACTOR_KEY, actor.trim());
  window.dispatchEvent(new Event("iaes-actor"));
}

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    super(typeof detail === "string" ? detail : formatDetail(detail));
    this.status = status;
    this.detail = detail;
  }
}

function formatDetail(detail: unknown): string {
  if (Array.isArray(detail)) {
    // FastAPI validation errors
    return detail
      .map((d) => {
        const e = d as { loc?: unknown[]; msg?: string };
        return `${(e.loc ?? []).slice(1).join(".")}: ${e.msg ?? ""}`;
      })
      .join("; ");
  }
  return JSON.stringify(detail);
}

type Query = Record<string, string | number | boolean | undefined | null>;

function url(path: string, query?: Query): string {
  const u = new URL(path, API_URL.endsWith("/") ? API_URL : API_URL + "/");
  for (const [k, v] of Object.entries(query ?? {})) {
    if (v !== undefined && v !== null && v !== "") u.searchParams.set(k, String(v));
  }
  return u.toString();
}

async function handle<T>(res: Response): Promise<T> {
  const text = await res.text();
  const body = text ? JSON.parse(text) : null;
  if (!res.ok) throw new ApiError(res.status, body?.detail ?? body ?? res.statusText);
  return body as T;
}

export async function get<T>(path: string, query?: Query): Promise<T> {
  return handle<T>(await fetch(url(path, query)));
}

function writeHeaders(): Record<string, string> {
  const actor = getActor();
  if (!actor) throw new ApiError(401, "Set who you are acting as (top right) before making changes.");
  return { "X-Actor": actor };
}

export async function post<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(url(path), {
    method: "POST",
    headers: { ...writeHeaders(), "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return handle<T>(res);
}

export async function patch<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(url(path), {
    method: "PATCH",
    headers: { ...writeHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return handle<T>(res);
}

export async function postForm<T>(path: string, form: FormData): Promise<T> {
  const res = await fetch(url(path), { method: "POST", headers: writeHeaders(), body: form });
  return handle<T>(res);
}

export async function put<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(url(path), {
    method: "PUT",
    headers: { ...writeHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return handle<T>(res);
}
