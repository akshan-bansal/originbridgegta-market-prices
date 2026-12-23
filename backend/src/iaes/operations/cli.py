"""iaes-ops: scheduled surveillance worker.

    iaes-ops due                 list clients whose surveillance is due
    iaes-ops run-due [--loop]    run every due client (a cron job or this loop is the scheduler)
    iaes-ops run --client-id X   run one client now (manual trigger)
"""

from __future__ import annotations

import argparse
import json
import time

from iaes.data.db import init_db, session_scope
from iaes.operations import surveillance


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="iaes-ops", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("due")
    rd = sub.add_parser("run-due")
    rd.add_argument("--loop", action="store_true")
    rd.add_argument("--interval", type=int, default=300, help="seconds between checks with --loop")
    one = sub.add_parser("run")
    one.add_argument("--client-id", required=True)
    one.add_argument("--actor", default="cli")
    args = p.parse_args(argv)
    init_db()
    if args.cmd == "due":
        with session_scope() as s:
            print(json.dumps([{"client_id": c, "last_scheduled_run": t.isoformat() if t else None}
                              for c, t in surveillance.due(s)], indent=2))
        return 0
    if args.cmd == "run":
        with session_scope() as s:
            r = surveillance.run(s, args.client_id, trigger="manual", actor=args.actor)
            print(json.dumps({"run": r.id, "status": r.status, "summary": r.summary, "steps": r.steps}, indent=2))
        return 0
    while True:
        with session_scope() as s:
            runs = surveillance.run_due(s)
            for r in runs:
                print(json.dumps({"client_id": r.client_id, "run": r.id, "status": r.status, "summary": r.summary}))
        if not args.loop:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
