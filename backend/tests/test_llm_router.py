from __future__ import annotations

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
