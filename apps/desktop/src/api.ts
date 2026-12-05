export type SidecarConnection = { base_url: string; token: string };

export type Job = {
  id: string;
  type: string;
  video_id: string | null;
  profile: string;
  state: string;
  progress: number;
  checkpoint: string | null;
  error: string | null;
  created_at: string;
  updated_at: string;
};

export type LayoutMode =
  | "auto"
  | "gaming_split_cam"
  | "podcast_dual_stack"
  | "cinema_blur"
  | "full_9_16";

export type CaptionStyle =
  | "hormozi_pop"
  | "submagic_neon"
  | "clean_karaoke"
  | "minimal_box"
  | "off";

export type DurationPreset = "punchy_15_35" | "standard_30_60" | "monetized_60_90";

export type Clip = {
  id: string;
  campaign_id: string;
  job_id: string | null;
  title: string;
  start: number;
  end: number;
  hook_score: number;
  reason: string;
  transcript_text: string;
  word_timings_json: string;
  detected_layout: Exclude<LayoutMode, "auto">;
  active_layout: Exclude<LayoutMode, "auto">;
  crop_boxes_json: string;
  caption_style: CaptionStyle;
  caption_chunk_size: number;
  source_slice_path: string | null;
  raw_vertical_path: string | null;
  edited_vertical_path: string | null;
  status: string;
  created_at: string;
  updated_at: string;
};

export type Campaign = {
  id: string;
  url: string;
  source_platform: string;
  title: string;
  duration: number;
  prompt: string;
  provider: string;
  model_id: string;
  clip_duration_preset: DurationPreset;
  default_layout: LayoutMode;
  default_caption_style: CaptionStyle;
  estimated_bytes: number;
  status: string;
  created_at: string;
  clips?: Clip[];
};

export type ProviderStatus = {
  provider: string;
  label: string;
  configured: boolean;
  masked_key: string;
  base_url: string | null;
};

export type ModelInfo = {
  id: string;
  label: string;
  provider: string;
  cpu_friendly: boolean;
};

export type ToolchainStatus = {
  ffmpeg_path: string | null;
  ffprobe_path: string | null;
  yt_dlp_available: boolean;
  libass_supported: boolean;
  faster_whisper_available: boolean;
  opencv_available: boolean;
  gpu_detected: boolean;
};

export type StorageStatus = {
  workspace: string;
  workspace_used_bytes: number;
  free_bytes: number;
  total_bytes: number;
};

export type StreamEvent = {
  type: "job.updated" | "clip.updated" | "campaign.updated";
  job?: Job;
  clip?: Clip;
  campaign?: Campaign;
};

let connection: SidecarConnection | null = null;

function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

export async function getConnection(): Promise<SidecarConnection> {
  if (connection) return connection;
  if (isTauriRuntime()) {
    const { invoke } = await import("@tauri-apps/api/core");
    connection = await invoke<SidecarConnection>("sidecar_connection");
    return connection;
  }
  const envUrl = import.meta.env.VITE_API_BASE_URL as string | undefined;
  const base_url = envUrl && envUrl.length > 0 ? envUrl : "http://127.0.0.1:8765";
  connection = { base_url, token: "" };
  return connection;
}

export async function clipFileUrl(
  clipId: string,
  variant: "edited" | "raw_9_16" | "raw_16_9",
  cacheBust?: string,
): Promise<string> {
  const conn = await getConnection();
  const suffix = cacheBust ? `?v=${encodeURIComponent(cacheBust)}` : "";
  return `${conn.base_url}/clips/${encodeURIComponent(clipId)}/file/${variant}${suffix}`;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const conn = await getConnection();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (conn.token) {
    headers.Authorization = `Bearer ${conn.token}`;
  }
  const response = await fetch(`${conn.base_url}${path}`, {
    ...init,
    headers,
  });
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const payload = (await response.json()) as { detail?: { message?: string } | string };
      if (typeof payload.detail === "string") message = payload.detail;
      else if (payload.detail?.message) message = payload.detail.message;
    } catch {
      // Keep fallback message
    }
    throw new Error(message);
  }
  return response.json() as Promise<T>;
}

export async function listenToEvents(
  onEvent: (event: StreamEvent) => void,
): Promise<() => void> {
  const conn = await getConnection();
  const controller = new AbortController();
  void (async () => {
    while (!controller.signal.aborted) {
      try {
        const headers: Record<string, string> = {};
        if (conn.token) headers.Authorization = `Bearer ${conn.token}`;
        const response = await fetch(`${conn.base_url}/events`, {
          headers,
          signal: controller.signal,
        });
        if (!response.ok || !response.body) throw new Error("SSE unavailable");
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        while (!controller.signal.aborted) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const blocks = buffer.split("\n\n");
          buffer = blocks.pop() ?? "";
          for (const block of blocks) {
            const line = block.split("\n").find((item) => item.startsWith("data: "));
            if (!line) continue;
            const event = JSON.parse(line.slice(6)) as StreamEvent;
            onEvent(event);
          }
        }
      } catch {
        if (controller.signal.aborted) break;
        await new Promise((resolve) => setTimeout(resolve, 1500));
      }
    }
  })();
  return () => controller.abort();
}
