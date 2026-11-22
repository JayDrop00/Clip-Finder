import { invoke } from "@tauri-apps/api/core";

export type SidecarConnection = { base_url: string; token: string };
export type Job = {
  id: string; type: string; profile: string; state: string; progress: number;
  checkpoint: string | null; error: string | null; updated_at: string;
};

let connection: SidecarConnection | null = null;

export async function getConnection(): Promise<SidecarConnection> {
  if (!connection) connection = await invoke<SidecarConnection>("sidecar_connection");
  return connection;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const conn = await getConnection();
  const response = await fetch(`${conn.base_url}${path}`, {
    ...init,
    headers: { Authorization: `Bearer ${conn.token}`, "Content-Type": "application/json", ...init.headers },
  });
  if (!response.ok) throw new Error(`Sidecar request failed (${response.status})`);
  return response.json() as Promise<T>;
}

export async function listenToEvents(onJob: (job: Job) => void): Promise<() => void> {
  const conn = await getConnection();
  const controller = new AbortController();
  void (async () => {
    while (!controller.signal.aborted) {
      try {
        const response = await fetch(`${conn.base_url}/events`, {
          headers: { Authorization: `Bearer ${conn.token}` }, signal: controller.signal,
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
            const event = JSON.parse(line.slice(6)) as { job?: Job };
            if (event.job) onJob(event.job);
          }
        }
      } catch {
        if (controller.signal.aborted) break;
        await new Promise((resolve) => setTimeout(resolve, 1200));
      }
    }
  })();
  return () => controller.abort();
}
