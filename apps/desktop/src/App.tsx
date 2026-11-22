import { useEffect, useState } from "react";
import { api, listenToEvents, type Job } from "./api";
import { useStore } from "./store";

type Screen = "Library" | "Queue" | "Settings";
const navItems: { name: Screen; icon: string }[] = [
  { name: "Library", icon: "▤" }, { name: "Queue", icon: "◷" }, { name: "Settings", icon: "⚙" },
];

export default function App() {
  const [screen, setScreen] = useState<Screen>("Library");
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState("");
  const jobs = useStore((state) => state.jobs);
  const setJobs = useStore((state) => state.setJobs);
  const updateJob = useStore((state) => state.updateJob);

  useEffect(() => {
    let stop: (() => void) | undefined;
    let disposed = false;
    let wasConnected = false;
    const poll = async () => {
      try {
        await api<{ status: string }>("/health");
        if (disposed) return;
        setConnected(true);
        setError("");
        if (!wasConnected) setJobs(await api<Job[]>("/jobs"));
        wasConnected = true;
      } catch {
        wasConnected = false;
        if (!disposed) setConnected(false);
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 1200);
    void listenToEvents((job) => { updateJob(job); setConnected(true); }).then((unsubscribe) => { stop = unsubscribe; });
    return () => { disposed = true; window.clearInterval(timer); stop?.(); };
  }, [setJobs, updateJob]);

  async function startDemo() {
    setError("");
    try {
      const settings = await api<Record<string, string>>("/settings");
      const profile = settings.profile ?? "Balanced";
      const job = await api<Job>("/jobs", { method: "POST", body: JSON.stringify({ type: "demo", profile, options: {} }) });
      updateJob(job);
      setScreen("Queue");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to start demo");
    }
  }

  async function control(job: Job, action: "pause" | "resume" | "cancel") {
    try { updateJob(await api<Job>(`/jobs/${job.id}/${action}`, { method: "POST" })); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Request failed"); }
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand-mark">CF</div>
        <div className="brand-copy"><strong>ClipFinder</strong><span>OFFLINE STUDIO</span></div>
        <div className="nav-label">WORKSPACE</div>
        <nav>{navItems.map((item) => <button key={item.name} className={`nav-item ${screen === item.name ? "active" : ""}`} onClick={() => setScreen(item.name)}><span className="nav-icon">{item.icon}</span>{item.name}{item.name === "Queue" && jobs.some((job) => !["completed", "cancelled", "failed"].includes(job.state)) && <i className="nav-dot" />}</button>)}</nav>
        <div className="sidebar-bottom"><span className={`connection-dot ${connected ? "online" : ""}`} />{connected ? "Local engine ready" : "Connecting to engine"}<small>Everything stays on this device</small></div>
      </aside>
      <main className="main-area">
        <header className="topbar"><div><span className="crumb">CLIPFINDER</span><span className="slash">/</span><span>{screen}</span></div><div className="local-badge"><span /> LOCAL ONLY</div></header>
        <section className="content">
          {error && <div className="error-banner">{error}</div>}
          {screen === "Library" && <Library onStart={startDemo} connected={connected} />}
          {screen === "Queue" && <Queue jobs={jobs} onStart={startDemo} onControl={control} />}
          {screen === "Settings" && <Settings />}
        </section>
      </main>
    </div>
  );
}

function Library({ onStart, connected }: { onStart: () => void; connected: boolean }) {
  return <>
    <div className="page-heading"><div><div className="eyebrow">YOUR VIDEO WORKSPACE</div><h1>Library</h1><p>Find the moments worth keeping.</p></div><button className="primary-button" onClick={onStart} disabled={!connected}><span>＋</span> Run demo job</button></div>
    <div className="welcome-card"><div className="welcome-art"><div className="orbit orbit-one"/><div className="orbit orbit-two"/><div className="play-tile">▶</div><div className="spark spark-a">✳</div><div className="spark spark-b">✦</div></div><div className="welcome-copy"><div className="eyebrow">A QUIETER WAY TO FIND A MOMENT</div><h2>Your footage, searchable.</h2><p>ClipFinder listens to and understands long recordings on your device. Bring a video into your library to start finding the exact moments you remember.</p><button className="secondary-button" onClick={onStart} disabled={!connected}>Try the demo queue <span>↗</span></button></div><div className="welcome-index">01 <span>/</span> 03</div></div>
    <div className="section-row"><div><h3>Getting started</h3><p>Three small steps to your first clip</p></div><span className="muted">FOUNDATION SETUP</span></div>
    <div className="steps"><Step number="01" title="Choose a video" text="Your original file always stays where it is." state="ready"/><Step number="02" title="Build its index" text="ClipFinder listens through it once." state="later"/><Step number="03" title="Ask for a moment" text="Describe what you remember." state="later"/></div>
  </>;
}

function Step({ number, title, text, state }: { number: string; title: string; text: string; state: string }) {
  return <div className="step-card"><div className={`step-number ${state}`}>{state === "ready" ? "✓" : number}</div><div><strong>{title}</strong><p>{text}</p></div><span className={`step-state ${state}`}>{state === "ready" ? "READY" : "COMING LATER"}</span></div>;
}

function Queue({ jobs, onStart, onControl }: { jobs: Job[]; onStart: () => void; onControl: (job: Job, action: "pause" | "resume" | "cancel") => void }) {
  return <>
    <div className="page-heading"><div><div className="eyebrow">PROCESSING ACTIVITY</div><h1>Queue</h1><p>Jobs run one at a time and can resume after a restart.</p></div><button className="primary-button" onClick={onStart}><span>＋</span> Start demo job</button></div>
    <div className="queue-summary"><div><span className="summary-label">TOTAL JOBS</span><strong>{jobs.length.toString().padStart(2, "0")}</strong></div><div><span className="summary-label">ACTIVE</span><strong>{jobs.filter((job) => !["completed", "cancelled", "failed"].includes(job.state)).length.toString().padStart(2, "0")}</strong></div><div className="queue-note"><span className="summary-icon">◷</span><span>Progress is saved as each stage completes.</span></div></div>
    <div className="jobs-list">{jobs.length === 0 ? <div className="empty-state"><div className="empty-icon">◷</div><strong>Nothing in the queue yet</strong><p>Start a demo job to see live progress and checkpoint recovery.</p></div> : jobs.map((job) => <JobCard key={job.id} job={job} onControl={onControl} />)}</div>
  </>;
}

function JobCard({ job, onControl }: { job: Job; onControl: (job: Job, action: "pause" | "resume" | "cancel") => void }) {
  const pct = Math.round(job.progress * 100);
  const terminal = ["completed", "cancelled", "failed"].includes(job.state);
  return <article className="job-card"><div className="job-top"><div className="job-glyph">{terminal ? "✓" : "◷"}</div><div className="job-title"><strong>Foundation demo</strong><span>{job.profile} profile · {job.id.slice(0, 8)}</span></div><span className={`status-pill ${job.state}`}>{job.state.replaceAll("_", " ")}</span></div><div className="progress-row"><div className="progress-track"><i style={{ width: `${pct}%` }} /></div><span>{pct}%</span></div><div className="job-foot"><span>CHECKPOINT SAVED · {job.updated_at ? new Date(job.updated_at).toLocaleTimeString() : "—"}</span><div>{job.state === "paused" || job.state === "interrupted" || job.state === "waiting_for_disk" ? <button onClick={() => onControl(job, "resume")}>Resume</button> : !terminal && <button onClick={() => onControl(job, "pause")}>Pause</button>}{!terminal && <button className="quiet-danger" onClick={() => onControl(job, "cancel")}>Cancel</button>}</div></div>{job.error && <div className="job-error">{job.error}</div>}</article>;
}

function Settings() {
  const [workspace, setWorkspace] = useState("Loading…");
  const [freeBytes, setFreeBytes] = useState<number | null>(null);
  const [profile, setProfile] = useState("Balanced");
  const [saved, setSaved] = useState(true);
  useEffect(() => {
    void api<{ workspace: string; free_bytes: number }>("/storage").then((storage) => { setWorkspace(storage.workspace); setFreeBytes(storage.free_bytes); }).catch(() => setWorkspace("Sidecar unavailable"));
    void api<Record<string, string>>("/settings").then((settings) => { if (settings.profile) setProfile(settings.profile); });
  }, []);
  async function saveProfile(next: string) {
    setProfile(next);
    setSaved(false);
    try { await api("/settings", { method: "PUT", body: JSON.stringify({ profile: next }) }); setSaved(true); }
    catch { setSaved(false); }
  }
  return <><div className="page-heading"><div><div className="eyebrow">PREFERENCES & STORAGE</div><h1>Settings</h1><p>Your workspace and local processing environment.</p></div></div><div className="settings-grid"><div className="settings-card"><div className="card-kicker">STORAGE</div><h3>Workspace folder</h3><p>Temporary working files and local indexes live here.</p><div className="path-box">{workspace}</div><div className="storage-footer"><span>Available space</span><strong>{freeBytes === null ? "—" : `${(freeBytes / 1024 ** 3).toFixed(1)} GB`}</strong></div></div><div className="settings-card"><div className="card-kicker">PRIVACY</div><h3>Local-only mode</h3><p>Files and processing stay on this device.</p><div className="setting-toggle-row"><span><i className="connection-dot online"/> Network access</span><strong>OFF</strong></div></div><div className="settings-card"><div className="card-kicker">PROCESSING</div><h3>Default profile</h3><p>Profiles adjust speed and search detail.</p><select value={profile} onChange={(event) => void saveProfile(event.target.value)}><option>Efficiency</option><option>Balanced</option><option>Quality</option></select><small className="setting-hint">{saved ? "Saved locally · all profiles share the same models." : "Saving locally…"}</small></div><div className="settings-card version-card"><div className="brand-mark small">CF</div><div><h3>ClipFinder Offline</h3><p>Foundation preview · v0.1.0</p></div><span className="local-badge"><span/> LOCAL</span></div></div></>;
}
