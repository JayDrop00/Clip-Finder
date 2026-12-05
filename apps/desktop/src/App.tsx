import { useCallback, useEffect, useState } from "react";
import {
  api,
  listenToEvents,
  type Campaign,
  type Job,
  type ModelInfo,
  type ProviderStatus,
  type StorageStatus,
  type ToolchainStatus,
} from "./api";
import { ModelsIcon, QueueIcon, StudioIcon } from "./components/Icons";
import { ModelsDiskView } from "./components/ModelsDiskView";
import { QueueView } from "./components/QueueView";
import { StudioView } from "./components/StudioView";
import { useStore } from "./store";

type Screen = "studio" | "queue" | "models";

function formatSize(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  return `${Math.max(0, Math.round(bytes / 1024 ** 2))} MB`;
}

export default function App() {
  const [screen, setScreen] = useState<Screen>("studio");
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState("");
  const [storage, setStorage] = useState<StorageStatus | null>(null);
  const [toolchain, setToolchain] = useState<ToolchainStatus | null>(null);
  const [providers, setProviders] = useState<ProviderStatus[]>([]);
  const [modelsByProvider, setModelsByProvider] = useState<Record<string, ModelInfo[]>>({});
  const [cookiesBrowser, setCookiesBrowser] = useState("none");

  const jobs = useStore((state) => state.jobs);
  const campaigns = useStore((state) => state.campaigns);
  const clips = useStore((state) => state.clips);
  const selectedClipId = useStore((state) => state.selectedClipId);
  const setJobs = useStore((state) => state.setJobs);
  const updateJob = useStore((state) => state.updateJob);
  const removeJob = useStore((state) => state.removeJob);
  const setCampaigns = useStore((state) => state.setCampaigns);
  const upsertCampaign = useStore((state) => state.upsertCampaign);
  const setClips = useStore((state) => state.setClips);
  const upsertClip = useStore((state) => state.upsertClip);
  const setSelectedClipId = useStore((state) => state.setSelectedClipId);

  const loadWorkspaceData = useCallback(async () => {
    const [nextJobs, nextCampaigns, nextStorage, nextToolchain, nextProviders, settings] =
      await Promise.all([
        api<Job[]>("/jobs"),
        api<Campaign[]>("/campaigns"),
        api<StorageStatus>("/storage"),
        api<ToolchainStatus>("/system/toolchain"),
        api<ProviderStatus[]>("/providers"),
        api<Record<string, string>>("/settings"),
      ]);
    setJobs(nextJobs);
    setCampaigns(nextCampaigns);
    const allClips = nextCampaigns.flatMap((c) => c.clips ?? []);
    setClips(allClips);
    setStorage(nextStorage);
    setToolchain(nextToolchain);
    setProviders(nextProviders);
    if (settings.cookies_browser) setCookiesBrowser(settings.cookies_browser);

    const modelEntries = await Promise.all(
      nextProviders.map(async (p) => {
        try {
          const list = await api<ModelInfo[]>(`/providers/${p.provider}/models`);
          return [p.provider, list] as const;
        } catch {
          return [p.provider, [] as ModelInfo[]] as const;
        }
      }),
    );
    setModelsByProvider(Object.fromEntries(modelEntries));
  }, [setCampaigns, setClips, setJobs]);

  useEffect(() => {
    let stop: (() => void) | undefined;
    let disposed = false;
    let wasConnected = false;

    const poll = async () => {
      try {
        await api<{ status: string }>("/health");
        if (disposed) return;
        setConnected(true);
        if (!wasConnected) {
          await loadWorkspaceData();
        }
        wasConnected = true;
      } catch {
        wasConnected = false;
        if (!disposed) setConnected(false);
      }
    };

    void poll();
    const timer = window.setInterval(() => void poll(), 3000);
    void listenToEvents((event) => {
      setConnected(true);
      if (event.job) updateJob(event.job);
      if (event.clip) upsertClip(event.clip);
      if (event.campaign) upsertCampaign(event.campaign);
      if (event.job?.state === "completed") {
        void api<StorageStatus>("/storage").then(setStorage).catch(() => {});
      }
    }).then((unsubscribe) => {
      stop = unsubscribe;
    });

    return () => {
      disposed = true;
      window.clearInterval(timer);
      stop?.();
    };
  }, [loadWorkspaceData, updateJob, upsertCampaign, upsertClip]);

  async function controlJob(job: Job, action: "pause" | "resume" | "cancel") {
    try {
      updateJob(await api<Job>(`/jobs/${job.id}/${action}`, { method: "POST" }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Job action failed");
    }
  }

  async function pauseAll() {
    try {
      setJobs(await api<Job[]>("/jobs/pause-all", { method: "POST" }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Pause failed");
    }
  }

  async function resumeAll() {
    try {
      setJobs(await api<Job[]>("/jobs/resume-all", { method: "POST" }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Resume failed");
    }
  }

  async function refreshCampaigns() {
    const nextCampaigns = await api<Campaign[]>("/campaigns");
    setCampaigns(nextCampaigns);
    setClips(nextCampaigns.flatMap((c) => c.clips ?? []));
    setStorage(await api<StorageStatus>("/storage"));
  }

  async function clearHistory() {
    try {
      const result = await api<{ cleared: number; jobs: Job[] }>("/jobs/history", {
        method: "DELETE",
      });
      setJobs(result.jobs);
      await refreshCampaigns();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Clear failed");
    }
  }

  async function deleteJob(jobId: string) {
    try {
      await api(`/jobs/${jobId}`, { method: "DELETE" });
      removeJob(jobId);
      await refreshCampaigns();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Clear failed");
    }
  }

  async function saveCookies(browser: string) {
    setCookiesBrowser(browser);
    try {
      await api("/settings", {
        method: "PUT",
        body: JSON.stringify({ cookies_browser: browser }),
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save browser cookie preference");
    }
  }

  const activeJobsCount = jobs.filter(
    (job) => !["completed", "cancelled", "failed"].includes(job.state),
  ).length;

  const usedPct =
    storage && storage.total_bytes > 0
      ? Math.min(100, Math.max(2, Math.round((storage.workspace_used_bytes / storage.total_bytes) * 100)))
      : 4;

  const titles: Record<Screen, string> = {
    studio: "Clipper Studio",
    queue: "Background Queue",
    models: "Models & Disk",
  };

  return (
    <div className="studio-shell">
      <aside className="rail" aria-label="Primary navigation">
        <div className="brand">
          <div className="brand-mark">CF</div>
          <div>
            <span className="brand-name">ClipFinder</span>
            <span className="brand-sub">Localhost Shorts Studio</span>
          </div>
        </div>

        <nav className="nav-list" aria-label="Workspace views">
          <button
            type="button"
            className="nav-btn"
            aria-current={screen === "studio" ? "page" : undefined}
            onClick={() => setScreen("studio")}
          >
            <StudioIcon />
            Clipper Studio
          </button>
          <button
            type="button"
            className="nav-btn"
            aria-current={screen === "queue" ? "page" : undefined}
            onClick={() => setScreen("queue")}
          >
            <QueueIcon />
            Background Queue
            {activeJobsCount > 0 && <span className="nav-count">{activeJobsCount}</span>}
          </button>
          <button
            type="button"
            className="nav-btn"
            aria-current={screen === "models" ? "page" : undefined}
            onClick={() => setScreen("models")}
          >
            <ModelsIcon />
            Models &amp; Disk
          </button>
        </nav>

        <div className="rail-disk" aria-label="Disk and hardware status">
          <div className="disk-row tabular">
            <span>Clips workspace</span>
            <strong>{storage ? formatSize(storage.workspace_used_bytes) : "—"}</strong>
          </div>
          <div className="disk-row tabular">
            <span>Available disk</span>
            <strong>{storage ? `${formatSize(storage.free_bytes)} free` : "—"}</strong>
          </div>
          <div
            className="meter-track"
            role="progressbar"
            aria-label="Workspace disk footprint"
            aria-valuenow={usedPct}
            aria-valuemin={0}
            aria-valuemax={100}
          >
            <div className="meter-fill" style={{ width: `${usedPct}%` }} />
          </div>
          <div className="cpu-status">
            <span className={`dot-status ${connected ? "online" : ""}`} aria-hidden="true" />
            <span>
              {connected
                ? toolchain?.gpu_detected
                  ? "Local Engine Ready (GPU + CPU)"
                  : "CPU-Only Ready (INT8 + FFmpeg)"
                : "Connecting to localhost API…"}
            </span>
          </div>
        </div>
      </aside>

      <main className="workspace">
        <header className="topbar">
          <div className="topbar-title">
            <h1>{titles[screen]}</h1>
            <span className="badge badge-lime">9:16 Shorts Locked</span>
          </div>
          <div className="topbar-telemetry tabular">
            <span>
              Auto-clean temp audio: <strong>ON</strong>
            </span>
            <span>
              Audio-first slicing: <strong>~200–400 MB / stream</strong>
            </span>
          </div>
        </header>

        {error && (
          <div className="error-strip" role="alert">
            <span>{error}</span>
            <button type="button" className="btn-secondary" onClick={() => setError("")}>
              Dismiss
            </button>
          </div>
        )}

        {screen === "studio" && (
          <StudioView
            campaigns={campaigns}
            clips={clips}
            selectedClipId={selectedClipId}
            modelsByProvider={modelsByProvider}
            onSelectClip={setSelectedClipId}
            onCampaignStarted={(campaign) => {
              upsertCampaign(campaign);
              setScreen("queue");
            }}
            onClipUpdated={(clip) => upsertClip(clip)}
            onCampaignDeleted={(campaignId) => {
              setCampaigns(campaigns.filter((c) => c.id !== campaignId));
              setClips(clips.filter((c) => c.campaign_id !== campaignId));
              void api<StorageStatus>("/storage").then(setStorage).catch(() => {});
            }}
            onError={setError}
          />
        )}

        {screen === "queue" && (
          <QueueView
            jobs={jobs}
            onControl={(j, a) => void controlJob(j, a)}
            onPauseAll={() => void pauseAll()}
            onResumeAll={() => void resumeAll()}
            onClearHistory={() => void clearHistory()}
            onDeleteJob={(id) => void deleteJob(id)}
          />
        )}

        {screen === "models" && (
          <ModelsDiskView
            providers={providers}
            modelsByProvider={modelsByProvider}
            toolchain={toolchain}
            storage={storage}
            cookiesBrowser={cookiesBrowser}
            onRefreshAll={loadWorkspaceData}
            onSaveCookies={saveCookies}
            onError={setError}
          />
        )}
      </main>
    </div>
  );
}
