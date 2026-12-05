import { useEffect, useState } from "react";
import {
  api,
  clipFileUrl,
  type Campaign,
  type CaptionStyle,
  type Clip,
  type DurationPreset,
  type LayoutMode,
  type ModelInfo,
} from "../api";
import { DownloadIcon, PlayIcon, RefreshIcon, TrashIcon } from "./Icons";

type Props = {
  campaigns: Campaign[];
  clips: Clip[];
  selectedClipId: string | null;
  modelsByProvider: Record<string, ModelInfo[]>;
  onSelectClip: (id: string) => void;
  onCampaignStarted: (campaign: Campaign) => void;
  onClipUpdated: (clip: Clip) => void;
  onCampaignDeleted: (campaignId: string) => void;
  onError: (msg: string) => void;
};

const QUICK_PROMPTS = [
  { label: "Funny moments", value: "funny moments and contagious laughs" },
  { label: "Unbelievable moments", value: "unbelievable gaming clutches and loud reactions" },
  { label: "Podcast hot takes", value: "controversial hot takes and debate peaks" },
  { label: "Story payoffs", value: "wild story payoffs with strong 1-second hook" },
];

const LAYOUT_OPTIONS: { id: Exclude<LayoutMode, "auto">; label: string }[] = [
  { id: "gaming_split_cam", label: "Gaming Split-Cam" },
  { id: "podcast_dual_stack", label: "Podcast Dual-Stack" },
  { id: "cinema_blur", label: "Cinema Blur (No Cam)" },
  { id: "full_9_16", label: "Full 9:16 Speaker" },
];

const CAPTION_OPTIONS: { id: CaptionStyle; label: string }[] = [
  { id: "hormozi_pop", label: "Hormozi Pop (1–3w)" },
  { id: "submagic_neon", label: "Submagic Neon" },
  { id: "clean_karaoke", label: "Clean Karaoke Fill" },
  { id: "minimal_box", label: "Minimal Punch Box" },
  { id: "off", label: "Captions Off" },
];

function formatTime(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  return hrs > 0
    ? `${hrs.toString().padStart(2, "0")}:${mins.toString().padStart(2, "0")}:${secs.toString().padStart(2, "0")}`
    : `${mins.toString().padStart(2, "0")}:${secs.toString().padStart(2, "0")}`;
}

export function StudioView({
  campaigns,
  clips,
  selectedClipId,
  modelsByProvider,
  onSelectClip,
  onCampaignStarted,
  onClipUpdated,
  onCampaignDeleted,
  onError,
}: Props) {
  const [url, setUrl] = useState("");
  const [prompt, setPrompt] = useState("funny moments, unbelievable clutches");
  const [userSelectedModel, setUserSelectedModel] = useState<string | null>(null);
  const [customModelId, setCustomModelId] = useState("");
  const [durationPreset, setDurationPreset] = useState<DurationPreset>("standard_30_60");
  const [defaultCaption, setDefaultCaption] = useState<CaptionStyle>("hormozi_pop");
  const [submitting, setSubmitting] = useState(false);

  const defaultProviderModel = (() => {
    for (const p of ["gemini", "claude", "openai", "ollama"] as const) {
      const list = modelsByProvider[p];
      if (list && list.length > 0) return `${p}::${list[0]!.id}`;
    }
    return "ollama::qwen2.5:3b";
  })();
  const providerModel = userSelectedModel ?? defaultProviderModel;

  const [activeCampaignId, setActiveCampaignId] = useState<string>("all");
  const [outputMode, setOutputMode] = useState<"edited" | "raw">("edited");
  const [showSafeZone, setShowSafeZone] = useState(true);
  const [apiBaseUrl, setApiBaseUrl] = useState<string>("http://127.0.0.1:8765");

  // Per-clip draft edits keyed by clip id + updated_at (avoids setState in useEffect)
  const visibleClips =
    activeCampaignId === "all"
      ? clips
      : clips.filter((clip) => clip.campaign_id === activeCampaignId);
  const selectedClip =
    visibleClips.find((c) => c.id === selectedClipId) ?? visibleClips[0] ?? null;

  const clipKey = selectedClip ? `${selectedClip.id}:${selectedClip.updated_at}` : "none";
  const [draftState, setDraftState] = useState<{
    key: string;
    layout: Exclude<LayoutMode, "auto">;
    caption: CaptionStyle;
    chunkSize: number;
    transcript: string;
    trimStartDelta: number;
    trimEndDelta: number;
  }>({
    key: "none",
    layout: "gaming_split_cam",
    caption: "hormozi_pop",
    chunkSize: 2,
    transcript: "",
    trimStartDelta: 0,
    trimEndDelta: 0,
  });

  const activeDraft =
    draftState.key === clipKey
      ? draftState
      : {
          key: clipKey,
          layout: selectedClip?.active_layout ?? "gaming_split_cam",
          caption: selectedClip?.caption_style ?? "hormozi_pop",
          chunkSize: selectedClip?.caption_chunk_size || 2,
          transcript: selectedClip?.transcript_text || "",
          trimStartDelta: 0,
          trimEndDelta: 0,
        };

  const draftLayout = activeDraft.layout;
  const draftCaption = activeDraft.caption;
  const draftChunkSize = activeDraft.chunkSize;
  const draftTranscript = activeDraft.transcript;
  const trimStartDelta = activeDraft.trimStartDelta;
  const trimEndDelta = activeDraft.trimEndDelta;

  function patchDraft(partial: Partial<typeof activeDraft>) {
    setDraftState({ ...activeDraft, key: clipKey, ...partial });
  }

  const [rerendering, setRerendering] = useState(false);

  useEffect(() => {
    let active = true;
    void clipFileUrl("probe", "edited").then((sample) => {
      if (!active) return;
      const idx = sample.indexOf("/clips/");
      if (idx > 0) setApiBaseUrl(sample.slice(0, idx));
    });
    return () => {
      active = false;
    };
  }, []);

  const selectedVariant = outputMode === "edited" ? "edited" : "raw_9_16";
  const hasSelectedVideo = selectedClip
    ? selectedVariant === "edited"
      ? Boolean(selectedClip.edited_vertical_path)
      : Boolean(selectedClip.raw_vertical_path)
    : false;
  const videoSrc =
    selectedClip && hasSelectedVideo
      ? `${apiBaseUrl}/clips/${encodeURIComponent(selectedClip.id)}/file/${selectedVariant}?v=${encodeURIComponent(selectedClip.updated_at)}`
      : null;
  const raw16Url =
    selectedClip && selectedClip.source_slice_path
      ? `${apiBaseUrl}/clips/${encodeURIComponent(selectedClip.id)}/file/raw_16_9?v=${encodeURIComponent(selectedClip.updated_at)}`
      : null;

  async function handleStartCampaign(e: React.FormEvent) {
    e.preventDefault();
    if (!url.trim()) {
      onError("Paste a completed YouTube or Twitch VOD link first.");
      return;
    }
    setSubmitting(true);
    onError("");
    try {
      const [provider, rawModel] = providerModel.split("::");
      const model_id = rawModel === "__custom__" ? customModelId.trim() : rawModel;
      if (!model_id) {
        onError("Enter a custom model ID or pick one from the list.");
        return;
      }
      const campaign = await api<Campaign>("/campaigns", {
        method: "POST",
        body: JSON.stringify({
          url: url.trim(),
          prompt: prompt.trim() || "funny and unbelievable moments",
          provider,
          model_id,
          clip_duration_preset: durationPreset,
          default_layout: "auto",
          default_caption_style: defaultCaption,
        }),
      });
      onCampaignStarted(campaign);
      setActiveCampaignId(campaign.id);
      setUrl("");
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to start campaign");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleRerender() {
    if (!selectedClip) return;
    setRerendering(true);
    onError("");
    try {
      const updated = await api<Clip>(`/clips/${selectedClip.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          active_layout: draftLayout,
          caption_style: draftCaption,
          caption_chunk_size: draftChunkSize,
          transcript_text: draftTranscript,
          trim_start_delta: trimStartDelta,
          trim_end_delta: trimEndDelta,
        }),
      });
      onClipUpdated(updated);
      patchDraft({ trimStartDelta: 0, trimEndDelta: 0 });
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to re-render clip");
    } finally {
      setRerendering(false);
    }
  }

  async function handleDeleteCampaign(campaignId: string) {
    try {
      await api(`/campaigns/${campaignId}`, { method: "DELETE" });
      onCampaignDeleted(campaignId);
      if (activeCampaignId === campaignId) setActiveCampaignId("all");
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to delete campaign");
    }
  }

  async function triggerDownload(clipId: string, variant: "edited" | "raw_9_16" | "raw_16_9") {
    const fileUrl = await clipFileUrl(clipId, variant);
    window.open(fileUrl, "_blank", "noopener");
  }

  const ollamaModels =
    modelsByProvider.ollama && modelsByProvider.ollama.length > 0
      ? modelsByProvider.ollama
      : [
          { id: "qwen2.5:3b", label: "Ollama — qwen2.5:3b (CPU-Safe)", provider: "ollama", cpu_friendly: true },
          { id: "llama3.2:3b", label: "Ollama — llama3.2:3b (CPU-Safe)", provider: "ollama", cpu_friendly: true },
        ];
  const geminiModels =
    modelsByProvider.gemini && modelsByProvider.gemini.length > 0
      ? modelsByProvider.gemini
      : [
          { id: "gemini-2.5-flash", label: "Gemini 2.5 Flash", provider: "gemini", cpu_friendly: false },
          { id: "gemini-2.5-pro", label: "Gemini 2.5 Pro", provider: "gemini", cpu_friendly: false },
        ];
  const claudeModels =
    modelsByProvider.claude && modelsByProvider.claude.length > 0
      ? modelsByProvider.claude
      : [
          { id: "claude-3-5-haiku-latest", label: "Claude Haiku", provider: "claude", cpu_friendly: false },
          { id: "claude-sonnet-4-20250514", label: "Claude Sonnet 4", provider: "claude", cpu_friendly: false },
        ];
  const openaiModels =
    modelsByProvider.openai && modelsByProvider.openai.length > 0
      ? modelsByProvider.openai
      : [
          { id: "gpt-4.1-mini", label: "ChatGPT — GPT-4.1 mini", provider: "openai", cpu_friendly: false },
          { id: "gpt-4.1", label: "ChatGPT — GPT-4.1", provider: "openai", cpu_friendly: false },
        ];

  const isCustomModel = providerModel.endsWith("::__custom__");

  return (
    <div className="studio-content">
      <form className="ingest-bar" onSubmit={(e) => void handleStartCampaign(e)}>
        <div className="ingest-grid">
          <div className="field">
            <label htmlFor="stream-url">YouTube or Twitch VOD Link</label>
            <input
              id="stream-url"
              className="input"
              type="url"
              placeholder="https://www.twitch.tv/videos/... or https://youtube.com/watch?v=..."
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          </div>

          <div className="field">
            <label htmlFor="moment-prompt">What moments should AI find?</label>
            <input
              id="moment-prompt"
              className="input"
              type="text"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
            />
          </div>

          <div className="field">
            <label htmlFor="model-select">AI Model Provider</label>
            <select
              id="model-select"
              className="select"
              value={providerModel}
              onChange={(e) => setUserSelectedModel(e.target.value)}
            >
              <optgroup label="Local · Free (Ollama)">
                {ollamaModels.map((m) => (
                  <option key={`ollama::${m.id}`} value={`ollama::${m.id}`}>
                    {m.label}
                  </option>
                ))}
                <option value="ollama::__custom__">Ollama — Custom model ID…</option>
              </optgroup>
              <optgroup label="Google Gemini API">
                {geminiModels.map((m) => (
                  <option key={`gemini::${m.id}`} value={`gemini::${m.id}`}>
                    {m.label}
                  </option>
                ))}
                <option value="gemini::__custom__">Gemini — Custom model ID…</option>
              </optgroup>
              <optgroup label="Anthropic Claude API">
                {claudeModels.map((m) => (
                  <option key={`claude::${m.id}`} value={`claude::${m.id}`}>
                    {m.label}
                  </option>
                ))}
                <option value="claude::__custom__">Claude — Custom model ID…</option>
              </optgroup>
              <optgroup label="OpenAI ChatGPT API">
                {openaiModels.map((m) => (
                  <option key={`openai::${m.id}`} value={`openai::${m.id}`}>
                    {m.label}
                  </option>
                ))}
                <option value="openai::__custom__">ChatGPT — Custom model ID…</option>
              </optgroup>
            </select>
          </div>

          <button type="submit" className="btn-primary" disabled={submitting}>
            <PlayIcon size={16} />
            {submitting ? "Queuing…" : "Find & Prepare Shorts"}
          </button>
        </div>

        {isCustomModel && (
          <div className="custom-model-row">
            <label htmlFor="custom-model-id">Custom Model ID</label>
            <input
              id="custom-model-id"
              className="input"
              placeholder="e.g. claude-opus-4-20250514 or qwen2.5:7b"
              value={customModelId}
              onChange={(e) => setCustomModelId(e.target.value)}
            />
          </div>
        )}

        <div className="ingest-meta">
          <div className="prompt-chips">
            <span className="muted-inline">Quick prompts:</span>
            {QUICK_PROMPTS.map((chip) => (
              <button
                key={chip.label}
                type="button"
                className="chip"
                onClick={() => setPrompt(chip.value)}
              >
                {chip.label}
              </button>
            ))}
          </div>

          <div className="campaign-defaults">
            <label className="inline-select">
              <span>Clip length</span>
              <select
                className="select compact-select"
                value={durationPreset}
                onChange={(e) => setDurationPreset(e.target.value as DurationPreset)}
              >
                <option value="punchy_15_35">15–35s Punchy</option>
                <option value="standard_30_60">30–60s Shorts</option>
                <option value="monetized_60_90">60–90s Monetized</option>
              </select>
            </label>
            <label className="inline-select">
              <span>Default captions</span>
              <select
                className="select compact-select"
                value={defaultCaption}
                onChange={(e) => setDefaultCaption(e.target.value as CaptionStyle)}
              >
                {CAPTION_OPTIONS.map((opt) => (
                  <option key={opt.id} value={opt.id}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>
      </form>

      <div className="workbench">
        {/* Left Pane: Candidate Moments */}
        <section className="pane" aria-label="Detected moments">
          <div className="pane-head">
            <h2>Found Moments ({visibleClips.length})</h2>
            <div className="campaign-filter">
              {campaigns.length > 0 && (
                <>
                  <select
                    aria-label="Filter by stream campaign"
                    className="select compact-select"
                    value={activeCampaignId}
                    onChange={(e) => setActiveCampaignId(e.target.value)}
                  >
                    <option value="all">All runs ({campaigns.length})</option>
                    {campaigns.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.title || c.url}
                      </option>
                    ))}
                  </select>
                  {activeCampaignId !== "all" && (
                    <button
                      type="button"
                      className="btn-icon-danger"
                      title="Delete campaign clips to free disk space"
                      onClick={() => void handleDeleteCampaign(activeCampaignId)}
                    >
                      <TrashIcon size={16} />
                    </button>
                  )}
                </>
              )}
            </div>
          </div>

          {visibleClips.length === 0 ? (
            <div className="empty-pane">
              <p>Paste a YouTube or Twitch VOD URL above to run your first background campaign.</p>
              <p className="muted-inline">
                ClipFinder grabs captions or lightweight audio first (~45 MB/hr), slices only winning
                moments, auto-detects streamer facecams on CPU, and cleans temp audio automatically.
              </p>
            </div>
          ) : (
            <div className="clip-list">
              {visibleClips.map((clip) => {
                const isSelected = selectedClip?.id === clip.id;
                const duration = Math.max(1, Math.round(clip.end - clip.start));
                return (
                  <article
                    key={clip.id}
                    className={`clip-row ${isSelected ? "selected" : ""}`}
                    onClick={() => onSelectClip(clip.id)}
                  >
                    <div className="clip-row-top">
                      <span className="clip-title">{clip.title}</span>
                      <span className="score-pill">{Math.round(clip.hook_score)} Hook</span>
                    </div>
                    <div className="mono muted-inline">
                      {formatTime(clip.start)} – {formatTime(clip.end)} ({duration}s) ·{" "}
                      {clip.active_layout.replaceAll("_", " ")}
                    </div>
                    <p className="clip-reason">{clip.reason}</p>
                    <div className="clip-actions">
                      {clip.edited_vertical_path ? (
                        <button
                          type="button"
                          className="btn-mini-edited"
                          onClick={(e) => {
                            e.stopPropagation();
                            void triggerDownload(clip.id, "edited");
                          }}
                        >
                          <DownloadIcon size={14} /> Download Edited 9:16
                        </button>
                      ) : (
                        <span className="badge">{clip.status}</span>
                      )}
                      {clip.raw_vertical_path && (
                        <button
                          type="button"
                          className="btn-mini-raw"
                          onClick={(e) => {
                            e.stopPropagation();
                            void triggerDownload(clip.id, "raw_9_16");
                          }}
                        >
                          Download Raw
                        </button>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>

        {/* Center Pane: Live 9:16 Vertical Monitor */}
        <section className="pane stage-pane" aria-label="9:16 vertical preview">
          <div className="pane-head">
            <h2>9:16 Preview</h2>
            <span className="mono">1080 × 1920</span>
          </div>

          <div className="phone-frame">
            {videoSrc ? (
              <video
                key={videoSrc}
                src={videoSrc}
                controls
                playsInline
                className="phone-video"
              />
            ) : (
              <div className="phone-placeholder">
                <div className="phone-cam-top">
                  <span className="stage-tag">
                    {draftLayout === "gaming_split_cam"
                      ? "Auto Facecam (36%)"
                      : draftLayout === "podcast_dual_stack"
                        ? "Speaker 1 (50%)"
                        : draftLayout === "cinema_blur"
                          ? "Ambient Blur"
                          : "Full 9:16 Focus"}
                  </span>
                </div>
                <div className="phone-gameplay-bottom">
                  {outputMode === "edited" && draftCaption !== "off" && (
                    <div className={`caption-preview caption-${draftCaption}`}>
                      {(draftTranscript || "NO SHOT HE HIT THAT!").slice(0, 32)}
                    </div>
                  )}
                  <span className="muted-inline">
                    {selectedClip ? "Rendering clip preview…" : "Select a moment to preview"}
                  </span>
                </div>
              </div>
            )}

            {showSafeZone && (
              <div className="safe-zone-overlay" aria-hidden="true">
                <span className="safe-zone-label">TikTok / Shorts UI Safe Zone</span>
              </div>
            )}
          </div>

          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={showSafeZone}
              onChange={(e) => setShowSafeZone(e.target.checked)}
            />
            Show platform UI safe-zone overlay
          </label>
        </section>

        {/* Right Pane: Output & Caption Inspector */}
        <section className="pane" aria-label="Clip output configuration">
          <div className="pane-head">
            <h2>Output &amp; Style</h2>
            <span>{selectedClip ? "Selected clip" : "No clip selected"}</span>
          </div>

          <div className="inspector-group">
            <span className="group-title">Output Mode</span>
            <div className="segmented" role="group" aria-label="Raw or Edited output">
              <button
                type="button"
                className="seg-btn"
                aria-pressed={outputMode === "edited"}
                onClick={() => setOutputMode("edited")}
              >
                Edited 9:16 Short
              </button>
              <button
                type="button"
                className="seg-btn"
                aria-pressed={outputMode === "raw"}
                onClick={() => setOutputMode("raw")}
              >
                Raw Cut
              </button>
            </div>
          </div>

          <div className="inspector-group">
            <span className="group-title">
              9:16 Framing{" "}
              {selectedClip && (
                <span className="muted-inline">
                  (Auto: {selectedClip.detected_layout.replaceAll("_", " ")})
                </span>
              )}
            </span>
            <div className="option-grid">
              {LAYOUT_OPTIONS.map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  className="preset-btn"
                  aria-pressed={draftLayout === opt.id}
                  onClick={() => patchDraft({ layout: opt.id })}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          <div className={`inspector-group ${outputMode === "raw" ? "dimmed-group" : ""}`}>
            <span className="group-title">Caption Format &amp; Style</span>
            <div className="option-grid">
              {CAPTION_OPTIONS.map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  className="preset-btn"
                  aria-pressed={draftCaption === opt.id}
                  onClick={() => patchDraft({ caption: opt.id })}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            <label className="field">
              <span>Words per caption chunk</span>
              <select
                className="select"
                value={draftChunkSize}
                onChange={(e) => patchDraft({ chunkSize: Number(e.target.value) })}
              >
                <option value={2}>1–2 words (Fast viral punch)</option>
                <option value={3}>3–4 words (Balanced)</option>
                <option value={5}>Short line (Karaoke)</option>
              </select>
            </label>
          </div>

          {selectedClip && (
            <div className="inspector-group">
              <span className="group-title">Hook Trim &amp; Caption Fix</span>
              <div className="trim-row">
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => patchDraft({ trimStartDelta: Math.max(-2, trimStartDelta - 1) })}
                >
                  Start -1s ({trimStartDelta >= 0 ? `+${trimStartDelta}` : trimStartDelta}s)
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => patchDraft({ trimEndDelta: Math.min(2, trimEndDelta + 1) })}
                >
                  End +1s ({trimEndDelta >= 0 ? `+${trimEndDelta}` : trimEndDelta}s)
                </button>
              </div>
              <label className="field">
                <span>Caption text (fix misheard slang)</span>
                <textarea
                  className="textarea"
                  rows={2}
                  value={draftTranscript}
                  onChange={(e) => patchDraft({ transcript: e.target.value })}
                />
              </label>
            </div>
          )}

          <div className="inspector-actions">
            <button
              type="button"
              className="btn-primary"
              disabled={!selectedClip || rerendering}
              onClick={() => void handleRerender()}
            >
              <RefreshIcon size={16} />
              {rerendering ? "Re-rendering on CPU…" : "Apply & Re-render Clip"}
            </button>
            {raw16Url && (
              <a className="btn-secondary" href={raw16Url} target="_blank" rel="noreferrer">
                <DownloadIcon size={16} /> Download Untouched 16:9 Slice
              </a>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
