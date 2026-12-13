"""Provedor Google Gemini usando o SDK oficial google-genai (Interactions API + Transcribe)."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from google import genai

from providers.base import AIProvider
from services.usage_tracker import extract_interaction_tokens, record_audio_usage, record_token_usage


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


class GeminiProvider(AIProvider):
    name = "gemini"

    def __init__(
        self,
        api_key: str,
        live_model: str = "gemini-4-hydrogen",
        deep_model: str = "gemini-4-hydrogen",
        transcribe_model: str = "gemini-3.5-transcribe",
        deep_thinking_level: str = "low",
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.live_model = live_model or "gemini-4-hydrogen"
        self.deep_model = deep_model or "gemini-4-hydrogen"
        self.transcribe_model = transcribe_model or "gemini-3.5-transcribe"
        self.deep_thinking_level = deep_thinking_level or "low"

    def _require_key(self) -> None:
        if not self.api_key:
            raise ValueError(
                "Gemini API Key não configurada. Clique em 'Minha AURA' (Preferências) "
                "e cole sua chave do Google AI Studio (aistudio.google.com)."
            )

    def _pick_model(self, deep: bool) -> str:
        return self.deep_model if deep else self.live_model

    def _generation_config(self, target_model: str, deep: bool) -> dict[str, Any] | None:
        """Controla o thinking_level: alto no deep quando pedido (ex.: gemini-4-neon), leve no rápido."""
        m = (target_model or "").lower()
        if m.startswith("gemini-4-"):
            if deep and self.deep_thinking_level in ("low", "medium", "high"):
                return {"thinking_level": self.deep_thinking_level}
            return {"thinking_level": "low"}
        if "flash-lite" in m or "gemini-3.6-flash" in m:
            return {"thinking_level": "minimal"}
        if "gemini-3.8-flash" in m:
            return {"thinking_level": "medium" if (deep and self.deep_thinking_level == "high") else "low"}
        return None

    async def generate_text(
        self,
        prompt: str,
        system_instruction: str,
        *,
        deep: bool = False,
    ) -> str:
        self._require_key()
        model = self._pick_model(deep)

        def _call(target_model: str) -> str:
            client = genai.Client(api_key=self.api_key)
            kwargs: dict[str, Any] = {
                "model": target_model,
                "system_instruction": system_instruction,
                "input": prompt,
                "store": False,
            }
            gen_cfg = self._generation_config(target_model, deep)
            if gen_cfg:
                kwargs["generation_config"] = gen_cfg
            interaction = client.interactions.create(**kwargs)
            text_out = (interaction.output_text or "").strip()
            in_tok, out_tok = extract_interaction_tokens(interaction, len(prompt) + len(system_instruction), len(text_out))
            record_token_usage(model=target_model, feature="Chat / Atas / IA", input_tokens=in_tok, output_tokens=out_tok)
            return text_out

        try:
            return await asyncio.to_thread(_call, model)
        except Exception as exc:
            if deep and model != self.live_model and any(
                k in str(exc).lower() for k in ("403", "404", "429", "quota", "free", "not found", "permission")
            ):
                return await asyncio.to_thread(_call, self.live_model)
            raise

    async def generate_json(
        self,
        prompt: str,
        system_instruction: str,
        schema: dict[str, Any],
        *,
        deep: bool = False,
    ) -> dict[str, Any]:
        self._require_key()
        model = self._pick_model(deep)

        def _call(target_model: str) -> dict[str, Any]:
            client = genai.Client(api_key=self.api_key)
            # JSON mode com schema no prompt evita compilação pesada de gramática (até 10x mais rápido)
            schema_json = json.dumps(schema, ensure_ascii=False)
            json_prompt = (
                f"{prompt}\n\n"
                "Responda EXCLUSIVAMENTE com um objeto JSON válido (sem markdown nem texto extra) "
                f"seguindo este JSON Schema:\n{schema_json}"
            )
            kwargs: dict[str, Any] = {
                "model": target_model,
                "system_instruction": system_instruction,
                "input": json_prompt,
                "store": False,
            }
            gen_cfg = self._generation_config(target_model, deep)
            if gen_cfg:
                kwargs["generation_config"] = gen_cfg
            interaction = client.interactions.create(**kwargs)
            raw_out = interaction.output_text or "{}"
            in_tok, out_tok = extract_interaction_tokens(interaction, len(json_prompt) + len(system_instruction), len(raw_out))
            record_token_usage(model=target_model, feature="Análise / Entregáveis", input_tokens=in_tok, output_tokens=out_tok)
            return _extract_json(raw_out)

        try:
            return await asyncio.to_thread(_call, model)
        except Exception as exc:
            if deep and model != self.live_model and any(
                k in str(exc).lower() for k in ("403", "404", "429", "quota", "free", "not found", "permission")
            ):
                return await asyncio.to_thread(_call, self.live_model)
            raise

    async def transcribe_audio_file(self, file_path: str, mime_type: str) -> str:
        """Transcreve arquivo de áudio usando gemini-3.5-transcribe (ou fallback multimodal)."""
        self._require_key()

        def _call() -> str:
            client_beta = genai.Client(
                api_key=self.api_key,
                http_options={"api_version": "v1beta"},
            )
            uploaded = client_beta.files.upload(file=file_path)
            try:
                try:
                    interaction = client_beta.interactions.create(
                        model=self.transcribe_model,
                        input=[uploaded],
                        store=False,
                    )
                    text = (interaction.output_text or "").strip()
                    if text:
                        return text
                except Exception:
                    pass

                # Fallback multimodal com diarização em português
                client_v1 = genai.Client(api_key=self.api_key)
                interaction = client_v1.interactions.create(
                    model=self.live_model,
                    input=[
                        {
                            "type": "audio",
                            "uri": uploaded.uri,
                            "mime_type": uploaded.mime_type or mime_type or "audio/mpeg",
                        },
                        {
                            "type": "text",
                            "text": (
                                "Transcreva este áudio de reunião em português do Brasil com máxima fidelidade. "
                                "Se houver mais de uma voz, identifique os falantes como [Falante 1], [Falante 2], etc., "
                                "quebrando uma fala por linha."
                            ),
                        },
                    ],
                    store=False,
                )
                return (interaction.output_text or "").strip()
            finally:
                # Remove o arquivo temporário dos servidores do Google por privacidade/LGPD
                try:
                    if getattr(uploaded, "name", None):
                        client_beta.files.delete(name=uploaded.name)
                except Exception:
                    pass

        return await asyncio.to_thread(_call)
