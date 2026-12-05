import type { Job } from "../api";

type Props = {
  jobs: Job[];
  onControl: (job: Job, action: "pause" | "resume" | "cancel") => void;
  onPauseAll: () => void;
  onResumeAll: () => void;
  onClearHistory: () => void;
  onDeleteJob: (jobId: string) => void;
};

const TERMINAL_STATES = ["completed", "cancelled", "failed"];
const PAUSED_STATES = ["paused", "interrupted", "waiting_for_disk"];

const STAGES = [
  { key: "preparing", label: "1. Audio / Captions" },
  { key: "evaluating", label: "2. AI Moment Scan" },
  { key: "inspecting_visuals", label: "3. Clip Slicing + Auto-Cam" },
  { key: "finalizing", label: "4. Render & Temp Cleanup" },
];

function parseCompletedStages(checkpoint: string | null): Set<string> {
  if (!checkpoint) return new Set();
  try {
    const parsed = JSON.parse(checkpoint) as { completed_stages?: string[] };
    return new Set(parsed.completed_stages ?? []);
  } catch {
    return new Set();
  }
}

export function QueueView({
  jobs,
  onControl,
  onPauseAll,
  onResumeAll,
  onClearHistory,
  onDeleteJob,
}: Props) {
  const runningCount = jobs.filter((j) => !TERMINAL_STATES.includes(j.state) && !PAUSED_STATES.includes(j.state)).length;
  const pausedCount = jobs.filter((j) => PAUSED_STATES.includes(j.state)).length;
  const historyCount = jobs.filter((j) => TERMINAL_STATES.includes(j.state)).length;
  const showResume = runningCount === 0 && pausedCount > 0;

  return (
    <div className="full-pane">
      <div className="queue-header">
        <div>
          <h2>Automated Background Pipeline</h2>
          <p className="prose-muted">
            Each stream runs hands-off in the background: captions or lightweight audio first, AI hook
            ranking, targeted 1080p clip slicing via yt-dlp, CPU-friendly FFmpeg 9:16 rendering, and
            automatic temp audio deletion.
          </p>
        </div>
        <div className="queue-toolbar">
          <button
            type="button"
            className="btn-secondary"
            disabled={!showResume && runningCount === 0}
            onClick={showResume ? onResumeAll : onPauseAll}
          >
            {showResume ? "Resume" : "Pause"}
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={historyCount === 0}
            onClick={onClearHistory}
          >
            {historyCount > 0 ? `Clear (${historyCount})` : "Clear"}
          </button>
        </div>
      </div>

      {jobs.length === 0 ? (
        <div className="empty-pane">
          <p>No background runs yet. Paste a YouTube or Twitch link in Clipper Studio to begin.</p>
        </div>
      ) : (
        <div className="queue-list">
          {jobs.map((job) => {
            const pct = Math.round(job.progress * 100);
            const completed = parseCompletedStages(job.checkpoint);
            const terminal = ["completed", "cancelled", "failed"].includes(job.state);

            return (
              <article key={job.id} className="queue-item">
                <div className="queue-item-top">
                  <div>
                    <strong>
                      {job.type === "campaign" ? "Campaign Clip Run" : "Background Job"} ·{" "}
                      <span className="mono">{job.id.slice(0, 8)}</span>
                    </strong>
                    <div className="muted-inline">
                      Profile: {job.profile} · Updated{" "}
                      {job.updated_at ? new Date(job.updated_at).toLocaleTimeString() : "—"}
                    </div>
                  </div>
                  <span className={`badge ${job.state === "completed" ? "badge-lime" : ""}`}>
                    {job.state.replaceAll("_", " ")} · {pct}%
                  </span>
                </div>

                <div
                  className="meter-track"
                  role="progressbar"
                  aria-valuenow={pct}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  <div className="meter-fill" style={{ width: `${pct}%` }} />
                </div>

                <div className="stage-steps">
                  {STAGES.map((stage) => {
                    const done = completed.has(stage.key) || job.state === "completed";
                    return (
                      <div key={stage.key} className={`step-item ${done ? "done" : ""}`}>
                        <strong>{stage.label}</strong>
                        <div className="muted-inline">
                          {done ? "Completed" : job.state === stage.key ? "In progress…" : "Pending"}
                        </div>
                      </div>
                    );
                  })}
                </div>

                {job.error && <div className="error-banner">{job.error}</div>}

                {terminal && (
                  <div className="queue-controls">
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => onDeleteJob(job.id)}
                    >
                      Clear
                    </button>
                  </div>
                )}

                {!terminal && (
                  <div className="queue-controls">
                    {["paused", "interrupted", "waiting_for_disk"].includes(job.state) ? (
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => onControl(job, "resume")}
                      >
                        Resume
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => onControl(job, "pause")}
                      >
                        Pause
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => onControl(job, "cancel")}
                    >
                      Cancel
                    </button>
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
