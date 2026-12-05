from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

SUPPORTED_PROVIDERS: dict[str, str] = {
    "ollama": "Ollama (Local)",
    "gemini": "Google Gemini API",
    "claude": "Anthropic Claude API",
    "openai": "OpenAI ChatGPT API",
}

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"


@dataclass(frozen=True)
class ModelInfo:
    id: str
    label: str
    provider: str
    cpu_friendly: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _mask_secret(secret: str) -> str:
    cleaned = secret.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 6:
        return "*" * len(cleaned)
    return f"••••{cleaned[-4:]}"


def _is_cpu_friendly_ollama(name: str) -> bool:
    lowered = name.lower()
    return any(tag in lowered for tag in (":1b", ":1.5b", ":2b", ":3b", ":4b", "mini", "tiny"))


class ProviderRegistry:
    def __init__(
        self,
        db: sqlite3.Connection,
        db_lock: Any | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.db = db
        self.lock = db_lock or threading.RLock()
        self.http_client = http_client

    def _client(self, timeout: float | httpx.Timeout = 45.0) -> httpx.Client:
        if self.http_client is not None:
            return self.http_client
        return httpx.Client(timeout=timeout)

    def save_credential(
        self, provider: str, *, api_key: str = "", base_url: str | None = None
    ) -> dict[str, Any]:
        if provider not in SUPPORTED_PROVIDERS:
            raise ValueError(f"Unsupported provider: {provider}")
        with self.lock, self.db:
            self.db.execute(
                """
                INSERT INTO provider_credentials(provider, api_key, base_url, updated_at)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(provider) DO UPDATE SET
                    api_key=excluded.api_key,
                    base_url=excluded.base_url,
                    updated_at=excluded.updated_at
                """,
                (provider, api_key.strip(), base_url.strip() if base_url else None, _now()),
            )
        return self.get_masked_status(provider)

    def get_credential(self, provider: str) -> tuple[str, str | None]:
        with self.lock:
            row = self.db.execute(
                "SELECT api_key, base_url FROM provider_credentials WHERE provider=?",
                (provider,),
            ).fetchone()
        if not row:
            return "", (DEFAULT_OLLAMA_URL if provider == "ollama" else None)
        api_key = str(row[0] or "")
        base_url = str(row[1]) if row[1] else (DEFAULT_OLLAMA_URL if provider == "ollama" else None)
        return api_key, base_url

    def _ollama_reachable(self, base_url: str | None) -> bool:
        endpoint = (base_url or DEFAULT_OLLAMA_URL).rstrip("/")
        client = self._client(timeout=0.6)
        close_after = self.http_client is None
        try:
            resp = client.get(f"{endpoint}/api/tags")
            return resp.status_code == 200
        except httpx.HTTPError:
            return False
        finally:
            if close_after:
                client.close()

    def get_masked_status(self, provider: str) -> dict[str, Any]:
        api_key, base_url = self.get_credential(provider)
        configured = self._ollama_reachable(base_url) if provider == "ollama" else bool(api_key)
        return {
            "provider": provider,
            "label": SUPPORTED_PROVIDERS[provider],
            "configured": configured,
            "masked_key": _mask_secret(api_key),
            "base_url": base_url,
        }

    def masked_status(self) -> list[dict[str, Any]]:
        return [self.get_masked_status(provider) for provider in SUPPORTED_PROVIDERS]

    def list_models(self, provider: str) -> list[ModelInfo]:
        if provider not in SUPPORTED_PROVIDERS:
            raise ValueError(f"Unsupported provider: {provider}")
        api_key, base_url = self.get_credential(provider)

        client = self._client(timeout=10.0)
        close_after = self.http_client is None
        try:
            if provider == "ollama":
                endpoint = (base_url or DEFAULT_OLLAMA_URL).rstrip("/")
                resp = client.get(f"{endpoint}/api/tags")
                resp.raise_for_status()
                raw_models = resp.json().get("models", [])
                return [
                    ModelInfo(
                        id=str(item["name"]),
                        label=f"Ollama — {item['name']}"
                        + (" (CPU-Safe)" if _is_cpu_friendly_ollama(str(item["name"])) else ""),
                        provider="ollama",
                        cpu_friendly=_is_cpu_friendly_ollama(str(item["name"])),
                    )
                    for item in raw_models
                    if item.get("name")
                ]

            if not api_key:
                return []

            if provider == "gemini":
                resp = client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    headers={"x-goog-api-key": api_key},
                )
                resp.raise_for_status()
                skip_tokens = (
                    "-tts",
                    "-image",
                    "nano-banana",
                    "lyria",
                    "robotics",
                    "computer-use",
                    "deep-research",
                    "antigravity",
                    "transcribe",
                )
                preferred_order = {
                    "gemini-3.6-flash": 0,
                    "gemini-3.5-flash": 1,
                    "gemini-3.1-flash-lite": 2,
                    "gemini-flash-lite-latest": 3,
                    "gemini-2.5-flash": 4,
                    "gemini-flash-latest": 5,
                }
                models: list[ModelInfo] = []
                for item in resp.json().get("models", []):
                    methods: list[Any] = list(item.get("supportedGenerationMethods") or [])
                    if "generateContent" not in methods:
                        continue
                    model_id = str(item.get("name", "")).removeprefix("models/")
                    if not model_id or any(tok in model_id.lower() for tok in skip_tokens):
                        continue
                    display = str(item.get("displayName") or model_id)
                    models.append(ModelInfo(id=model_id, label=display, provider="gemini"))
                models.sort(
                    key=lambda m: (
                        preferred_order.get(m.id, 10 if "flash" in m.id else 20),
                        m.id,
                    )
                )
                return models

            if provider == "claude":
                resp = client.get(
                    "https://api.anthropic.com/v1/models",
                    headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                )
                resp.raise_for_status()
                return [
                    ModelInfo(
                        id=str(item["id"]),
                        label=str(item.get("display_name") or item["id"]),
                        provider="claude",
                    )
                    for item in resp.json().get("data", [])
                    if item.get("id")
                ]

            if provider == "openai":
                resp = client.get(
                    "https://api.openai.com/v1/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                resp.raise_for_status()
                chat_prefixes = ("gpt-", "o1", "o3", "o4", "chatgpt-")
                return [
                    ModelInfo(
                        id=str(item["id"]),
                        label=f"ChatGPT — {item['id']}",
                        provider="openai",
                    )
                    for item in resp.json().get("data", [])
                    if str(item.get("id", "")).startswith(chat_prefixes)
                ]
            return []
        except httpx.HTTPError:
            return []
        finally:
            if close_after:
                client.close()

    def generate_json(
        self,
        provider: str,
        model_id: str,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        api_key, base_url = self.get_credential(provider)
        if provider == "ollama":
            gen_timeout = httpx.Timeout(connect=10.0, read=600.0, write=30.0, pool=30.0)
        else:
            gen_timeout = httpx.Timeout(connect=15.0, read=180.0, write=30.0, pool=30.0)
        client = self._client(timeout=gen_timeout)
        close_after = self.http_client is None
        try:
            if provider == "ollama":
                endpoint = (base_url or DEFAULT_OLLAMA_URL).rstrip("/")
                try:
                    resp = client.post(
                        f"{endpoint}/api/chat",
                        json={
                            "model": model_id,
                            "stream": False,
                            "format": "json",
                            "options": {"num_ctx": 4096, "num_predict": 512, "temperature": 0.2},
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                        },
                    )
                except httpx.ConnectError as exc:
                    raise RuntimeError(
                        f"Ollama is not running on {endpoint}. Start Ollama locally, or switch "
                        "the AI Model Provider dropdown to Google Gemini, Claude, or ChatGPT."
                    ) from exc
                except httpx.TimeoutException as exc:
                    raise RuntimeError(
                        "Local Ollama timed out on CPU. Try again or switch to Gemini Flash "
                        "for instant cloud scanning."
                    ) from exc
                resp.raise_for_status()
                return str(resp.json().get("message", {}).get("content", ""))

            if not api_key:
                raise RuntimeError(
                    f"No API key configured for {SUPPORTED_PROVIDERS.get(provider, provider)}. "
                    "Add your key in Models & Disk first."
                )

            if provider == "gemini":
                fallback_chain: list[str] = []
                for candidate in (
                    model_id,
                    "gemini-3.6-flash",
                    "gemini-3.5-flash",
                    "gemini-3.1-flash-lite",
                    "gemini-flash-lite-latest",
                ):
                    if candidate not in fallback_chain:
                        fallback_chain.append(candidate)

                last_error: Exception | None = None
                for attempt_idx, target_model in enumerate(fallback_chain):
                    try:
                        resp = client.post(
                            f"https://generativelanguage.googleapis.com/v1beta/models/{target_model}:generateContent",
                            headers={"x-goog-api-key": api_key},
                            json={
                                "systemInstruction": {"parts": [{"text": system_prompt}]},
                                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                                "generationConfig": {"responseMimeType": "application/json"},
                            },
                        )
                        if resp.status_code in (404, 429, 500, 502, 503, 504):
                            last_error = RuntimeError(
                                f"Gemini model '{target_model}' returned HTTP {resp.status_code}"
                            )
                            if attempt_idx + 1 < len(fallback_chain):
                                if resp.status_code in (429, 503):
                                    time.sleep(1.2)
                                continue
                        resp.raise_for_status()
                        candidates = resp.json().get("candidates", [])
                        if not candidates:
                            return '{"moments": []}'
                        parts = candidates[0].get("content", {}).get("parts", [])
                        return "".join(str(p.get("text", "")) for p in parts)
                    except httpx.TimeoutException as exc:
                        last_error = exc
                        if attempt_idx + 1 < len(fallback_chain):
                            continue
                raise RuntimeError(
                    f"All Gemini models failed or timed out ({last_error})"
                )

            if provider == "claude":
                resp = client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    json={
                        "model": model_id,
                        "max_tokens": 2048,
                        "system": system_prompt,
                        "messages": [{"role": "user", "content": user_prompt}],
                    },
                )
                resp.raise_for_status()
                blocks = resp.json().get("content", [])
                return "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")

            if provider == "openai":
                resp = client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model_id,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                resp.raise_for_status()
                choices = resp.json().get("choices", [])
                if not choices:
                    return '{"moments": []}'
                return str(choices[0].get("message", {}).get("content", ""))

            raise ValueError(f"Unsupported provider: {provider}")
        finally:
            if close_after:
                client.close()
