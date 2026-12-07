"""Interface base para provedores de IA."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class AIProvider(ABC):
    name: str = "base"

    @abstractmethod
    async def generate_text(
        self,
        prompt: str,
        system_instruction: str,
        *,
        deep: bool = False,
    ) -> str:
        """Gera resposta em texto livre."""

    @abstractmethod
    async def generate_json(
        self,
        prompt: str,
        system_instruction: str,
        schema: dict[str, Any],
        *,
        deep: bool = False,
    ) -> dict[str, Any]:
        """Gera resposta estruturada em JSON seguindo o schema fornecido."""

    async def transcribe_audio_file(self, file_path: str, mime_type: str) -> str:
        """Transcreve arquivo de áudio (suportado nativamente no Gemini)."""
        raise NotImplementedError(
            f"O provedor '{self.name}' não possui transcrição nativa de áudio. "
            "Configure uma Gemini API Key (usada automaticamente para áudio) ou use a transcrição ao vivo."
        )
