"""Orchestrator worker CLI: `iaes-orchestrator <command>`."""

from __future__ import annotations

import argparse
import json
import sys
import time

from iaes.data import db
from iaes.data.db import init_db, session_scope


def cmd_agents(_: argparse.Namespace) -> int:
    from iaes.orchestrator.registry import all_specs

    for s in all_specs():
        print(f"{s.name:18} {s.capability_id or '-':4} {s.task_class:15} {s.title}")
    return 0


def cmd_process(args: argparse.Namespace) -> int:
    from iaes.orchestrator.runner import process_due

    while True:
        with session_scope() as s:
            done = process_due(s, limit=args.limit)
            for t in done:
                print(json.dumps({"task": t.id, "agent": t.agent, "status": t.status, "confidence": t.confidence}))
        if not args.loop:
            return 0
        time.sleep(args.interval)


def cmd_eval(args: argparse.Namespace) -> int:
    """Run eval sets against a fresh in-memory database loaded with the sample client."""
    from iaes.data.models import Base
    from iaes.orchestrator.evals import run_evals
    from iaes.orchestrator.fixtures import SAMPLES, load_sample
    from iaes.orchestrator.gateway import AnthropicProvider, Gateway
    from iaes.orchestrator.mock import MockProvider

    if args.live and not args.yes:
        print("--live calls Claude and costs money. Re-run with --live --yes to confirm.", file=sys.stderr)
        return 2
    engine = db.configure("sqlite://")
    Base.metadata.create_all(engine)
    gw = Gateway(AnthropicProvider() if args.live else MockProvider())
    with session_scope() as s:
        ctx = load_sample(s, actor="eval")
        ctx["samples"] = SAMPLES
        report = run_evals(s, gw, ctx, args.agent)
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        for r in report["results"]:
            mark = "PASS" if r["passed"] else "FAIL"
            print(f"{mark} {r['agent']:17} {r['case']}  (status {r['status']}, confidence {r['confidence']})")
            for c in r["checks"]:
                if not c["passed"]:
                    print(f"     x {c['type']}: {c['detail']}")
        print(json.dumps(report["agents"]))
    rates = [a["pass_rate"] for a in report["agents"].values()]
    return 0 if rates and min(rates) >= args.threshold else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="iaes-orchestrator", description="IAES agent orchestration worker")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("agents", help="List registered agents")
    pr = sub.add_parser("process", help="Run queued tasks whose backoff has elapsed")
    pr.add_argument("--loop", action="store_true", help="Keep polling")
    pr.add_argument("--interval", type=float, default=5.0)
    pr.add_argument("--limit", type=int, default=20)
    ev = sub.add_parser("eval", help="Run per-agent eval sets (mock provider unless --live)")
    ev.add_argument("--agent")
    ev.add_argument("--live", action="store_true", help="Use Claude (costs money; needs credentials)")
    ev.add_argument("--yes", action="store_true", help="Confirm a live run")
    ev.add_argument("--json", action="store_true")
    ev.add_argument("--threshold", type=float, default=1.0)
    args = p.parse_args(argv)
    if args.cmd == "process":
        init_db()
    return {"agents": cmd_agents, "process": cmd_process, "eval": cmd_eval}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
