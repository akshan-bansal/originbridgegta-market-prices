import { useEffect, useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import { getActor, setActor } from "./api";
import Agents, { TaskList } from "./pages/Agents";
import Audit from "./pages/Audit";
import { ClientList, ClientView } from "./pages/Clients";
import Dashboard from "./pages/Dashboard";
import DeploymentView from "./pages/DeploymentView";
import DossierView from "./pages/DossierView";
import Inbox from "./pages/Inbox";
import Intake from "./pages/Intake";
import LandedCostView from "./pages/LandedCostView";
import Procurement from "./pages/Procurement";
import ProfileReview from "./pages/ProfileReview";
import Provenance from "./pages/Provenance";
import Quarantine from "./pages/Quarantine";
import RfqView from "./pages/RfqView";
import Sources from "./pages/Sources";
import TaskView from "./pages/TaskView";
import Upload from "./pages/Upload";
import Usage from "./pages/Usage";

export const NAV: { to: string; label: string }[] = [
  { to: "/", label: "Dashboard" },
  { to: "/clients", label: "Clients" },
  { to: "/intake", label: "Intake" },
  { to: "/tasks", label: "Tasks" },
  { to: "/inbox", label: "Inbox" },
  { to: "/sources", label: "Sources" },
  { to: "/upload", label: "Upload" },
  { to: "/quarantine", label: "Quarantine" },
  { to: "/provenance", label: "Provenance" },
  { to: "/audit", label: "Audit" },
  { to: "/usage", label: "Usage" },
];

/** "Acting as" field. There is no login yet: this name is sent as X-Actor on every change and recorded in the audit log. */
function ActorField() {
  const [value, setValue] = useState(getActor());
  useEffect(() => {
    const h = () => setValue(getActor());
    window.addEventListener("iaes-actor", h);
    return () => window.removeEventListener("iaes-actor", h);
  }, []);
  return (
    <label className={`actor ${value.trim() ? "" : "missing"}`}>
      <span>Acting as</span>
      <input value={value} placeholder="your name or email" onChange={(e) => setValue(e.target.value)}
        onBlur={() => setActor(value)} onKeyDown={(e) => { if (e.key === "Enter") setActor(value); }} />
    </label>
  );
}

export default function App() {
  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">IAES</div>
        <nav>
          {NAV.map((n) => <NavLink key={n.to} to={n.to} end={n.to === "/"}>{n.label}</NavLink>)}
        </nav>
        <ActorField />
      </header>
      <main>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/clients" element={<ClientList />} />
          <Route path="/clients/:clientId" element={<ClientView />} />
          <Route path="/clients/:clientId/intake" element={<Intake />} />
          <Route path="/intake" element={<Intake />} />
          <Route path="/profiles/:profileId" element={<ProfileReview />} />
          <Route path="/deployments/:deploymentId" element={<DeploymentView />} />
          <Route path="/sources" element={<Sources />} />
          <Route path="/upload" element={<Upload />} />
          <Route path="/quarantine" element={<Quarantine />} />
          <Route path="/provenance" element={<Provenance />} />
          <Route path="/provenance/:entityType/:entityId" element={<Provenance />} />
          <Route path="/audit" element={<Audit />} />
          <Route path="/clients/:clientId/agents" element={<Agents />} />
          <Route path="/tasks" element={<TaskList />} />
          <Route path="/tasks/:taskId" element={<TaskView />} />
          <Route path="/usage" element={<Usage />} />
          <Route path="/clients/:clientId/procurement" element={<Procurement />} />
          <Route path="/rfqs/:rfqId" element={<RfqView />} />
          <Route path="/landed-cost/:scenarioId" element={<LandedCostView />} />
          <Route path="/dossiers/:dossierId" element={<DossierView />} />
          <Route path="/inbox" element={<Inbox />} />
          <Route path="*" element={<p>Page not found.</p>} />
        </Routes>
      </main>
    </div>
  );
}
