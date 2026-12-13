"""Camada plugável e roteador de IA em 4 slots (Groq, Gemini, Claude, OpenAI, OpenRouter, Deepgram, Ollama)."""

from __future__ import annotations

from config import AppConfig
from providers.base import AIProvider
from providers.router import RoutedAIProvider, test_single_provider
from services.preferences import load_preferences


def get_provider(cfg: AppConfig, *, local_only: bool = False) -> AIProvider:
    prefs = load_preferences(cfg)
    return RoutedAIProvider(cfg, prefs, force_local_only=local_only)


__all__ = ["AIProvider", "RoutedAIProvider", "get_provider", "test_single_provider"]
