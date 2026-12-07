"""Provedor Anthropic Claude (pronto para a equipe/chefia plugar sua API Key)."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from providers.base import AIProvider


def _extract_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


class ClaudeProvider(AIProvider):
    name = "claude"
    API_URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str, model: str = "claude-sonnet-4-20250514") -> None:
        self.api_key = (api_key or "").strip()
        self.model = model or "claude-sonnet-4-20250514"

    def _require_key(self) -> None:
        if not self.api_key:
            raise ValueError(
                "Anthropic Claude API Key não configurada. Abra 'Configurações' "
                "e informe a chave da API do Claude."
            )

    async def generate_text(
        self,
        prompt: str,
        system_instruction: str,
        *,
        deep: bool = False,
    ) -> str:
        self._require_key()
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload = {
            "model": self.model,
            "max_tokens": 8192 if deep else 4096,
            "system": system_instruction,
            "messages": [{"role": "user", "content": prompt}],
        }
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(self.API_URL, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"Erro na API do Claude ({resp.status_code}): {resp.text}")
            data = resp.json()
            parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
            return "\n".join(parts).strip()

    async def generate_json(
        self,
        prompt: str,
        system_instruction: str,
        schema: dict[str, Any],
        *,
        deep: bool = False,
    ) -> dict[str, Any]:
        schema_str = json.dumps(schema, ensure_ascii=False, indent=2)
        enriched_prompt = (
            f"{prompt}\n\n"
            "IMPORTANTE: Responda EXCLUSIVAMENTE com um objeto JSON válido (sem texto antes ou depois, sem markdown) "
            f"seguindo rigorosamente este JSON Schema:\n{schema_str}"
        )
        raw = await self.generate_text(enriched_prompt, system_instruction, deep=deep)
        return _extract_json(raw)
