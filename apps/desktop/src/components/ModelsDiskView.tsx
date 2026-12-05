import { useState } from "react";
import {
  api,
  type ModelInfo,
  type ProviderStatus,
  type StorageStatus,
  type ToolchainStatus,
} from "../api";
import { RefreshIcon } from "./Icons";

type Props = {
  providers: ProviderStatus[];
  modelsByProvider: Record<string, ModelInfo[]>;
  toolchain: ToolchainStatus | null;
  storage: StorageStatus | null;
  cookiesBrowser: string;
  onRefreshAll: () => Promise<void>;
  onSaveCookies: (browser: string) => Promise<void>;
  onError: (msg: string) => void;
};

function formatBytes(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  return `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;
}

export function ModelsDiskView({
  providers,
  modelsByProvider,
  toolchain,
  storage,
  cookiesBrowser,
  onRefreshAll,
  onSaveCookies,
  onError,
}: Props) {
  const [editingProvider, setEditingProvider] = useState<string | null>(null);
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [ollamaUrl, setOllamaUrl] = useState("http://127.0.0.1:11434");
  const [saving, setSaving] = useState(false);
  const [installingFfmpeg, setInstallingFfmpeg] = useState(false);

  async function saveKey(provider: string) {
    setSaving(true);
    onError("");
    try {
      await api(`/providers/${provider}`, {
        method: "PUT",
        body: JSON.stringify(
          provider === "ollama"
            ? { api_key: "", base_url: ollamaUrl.trim() }
            : { api_key: apiKeyInput.trim() },
        ),
      });
      setEditingProvider(null);
      setApiKeyInput("");
      await onRefreshAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to save provider settings");
    } finally {
      setSaving(false);
    }
  }

  async function installFfmpeg() {
    setInstallingFfmpeg(true);
    onError("");
    try {
      await api("/system/toolchain/install-ffmpeg", { method: "POST" });
      await onRefreshAll();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to install FFmpeg");
    } finally {
      setInstallingFfmpeg(false);
    }
  }

  return (
    <div className="full-pane">
      <div>
        <h2>AI Providers &amp; Local Models</h2>
        <p className="prose-muted">
          Use Ollama locally on your machine or connect your own Gemini, Claude, or ChatGPT API
          keys. Once a key is saved, ClipFinder asks that provider which models your account can
          access so they appear automatically in the Studio picker.
        </p>
      </div>

      <table className="provider-table">
        <thead>
          <tr>
            <th>Provider</th>
            <th>Detected Models</th>
            <th>Extra Disk</th>
            <th>Status</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {providers.map((p) => {
            const models = modelsByProvider[p.provider] ?? [];
            const isOllama = p.provider === "ollama";
            return (
              <tr key={p.provider}>
                <td>
                  <strong>{p.label}</strong>
                </td>
                <td className="mono">
                  {models.length > 0
                    ? `${models.length} models (${models[0]?.id ?? ""})`
                    : isOllama
                      ? "Start Ollama on :11434"
                      : "Save key to list models"}
                </td>
                <td className="tabular">{isOllama ? "~2–5 GB" : "0 MB"}</td>
                <td>
                  <span className={`badge ${p.configured ? "badge-lime" : ""}`}>
                    {p.configured
                      ? isOllama
                        ? "Running on :11434"
                        : `Saved (${p.masked_key})`
                      : isOllama
                        ? "Not installed / Off"
                        : "Not set"}
                  </span>
                </td>
                <td>
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={() => {
                      setEditingProvider(editingProvider === p.provider ? null : p.provider);
                      setApiKeyInput("");
                    }}
                  >
                    {isOllama ? "Endpoint" : p.configured ? "Update Key" : "Add API Key"}
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      {editingProvider && (
        <div className="key-editor">
          <div className="field" style={{ flex: 1 }}>
            <label htmlFor="provider-secret">
              {editingProvider === "ollama"
                ? "Ollama Base URL"
                : `Paste your ${editingProvider.toUpperCase()} API Key (stored locally only)`}
            </label>
            <input
              id="provider-secret"
              className="input"
              type={editingProvider === "ollama" ? "url" : "password"}
              value={editingProvider === "ollama" ? ollamaUrl : apiKeyInput}
              onChange={(e) =>
                editingProvider === "ollama"
                  ? setOllamaUrl(e.target.value)
                  : setApiKeyInput(e.target.value)
              }
              placeholder={editingProvider === "ollama" ? "http://127.0.0.1:11434" : "sk-..."}
            />
          </div>
          <button
            type="button"
            className="btn-primary"
            disabled={saving}
            onClick={() => void saveKey(editingProvider)}
          >
            {saving ? "Saving…" : "Save"}
          </button>
        </div>
      )}

      <section className="settings-split">
        <div>
          <h3>VOD Browser Cookies (Optional)</h3>
          <p className="prose-muted">
            If YouTube prompts for sign-in or a Twitch VOD requires your logged-in session, let
            yt-dlp read cookies from your local browser.
          </p>
          <div className="field" style={{ maxWidth: 280, marginTop: 10 }}>
            <label htmlFor="cookies-browser">Browser for yt-dlp cookies</label>
            <select
              id="cookies-browser"
              className="select"
              value={cookiesBrowser}
              onChange={(e) => void onSaveCookies(e.target.value)}
            >
              <option value="none">None (Anonymous VOD fetch)</option>
              <option value="edge">Microsoft Edge</option>
              <option value="chrome">Google Chrome</option>
              <option value="firefox">Mozilla Firefox</option>
            </select>
          </div>
        </div>

        <div>
          <h3>CPU-Only Media Toolchain &amp; Disk</h3>
          <div className="toolchain-list tabular">
            <div>
              FFmpeg + libass:{" "}
              <strong>
                {toolchain?.ffmpeg_path
                  ? toolchain.libass_supported
                    ? "Ready (libass ON)"
                    : "Installed (missing libass)"
                  : "Not installed yet"}
              </strong>
            </div>
            <div>
              yt-dlp: <strong>{toolchain?.yt_dlp_available ? "Ready" : "Missing"}</strong> ·
              faster-whisper (INT8):{" "}
              <strong>{toolchain?.faster_whisper_available ? "Ready" : "Missing"}</strong> · OpenCV:{" "}
              <strong>{toolchain?.opencv_available ? "Ready" : "Missing"}</strong>
            </div>
            <div>
              Hardware mode:{" "}
              <strong>
                {toolchain?.gpu_detected ? "GPU + CPU Ready" : "CPU-Only Mode (INT8 + libx264)"}
              </strong>
            </div>
            {storage && (
              <div className="mono">
                Workspace: {storage.workspace} ({formatBytes(storage.workspace_used_bytes)} used ·{" "}
                {formatBytes(storage.free_bytes)} free)
              </div>
            )}
          </div>
          <div className="toolchain-actions">
            {!toolchain?.ffmpeg_path && (
              <button
                type="button"
                className="btn-primary"
                disabled={installingFfmpeg}
                onClick={() => void installFfmpeg()}
              >
                {installingFfmpeg ? "Installing Portable FFmpeg…" : "Install Portable FFmpeg"}
              </button>
            )}
            <button type="button" className="btn-secondary" onClick={() => void onRefreshAll()}>
              <RefreshIcon size={16} /> Refresh Status
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
