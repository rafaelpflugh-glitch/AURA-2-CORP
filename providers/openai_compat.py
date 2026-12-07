"""Provedor OpenAI / Ollama / Local compatível com Chat Completions."""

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


class OpenAICompatProvider(AIProvider):
    name = "openai_compat"

    def __init__(
        self,
        base_url: str = "http://localhost:11434/v1",
        api_key: str = "ollama",
        model: str = "qwen2.5:14b",
    ) -> None:
        self.base_url = (base_url or "http://localhost:11434/v1").rstrip("/")
        self.api_key = (api_key or "ollama").strip()
        self.model = model or "qwen2.5:14b"

    async def generate_text(
        self,
        prompt: str,
        system_instruction: str,
        *,
        deep: bool = False,
    ) -> str:
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"Erro na API compatível ({resp.status_code}): {resp.text}")
            data = resp.json()
            return (data["choices"][0]["message"]["content"] or "").strip()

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
            "IMPORTANTE: Responda EXCLUSIVAMENTE com um objeto JSON válido (sem texto antes ou depois) "
            f"seguindo rigorosamente este JSON Schema:\n{schema_str}"
        )
        raw = await self.generate_text(enriched_prompt, system_instruction, deep=deep)
        return _extract_json(raw)
