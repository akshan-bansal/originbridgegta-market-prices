import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

/** Load data on mount (and when deps change); `reload` refetches. */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[]): {
  data: T | undefined; error: Error | undefined; loading: boolean; reload: () => void;
} {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<Error>();
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    setLoading(true);
    fn()
      .then((d) => { if (live) { setData(d); setError(undefined); } })
      .catch((e: Error) => { if (live) setError(e); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload };
}

/** Run a write action, tracking busy state and error. */
export function useAction(): {
  busy: boolean; error: string | undefined; run: <T>(fn: () => Promise<T>) => Promise<T | undefined>; clear: () => void;
} {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const run = useCallback(async <T,>(fn: () => Promise<T>) => {
    setBusy(true);
    setError(undefined);
    try {
      return await fn();
    } catch (e) {
      setError((e as Error).message);
      return undefined;
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, error, run, clear: () => setError(undefined) };
}

export function ErrorBox({ error }: { error?: Error | string }) {
  if (!error) return null;
  const msg = typeof error === "string" ? error : error.message;
  return <div className="error" role="alert">{msg}</div>;
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <p className="muted">{what}…</p>;
}

export function Page({ title, actions, children }: { title: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="page">
      <header className="page-head">
        <h1>{title}</h1>
        {actions && <div className="row">{actions}</div>}
      </header>
      {children}
    </section>
  );
}

/** Confidence is always shown (SCOPE.md §7). Below 0.8 counts as low and needs review. */
export function Confidence({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined) return <span className="badge muted">no score</span>;
  const pct = Math.round(value * 100);
  const cls = value >= 0.8 ? "ok" : value >= 0.5 ? "warn" : "bad";
  return <span className={`badge ${cls}`} title="Confidence">{pct}% conf.</span>;
}

export function StatusBadge({ status }: { status: string }) {
  const cls: Record<string, string> = {
    approved: "ok", confirmed: "ok", accepted: "ok", built: "ok", completed: "ok",
    proposed: "warn", draft: "warn", quarantined: "warn", planned: "muted", needs_review: "warn",
    rejected: "bad", failed: "bad", superseded: "muted", queued: "muted", running: "info",
  };
  return <span className={`badge ${cls[status] ?? "muted"}`}>{status.replace(/_/g, " ")}</span>;
}

export function TierBadge({ tier }: { tier: string }) {
  return <span className={`badge tier-${tier}`}>{tier}</span>;
}

/** Link to the provenance viewer for any entity. */
export function TraceLink({ type, id, children = "trace" }: { type: string; id: string; children?: ReactNode }) {
  return <Link className="trace" to={`/provenance/${type}/${id}`} title="Show where this came from">{children}</Link>;
}

export function fmtDate(s: string | null | undefined): string {
  if (!s) return "—";
  const d = new Date(s);
  return isNaN(d.getTime()) ? s : d.toISOString().slice(0, 10);
}

export function fmtDateTime(s: string | null | undefined): string {
  if (!s) return "—";
  const d = new Date(s);
  return isNaN(d.getTime()) ? s : d.toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

export function fmtNum(n: number | null | undefined, digits = 2): string {
  if (n === null || n === undefined) return "—";
  return n.toLocaleString("en-CA", { maximumFractionDigits: digits });
}

export function shortId(id: string): string {
  return id.slice(0, 8);
}
