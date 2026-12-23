"""The capability library (SCOPE.md section 4.2).

`built` marks what this codebase actually implements today. The mapper can
enable planned capabilities, and they are labelled as such in the deployment
so that nobody mistakes a plan for a running service.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Capability:
    id: str
    name: str
    phase: int
    kind: str  # foundation | agent | procurement | operations
    description: str
    built: bool = False
    requires: tuple[str, ...] = ()


_CAPS = [
    Capability("C1", "Commodity & source registry", 1, "foundation",
               "Commodity, supplier and source records for the client's demand lines.", built=True),
    Capability("C2", "Price/volume ingestion + validation", 1, "foundation",
               "Load CSV/Excel/REST/manual data; normalise, validate, quarantine bad rows.", built=True),
    Capability("C3", "Provenance + audit", 1, "foundation",
               "Every number traceable to its source; append-only audit of every change.", built=True),
    Capability("C4", "Market agent", 2, "agent", "Price trends and drivers for each commodity and region.", built=True),
    Capability("C5", "Supplier agent", 2, "agent", "Supplier discovery and profile building.", built=True),
    Capability("C6", "Quantitative agent", 2, "agent", "Statistics, landed-cost maths, scenarios.", built=True),
    Capability("C7", "Compliance agent", 2, "agent", "Sanctions, tariffs, origin rules, certifications.", built=True),
    Capability("C8", "Independent review + confidence", 2, "agent",
               "A second model checks each agent output against sources and scores confidence.", built=True),
    Capability("C9", "Supplier qualification dossiers", 3, "procurement",
               "Profile, certifications, risk flags, price history and documents per supplier.", requires=("C5",), built=True),
    Capability("C10", "RFQ generation & comparison", 3, "procurement",
               "Draft RFQs from the demand profile; normalise and compare quotes.", built=True),
    Capability("C11", "Landed-cost scenarios", 3, "procurement",
               "Price + freight + insurance + duty + FX + fees, with sensitivity analysis.", requires=("C6", "C20"),
               built=True),
    Capability("C12", "Commodity & provincial price monitoring", 3, "procurement",
               "Threshold and %-move monitoring by commodity and region.", built=True),
    Capability("C13", "Buyer-supplier matching", 3, "procurement", "Ranked matches with explanations.", built=True),
    Capability("C14", "Scheduled market surveillance", 4, "operations",
               "Scheduled agent runs per the deployment.", requires=("C12",), built=True),
    Capability("C15", "Supplier follow-up workflows", 4, "operations",
               "Drafted reminders and information chases.", built=True),
    Capability("C16", "Automated document collection", 4, "operations",
               "Per-supplier checklists; draft requests; parse and validate returned documents.", built=True),
    Capability("C17", "Conditional alerts & opportunities", 4, "operations",
               "Alerts combining price moves with supplier/buyer conditions.", built=True),
    Capability("C18", "Approval inbox", 4, "operations",
               "Every outbound message or transaction needs a named approver.", built=True),
    Capability("C19", "Demand intelligence agent", 5, "agent",
               "Demand outlook per commodity and province from Statistics Canada trends, wholesale price signals and "
               "the client's own sales, with citations and confidence.", built=True),
    Capability("C20", "Trade & logistics agent", 5, "agent",
               "HS classification checks, Canadian customs tariff duty rates and freight from the client's quotes "
               "and rate sheets; feeds landed cost.", built=True),
    Capability("C21", "Second-source price cross-check", 5, "foundation",
               "Each price is compared with a different source after FX and unit conversion; disagreements are "
               "quarantined for review and single-source series are labelled.", built=True),
]

LIBRARY: dict[str, Capability] = {c.id: c for c in _CAPS}
AGENT_CAPS = {c.id for c in _CAPS if c.kind == "agent" and c.id != "C8"}
