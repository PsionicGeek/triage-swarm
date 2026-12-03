from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Literal

import httpx

from app.config import Settings, get_settings

Tier = Literal["worker", "critic"]
JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


@dataclass
class LLMResult:
    data: dict[str, Any]
    model_used: str
    provider: str
    tier: Tier
    tokens_used: int
    latency_ms: int
    fallback_reason: str | None = None


class TieredLLMRouter:
    """Routes lightweight tasks to fast worker models (e.g. Groq Llama-3.1-8B)
    and high-stakes synthesis/audit to reasoning models (e.g. Groq Llama-3.3-70B).
    Falls back to deterministic structured synthesis when running in mock/offline mode.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._discovered_models: dict[tuple[str, Tier], str] = {}

    def resolve_provider_and_model(self, tier: Tier) -> tuple[str, str, str, str]:
        provider = self.settings.active_provider()
        if provider == "groq":
            model = (
                self.settings.groq_worker_model
                if tier == "worker"
                else self.settings.groq_critic_model
            )
            return provider, self.settings.groq_base_url, self.settings.groq_api_key, model
        if provider == "gemini":
            model = (
                self.settings.gemini_worker_model
                if tier == "worker"
                else self.settings.gemini_critic_model
            )
            return provider, self.settings.gemini_base_url, self.settings.gemini_api_key, model
        if provider == "openai":
            model = (
                self.settings.openai_worker_model
                if tier == "worker"
                else self.settings.openai_critic_model
            )
            return provider, self.settings.openai_base_url, self.settings.openai_api_key, model
        if provider == "ollama":
            model = (
                self.settings.ollama_worker_model
                if tier == "worker"
                else self.settings.ollama_critic_model
            )
            return provider, self.settings.ollama_base_url, "ollama", model
        return "mock", "", "", f"deterministic-{tier}-v1"

    def complete_json(
        self,
        *,
        tier: Tier,
        system_prompt: str,
        user_prompt: str,
        fallback_fn: Callable[[], dict[str, Any]],
        temperature: float = 0.1,
    ) -> LLMResult:
        provider, base_url, api_key, model = self.resolve_provider_and_model(tier)
        if (provider, tier) in self._discovered_models:
            model = self._discovered_models[(provider, tier)]
        start = time.perf_counter()

        if provider == "mock":
            data = fallback_fn()
            elapsed = max(1, int((time.perf_counter() - start) * 1000))
            est_tokens = max(120, (len(system_prompt) + len(user_prompt) + len(json.dumps(data))) // 4)
            return LLMResult(
                data=data,
                model_used=model,
                provider=provider,
                tier=tier,
                tokens_used=est_tokens,
                latency_ms=elapsed,
            )

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "TriageSwarm/0.1",
        }
        clean_key = api_key.strip().strip('"').strip("'")
        if clean_key:
            headers["Authorization"] = f"Bearer {clean_key}"

        payload: dict[str, Any] = {
            "model": model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
        }
        if provider == "groq" and "gpt-oss" in model.lower():
            payload["reasoning_effort"] = "low"

        try:
            with httpx.Client(timeout=30.0) as client:
                active_tier: Tier = tier
                resp: httpx.Response | None = None
                for _ in range(3):
                    resp = client.post(
                        f"{base_url.rstrip('/')}/chat/completions",
                        headers=headers,
                        json=payload,
                    )
                    if resp.status_code == 404:
                        discovered = self._discover_fallback_model(client, base_url, headers, active_tier)
                        if discovered and discovered != model:
                            self._discovered_models[(provider, active_tier)] = discovered
                            model = discovered
                            payload["model"] = discovered
                            continue
                    if resp.status_code == 429 and active_tier == "critic":
                        _, _, _, worker_model = self.resolve_provider_and_model("worker")
                        worker_model = self._discovered_models.get((provider, "worker"), worker_model)
                        if worker_model and worker_model != model:
                            active_tier = "worker"
                            model = worker_model
                            payload["model"] = worker_model
                            continue
                    if resp.status_code == 400 and ("response_format" in payload or "reasoning_effort" in payload):
                        payload = {
                            k: v
                            for k, v in payload.items()
                            if k not in ("response_format", "reasoning_effort")
                        }
                        continue
                    break
                assert resp is not None
                resp.raise_for_status()
                body = resp.json()

            content = body["choices"][0]["message"]["content"]
            parsed = self._parse_json_content(content)
            usage = body.get("usage") or {}
            tokens = int(usage.get("total_tokens") or 400)
            elapsed = max(1, int((time.perf_counter() - start) * 1000))
            return LLMResult(
                data=parsed,
                model_used=model,
                provider=provider,
                tier=tier,
                tokens_used=tokens,
                latency_ms=elapsed,
            )
        except httpx.HTTPStatusError as exc:
            err_detail = f"HTTP {exc.response.status_code}: {exc.response.text[:200]}"
            data = fallback_fn()
            elapsed = max(1, int((time.perf_counter() - start) * 1000))
            return LLMResult(
                data=data,
                model_used=f"{model} (fallback)",
                provider=f"{provider}->fallback",
                tier=tier,
                tokens_used=250,
                latency_ms=elapsed,
                fallback_reason=err_detail,
            )
        except Exception as exc:
            # Graceful resilience fallback so transient provider outages never drop a triage run
            data = fallback_fn()
            elapsed = max(1, int((time.perf_counter() - start) * 1000))
            return LLMResult(
                data=data,
                model_used=f"{model} (fallback)",
                provider=f"{provider}->fallback",
                tier=tier,
                tokens_used=250,
                latency_ms=elapsed,
                fallback_reason=f"{type(exc).__name__}: {str(exc)[:200]}",
            )

    @staticmethod
    def _discover_fallback_model(
        client: httpx.Client,
        base_url: str,
        headers: dict[str, str],
        tier: Tier,
    ) -> str | None:
        """Query /models when a configured model returns 404 and select best active tier model."""
        try:
            m_resp = client.get(f"{base_url.rstrip('/')}/models", headers=headers)
            m_resp.raise_for_status()
            items = m_resp.json().get("data") or []
            excluded = ("whisper", "guard", "tts", "orpheus", "safeguard", "embedding")
            candidates = [
                str(item["id"])
                for item in items
                if item.get("id") and not any(bad in str(item["id"]).lower() for bad in excluded)
            ]
            if not candidates:
                return None

            prefs = (
                ("gpt-oss-20b", "8b", "mini", "flash", "qwen", "llama")
                if tier == "worker"
                else ("gpt-oss-120b", "70b", "27b", "32b", "gpt-oss", "llama", "qwen")
            )
            for token in prefs:
                match = next((c for c in candidates if token in c.lower()), None)
                if match:
                    return match
            return candidates[0]
        except Exception:
            return None

    @staticmethod
    def _parse_json_content(content: str) -> dict[str, Any]:
        text = content.strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            match = JSON_BLOCK_RE.search(text)
            if not match:
                raise ValueError("LLM response did not contain valid JSON object")
            return json.loads(match.group(0))
