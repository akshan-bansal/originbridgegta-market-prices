import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { vi } from "vitest";

export interface Call { url: string; method: string; headers: Record<string, string>; body: unknown }

/** Mock fetch with a route table: "METHOD /path" -> response body (or function). Records every call. */
export function mockFetch(routes: Record<string, unknown | ((call: Call) => unknown)>) {
  const calls: Call[] = [];
  const fn = vi.fn(async (input: string | URL, init?: RequestInit) => {
    const u = new URL(String(input));
    const method = init?.method ?? "GET";
    const headers = (init?.headers ?? {}) as Record<string, string>;
    let body: unknown = init?.body;
    if (typeof body === "string") body = JSON.parse(body);
    const call = { url: u.pathname + u.search, method, headers, body };
    calls.push(call);
    const key = Object.keys(routes).find((k) => {
      const [m, p] = k.split(" ");
      return m === method && (p === u.pathname || (p.endsWith("*") && u.pathname.startsWith(p.slice(0, -1))));
    });
    if (!key) return new Response(JSON.stringify({ detail: `no mock for ${method} ${u.pathname}` }), { status: 404 });
    const r = routes[key];
    const out = typeof r === "function" ? (r as (c: Call) => unknown)(call) : r;
    return new Response(JSON.stringify(out), { status: 200 });
  });
  vi.stubGlobal("fetch", fn);
  return calls;
}

export function renderAt(path: string, routePath: string, el: ReactElement) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path={routePath} element={el} />
        <Route path="*" element={<div>elsewhere</div>} />
      </Routes>
    </MemoryRouter>,
  );
}
