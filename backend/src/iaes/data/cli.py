"""Data service worker CLI: `iaes-data <command>` (or `python -m iaes.data.cli`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sqlalchemy import select

from iaes.data import audit
from iaes.data.db import init_db, session_scope
from iaes.data.ingestion import adapters
from iaes.data.ingestion.pipeline import run_ingestion
from iaes.data.models import Source


def _source(session, name: str, kind: str, tier: str, actor: str) -> Source:  # noqa: ANN001
    src = session.execute(select(Source).where(Source.name == name)).scalar_one_or_none()
    if src is None:
        src = Source(name=name, kind=kind, reliability_tier=tier)
        session.add(src)
        session.flush()
        from iaes.data.serialise import snapshot
        audit.record(session, actor=actor, action="source.created", entity_type="source", entity_id=src.id,
                     after=snapshot(src))
    return src


def cmd_ingest(args: argparse.Namespace) -> int:
    path = Path(args.file)
    with session_scope() as s:
        src = _source(s, args.source, args.kind, args.tier, args.actor)
        run = run_ingestion(s, source=src, result=adapters.from_file(path.read_bytes(), path.name), actor=args.actor)
        print(json.dumps({"run_id": run.id, "rows": run.rows_total, "accepted": run.rows_accepted,
                          "quarantined": run.rows_quarantined}))
    return 0


def cmd_seed(args: argparse.Namespace) -> int:
    """Load the fictional sample client (SCOPE.md 4.4), confirm, map and approve it."""
    from iaes.mapping import lifecycle as L
    from iaes.mapping.profile import DemandProfileData

    payload = json.loads(Path(args.profile).read_text(encoding="utf-8"))
    data = DemandProfileData.model_validate(payload["data"])
    with session_scope() as s:
        client = L.create_client(s, name=data.company.name, actor=args.actor)
        profile = L.create_profile(s, client, data, actor=args.actor)
        L.confirm_profile(s, profile, actor=args.actor)
        dep, warnings = L.propose_deployment(s, profile, actor=args.actor)
        report = L.decide_deployment(s, dep, decision="approve", actor=args.actor, note="Sample client seed")
        print(json.dumps({"client_id": client.id, "profile_id": profile.id, "deployment_id": dep.id,
                          "capabilities": [f"{c['id']}:{c['tier']}" for c in dep.capabilities],
                          "provisioned": report["provisioned"], "warnings": warnings}, indent=2))
    return 0


def cmd_seed_suppliers(args: argparse.Namespace) -> int:
    """Register the fictional sample suppliers (samples/sample_suppliers.json); existing names are skipped."""
    from iaes.orchestrator.fixtures import load_suppliers

    with session_scope() as s:
        sups = load_suppliers(s, args.actor, Path(args.file) if args.file else None)
        print(json.dumps([{"id": x.id, "name": x.legal_name} for x in sups], indent=2))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    with session_scope() as s:
        rep = audit.verify_chain(s)
        print(json.dumps(vars(rep)))
        return 0 if rep.ok else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="iaes-data", description="IAES data service worker")
    p.add_argument("--actor", default="cli", help="Who is running this (recorded in the audit log)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db", help="Create tables (dev/SQLite; use Alembic for PostgreSQL)")
    ing = sub.add_parser("ingest", help="Ingest a CSV/XLSX file")
    ing.add_argument("file")
    ing.add_argument("--source", required=True, help="Source name (created if missing)")
    ing.add_argument("--kind", default="file", choices=["file", "api", "manual", "agent"])
    ing.add_argument("--tier", default="B", choices=["A", "B", "C"])
    seed = sub.add_parser("seed", help="Load, confirm, map and approve the sample client")
    seed.add_argument("--profile", default=str(Path(__file__).resolve().parents[4] / "samples" / "sample_client_profile.json"))
    ss = sub.add_parser("seed-suppliers", help="Register the sample suppliers")
    ss.add_argument("--file", help="Supplier JSON (default: samples/sample_suppliers.json)")
    sub.add_parser("verify-audit", help="Verify the audit log hash chain")
    args = p.parse_args(argv)

    init_db()
    if args.cmd == "init-db":
        print("tables created")
        return 0
    return {"ingest": cmd_ingest, "seed": cmd_seed, "seed-suppliers": cmd_seed_suppliers,
            "verify-audit": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
