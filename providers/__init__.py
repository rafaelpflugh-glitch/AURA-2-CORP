"""Camada plugável de provedores de IA (Gemini, Claude, OpenAI/Ollama local)."""

from __future__ import annotations

from config import AppConfig
from providers.base import AIProvider
from providers.claude_provider import ClaudeProvider
from providers.gemini_provider import GeminiProvider
from providers.openai_compat import OpenAICompatProvider


def get_provider(cfg: AppConfig) -> AIProvider:
    provider_name = (cfg.ai_provider or "gemini").lower()
    if provider_name == "claude":
        return ClaudeProvider(api_key=cfg.claude_api_key, model=cfg.claude_model)
    if provider_name == "openai_compat":
        return OpenAICompatProvider(
            base_url=cfg.openai_compat_base_url,
            api_key=cfg.openai_compat_api_key,
            model=cfg.openai_compat_model,
        )
    return GeminiProvider(
        api_key=cfg.gemini_api_key,
        live_model=cfg.gemini_live_model,
        deep_model=cfg.gemini_deep_model,
        transcribe_model=cfg.gemini_transcribe_model,
    )
