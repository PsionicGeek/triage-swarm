from __future__ import annotations

import httpx

from app.config import Settings
from app.llm.router import TieredLLMRouter


def test_auto_provider_prefers_groq_when_key_present():
    settings = Settings(
        llm_provider="auto",
        groq_api_key="gsk_test_key",
        openai_api_key="sk-test",
    )
    router = TieredLLMRouter(settings)
    provider, base_url, _, worker_model = router.resolve_provider_and_model("worker")
    _, _, _, critic_model = router.resolve_provider_and_model("critic")

    assert provider == "groq"
    assert "api.groq.com" in base_url
    assert worker_model == settings.groq_worker_model
    assert critic_model == settings.groq_critic_model
    assert worker_model != critic_model


def test_mock_provider_returns_deterministic_json():
    settings = Settings(llm_provider="mock")
    router = TieredLLMRouter(settings)
    res = router.complete_json(
        tier="worker",
        system_prompt="sys",
        user_prompt="user",
        fallback_fn=lambda: {"ok": True, "code": 429},
    )
    assert res.provider == "mock"
    assert res.data == {"ok": True, "code": 429}
    assert res.tokens_used > 0


def test_404_model_not_found_auto_discovers_active_model(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "whisper-large-v3"},
                        {"id": "openai/gpt-oss-20b"},
                        {"id": "openai/gpt-oss-120b"},
                    ]
                },
            )
        body = request.read().decode("utf-8")
        if "deprecated-model" in body:
            return httpx.Response(404, json={"error": {"code": "model_not_found"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"status": "recovered"}'}}],
                "usage": {"total_tokens": 111},
            },
        )

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", patched_client)

    settings = Settings(
        _env_file=None,
        llm_provider="groq",
        groq_api_key="gsk_test",
        groq_worker_model="deprecated-model",
    )
    router = TieredLLMRouter(settings)
    res = router.complete_json(
        tier="worker",
        system_prompt="Return JSON",
        user_prompt="ping",
        fallback_fn=lambda: {"status": "fallback"},
    )
    assert res.provider == "groq"
    assert res.model_used == "openai/gpt-oss-20b"
    assert res.data == {"status": "recovered"}
    assert res.tokens_used == 111
    assert res.fallback_reason is None


def test_429_rate_limit_degrades_critic_to_worker_model(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read().decode("utf-8")
        if "openai/gpt-oss-120b" in body:
            return httpx.Response(429, json={"error": {"message": "TPM limit reached"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"approved": true}'}}],
                "usage": {"total_tokens": 222},
            },
        )

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", patched_client)

    settings = Settings(
        _env_file=None,
        llm_provider="groq",
        groq_api_key="gsk_test",
        groq_worker_model="openai/gpt-oss-20b",
        groq_critic_model="openai/gpt-oss-120b",
    )
    router = TieredLLMRouter(settings)
    res = router.complete_json(
        tier="critic",
        system_prompt="Return JSON",
        user_prompt="audit",
        fallback_fn=lambda: {"approved": False},
    )
    assert res.provider == "groq"
    assert res.model_used == "openai/gpt-oss-20b"
    assert res.data == {"approved": True}
    assert res.tokens_used == 222
    assert res.fallback_reason is None
