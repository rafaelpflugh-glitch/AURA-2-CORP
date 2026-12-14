"""Roteador unificado de IA em 4 slots independentes (STT, Fast LLM, Deep LLM, TTS) com fallback automático em 429."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx

from config import AppConfig
from providers.base import AIProvider
from providers.claude_provider import ClaudeProvider
from providers.gemini_provider import GeminiProvider
from providers.openai_compat import OpenAICompatProvider
from services.audio_pipeline import (
    build_whisper_glossary_prompt,
    cleanup_temp_dirs,
    deduplicate_overlap_text,
    prepare_audio_chunks_for_stt,
    strip_whisper_hallucinations,
)
from services.preferences import AuraPreferences, load_preferences
from services.usage_tracker import record_audio_usage, record_token_usage

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

_RATE_LIMIT_HINTS = ("429", "rate limit", "rate_limit", "quota", "too many requests", "resource_exhausted", "overloaded")


def _is_retryable_limit_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(h in msg for h in _RATE_LIMIT_HINTS)


class GroqAudioTranscriber:
    """Transcreve áudio via Groq Whisper API (ou OpenAI Whisper compatível) com suporte a glossário."""

    def __init__(self, api_key: str, model: str = "whisper-large-v3-turbo", base_url: str = GROQ_BASE_URL) -> None:
        self.api_key = (api_key or "").strip()
        self.model = model or "whisper-large-v3-turbo"
        self.base_url = base_url.rstrip("/")

    async def transcribe(
        self,
        file_path: str,
        mime_type: str,
        glossary: list[str] | None = None,
        *,
        previous_tail: str = "",
        meeting_title: str = "",
    ) -> str:
        if not self.api_key:
            raise ValueError("Chave de API para Whisper (Groq/OpenAI) não configurada.")
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Arquivo de áudio não encontrado: {file_path}")

        url = f"{self.base_url}/audio/transcriptions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        form_data: dict[str, str] = {
            "model": self.model,
            "language": "pt",
            "response_format": "json",
            "temperature": "0",
        }
        prompt = build_whisper_glossary_prompt(
            glossary, previous_tail=previous_tail, meeting_title=meeting_title
        )
        if prompt:
            form_data["prompt"] = prompt

        audio_bytes = await asyncio.to_thread(path.read_bytes)
        files = {"file": (path.name, audio_bytes, mime_type or "audio/wav")}

        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(url, headers=headers, data=form_data, files=files)
            if resp.status_code >= 400:
                raise RuntimeError(f"Erro na transcrição Whisper ({resp.status_code}): {resp.text[:300]}")
            payload = resp.json()
            raw_text = (payload.get("text") or "").strip()
            text = strip_whisper_hallucinations(raw_text)
            record_audio_usage(model=self.model, feature="Transcrição Áudio (Whisper)", seconds=max(5.0, len(audio_bytes) / 32000.0))
            return text


class DeepgramAudioTranscriber:
    """Transcreve áudio via Deepgram Nova-2/Nova-3 API com suporte a português."""

    def __init__(self, api_key: str, model: str = "nova-2") -> None:
        self.api_key = (api_key or "").strip()
        self.model = model or "nova-2"

    async def transcribe(self, file_path: str, mime_type: str, glossary: list[str] | None = None) -> str:
        if not self.api_key:
            raise ValueError("Deepgram API Key não configurada.")
        path = Path(file_path)
        audio_bytes = await asyncio.to_thread(path.read_bytes)
        params: dict[str, Any] = {
            "model": self.model,
            "language": "pt-BR",
            "smart_format": "true",
            "punctuate": "true",
            "diarize": "true",
        }
        headers = {
            "Authorization": f"Token {self.api_key}",
            "Content-Type": mime_type or "audio/webm",
        }
        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post("https://api.deepgram.com/v1/listen", params=params, headers=headers, content=audio_bytes)
            if resp.status_code >= 400:
                raise RuntimeError(f"Erro Deepgram ({resp.status_code}): {resp.text[:300]}")
            data = resp.json()
            alt = (((data.get("results") or {}).get("channels") or [{}])[0].get("alternatives") or [{}])[0]
            text = (alt.get("transcript") or "").strip()
            record_audio_usage(model=f"deepgram:{self.model}", feature="Transcrição Deepgram", seconds=max(10.0, len(audio_bytes) / 16000.0))
            return text


class RoutedAIProvider(AIProvider):
    """Provedor unificado que roteia Fast LLM, Deep LLM e STT para seus respectivos slots com fallback em 429."""

    name = "routed"

    def __init__(
        self,
        cfg: AppConfig,
        prefs: AuraPreferences | None = None,
        *,
        force_local_only: bool = False,
    ) -> None:
        self.cfg = cfg
        self.prefs = prefs or load_preferences(cfg)
        self.force_local_only = force_local_only or (self.prefs.ai.preset == "local_only")
        self.last_provider_used: str = ""
        self.last_fallback_used: bool = False

    def _build_llm_candidate(self, slot_provider: str, model: str, *, deep: bool) -> AIProvider | None:
        keys = self.prefs.keys
        p = (slot_provider or "").lower()

        if p == "ollama":
            return OpenAICompatProvider(
                base_url=keys.ollama_base_url or self.cfg.openai_compat_base_url,
                api_key="ollama",
                model=model or keys.ollama_model or self.cfg.openai_compat_model,
            )
        if self.force_local_only:
            return None

        if p == "groq":
            if not keys.groq_api_key:
                return None
            chosen_groq = model or "openai/gpt-oss-120b"
            if chosen_groq in ("llama-3.3-70b-versatile", "llama3-70b-8192"):
                chosen_groq = "openai/gpt-oss-120b"
            prov = OpenAICompatProvider(
                base_url=GROQ_BASE_URL,
                api_key=keys.groq_api_key,
                model=chosen_groq,
            )
            prov.name = f"groq:{prov.model}"
            return prov

        if p in ("gemini_flash_lite", "gemini_hydrogen", "gemini_neon_high", "gemini"):
            api_key = keys.gemini_api_key or self.cfg.gemini_api_key
            if not api_key:
                return None
            default_model = (
                "gemini-4-neon"
                if p == "gemini_neon_high"
                else "gemini-4-hydrogen"
                if p == "gemini_hydrogen"
                else "gemini-3.5-flash-lite"
            )
            chosen_model = model or default_model
            reasoning = self.prefs.ai.deep_reasoning if deep else "low"
            if p == "gemini_neon_high" and deep:
                reasoning = self.prefs.ai.deep_reasoning or "high"
            prov = GeminiProvider(
                api_key=api_key,
                live_model=chosen_model,
                deep_model=chosen_model,
                transcribe_model=self.cfg.gemini_transcribe_model,
                deep_thinking_level=reasoning,
            )
            prov.name = f"gemini:{chosen_model}"
            return prov

        if p == "claude":
            api_key = keys.claude_api_key or self.cfg.claude_api_key
            if not api_key:
                return None
            prov = ClaudeProvider(api_key=api_key, model=model or self.cfg.claude_model)
            prov.name = f"claude:{prov.model}"
            return prov

        if p == "openai":
            if not keys.openai_api_key:
                return None
            prov = OpenAICompatProvider(
                base_url=keys.openai_base_url or "https://api.openai.com/v1",
                api_key=keys.openai_api_key,
                model=model or "gpt-4.1-mini",
            )
            prov.name = f"openai:{prov.model}"
            return prov

        if p == "openrouter":
            if not keys.openrouter_api_key:
                return None
            prov = OpenAICompatProvider(
                base_url=OPENROUTER_BASE_URL,
                api_key=keys.openrouter_api_key,
                model=model or "google/gemini-2.0-flash-exp:free",
            )
            prov.name = f"openrouter:{prov.model}"
            return prov

        return None

    def _build_chain(self, *, deep: bool) -> list[AIProvider]:
        if self.force_local_only:
            local = self._build_llm_candidate("ollama", self.prefs.keys.ollama_model, deep=deep)
            return [local] if local else []

        chain: list[AIProvider] = []
        seen_names: set[str] = set()

        def _add(slot_provider: str, model: str, is_deep: bool = deep) -> None:
            cand = self._build_llm_candidate(slot_provider, model, deep=is_deep)
            if cand and cand.name not in seen_names:
                seen_names.add(cand.name)
                chain.append(cand)

        if deep:
            _add(self.prefs.ai.deep_llm, self.prefs.ai.deep_model, True)
            # Fallbacks resilientes para Deep LLM em caso de erro 429 / chave ausente / modelo indisponível
            _add("gemini_hydrogen", "gemini-4-hydrogen", True)
            _add("gemini", "gemini-3.8-flash", True)
            _add("gemini_flash_lite", "gemini-3.5-flash-lite", False)
            _add("gemini", "gemini-2.5-flash", True)
            _add("groq", "openai/gpt-oss-120b", False)
            _add("groq", "qwen/qwen3.8-27b", False)
            _add("claude", self.cfg.claude_model, True)
            _add("openrouter", "meta-llama/llama-3.3-70b-instruct:free", False)
            _add("openai", "gpt-4.1-mini", True)
        else:
            _add(self.prefs.ai.fast_llm, self.prefs.ai.fast_model, False)
            # Fallbacks resilientes para Fast LLM em caso de erro 429 / chave ausente / modelo indisponível
            _add("groq", "openai/gpt-oss-120b", False)
            _add("groq", "qwen/qwen3.8-27b", False)
            _add("groq", "openai/gpt-oss-20b", False)
            _add("gemini_flash_lite", "gemini-3.5-flash-lite", False)
            _add("gemini", "gemini-2.5-flash", False)
            _add("gemini_hydrogen", "gemini-4-hydrogen", False)
            _add("openrouter", "meta-llama/llama-3.3-70b-instruct:free", False)
            _add("claude", "claude-3-5-haiku-latest", False)
            _add("openai", "gpt-4.1-mini", False)

        return chain

    async def generate_text(
        self,
        prompt: str,
        system_instruction: str,
        *,
        deep: bool = False,
    ) -> str:
        chain = self._build_chain(deep=deep)
        if not chain:
            if self.force_local_only:
                raise ValueError("Modo 100% Local ativo, mas o servidor Ollama local não está configurado.")
            raise ValueError(
                "Nenhuma chave de API configurada. Abra 'Minha AURA' (Preferências) e informe sua chave Groq ou Google Gemini."
            )

        last_exc: Exception | None = None
        for idx, prov in enumerate(chain):
            try:
                out = await prov.generate_text(prompt, system_instruction, deep=deep)
                self.last_provider_used = prov.name
                self.name = prov.name
                self.last_fallback_used = idx > 0
                if not prov.name.startswith("gemini:"):
                    record_token_usage(
                        model=prov.name,
                        feature="Atas / IA" if deep else "Comandos / Análise Rápida",
                        input_tokens=max(1, (len(prompt) + len(system_instruction)) // 4),
                        output_tokens=max(1, len(out) // 4),
                    )
                return out
            except Exception as exc:
                last_exc = exc
                if idx + 1 < len(chain) and (_is_retryable_limit_error(exc) or "404" in str(exc) or "not found" in str(exc).lower()):
                    continue
                raise
        raise last_exc or RuntimeError("Nenhum provedor de IA respondeu.")

    async def generate_json(
        self,
        prompt: str,
        system_instruction: str,
        schema: dict[str, Any],
        *,
        deep: bool = False,
    ) -> dict[str, Any]:
        chain = self._build_chain(deep=deep)
        if not chain:
            if self.force_local_only:
                raise ValueError("Modo 100% Local ativo, mas o servidor Ollama local não está configurado.")
            raise ValueError(
                "Nenhuma chave de API configurada. Abra 'Minha AURA' (Preferências) e informe sua chave Groq ou Google Gemini."
            )

        last_exc: Exception | None = None
        for idx, prov in enumerate(chain):
            try:
                out = await prov.generate_json(prompt, system_instruction, schema, deep=deep)
                self.last_provider_used = prov.name
                self.name = prov.name
                self.last_fallback_used = idx > 0
                return out
            except Exception as exc:
                last_exc = exc
                if idx + 1 < len(chain) and (_is_retryable_limit_error(exc) or "404" in str(exc) or "not found" in str(exc).lower()):
                    continue
                raise
        raise last_exc or RuntimeError("Nenhum provedor de IA retornou JSON válido.")

    async def transcribe_audio_file(
        self,
        file_path: str,
        mime_type: str,
        *,
        previous_tail: str = "",
        meeting_title: str = "",
    ) -> str:
        """Transcreve áudio usando o slot `stt_provider` com chunking+overlap 1,5 s, glossário e fallback automático."""
        if self.force_local_only or self.prefs.ai.stt_provider == "local_whisper":
            raise NotImplementedError(
                "Modo 100% Local ativo: use a transcrição local do navegador ou configure o Whisper local."
            )

        stt = self.prefs.ai.stt_provider
        glossary = self.prefs.glossary
        keys = self.prefs.keys

        attempts: list[tuple[str, Any]] = []

        if stt == "groq_whisper" and keys.groq_api_key:
            attempts.append(
                ("groq_whisper", GroqAudioTranscriber(keys.groq_api_key, self.prefs.ai.stt_model or "whisper-large-v3-turbo", GROQ_BASE_URL))
            )
        elif stt == "openai_whisper" and keys.openai_api_key:
            attempts.append(
                ("openai_whisper", GroqAudioTranscriber(keys.openai_api_key, self.prefs.ai.stt_model or "whisper-1", keys.openai_base_url or "https://api.openai.com/v1"))
            )
        elif stt == "deepgram" and keys.deepgram_api_key:
            attempts.append(
                ("deepgram", DeepgramAudioTranscriber(keys.deepgram_api_key, self.prefs.ai.stt_model or "nova-2"))
            )

        # Fallback automático: Gemini Transcribe (ou Groq se Gemini foi o escolhido)
        gemini_key = keys.gemini_api_key or self.cfg.gemini_api_key
        if gemini_key:
            attempts.append(
                (
                    "gemini",
                    GeminiProvider(
                        api_key=gemini_key,
                        live_model=self.cfg.gemini_live_model,
                        deep_model=self.cfg.gemini_deep_model,
                        transcribe_model=self.cfg.gemini_transcribe_model,
                    ),
                )
            )
        if stt != "groq_whisper" and keys.groq_api_key:
            attempts.append(
                ("groq_whisper", GroqAudioTranscriber(keys.groq_api_key, "whisper-large-v3-turbo", GROQ_BASE_URL))
            )

        if not attempts:
            raise ValueError(
                "Nenhum provedor de transcrição configurado. Informe sua chave Groq (grátis) ou Gemini em 'Minha AURA'."
            )

        chunks, cleanup_dirs = await asyncio.to_thread(prepare_audio_chunks_for_stt, file_path)
        try:
            stitched_parts: list[str] = []
            rolling_tail = previous_tail or ""

            for chunk_path in chunks:
                chunk_mime = "audio/wav" if chunk_path.suffix.lower() == ".wav" else mime_type
                chunk_text = ""
                last_exc: Exception | None = None
                for idx, (label, engine) in enumerate(attempts):
                    try:
                        if isinstance(engine, GeminiProvider):
                            chunk_text = await engine.transcribe_audio_file(str(chunk_path), chunk_mime)
                        elif isinstance(engine, GroqAudioTranscriber):
                            chunk_text = await engine.transcribe(
                                str(chunk_path),
                                chunk_mime,
                                glossary=glossary,
                                previous_tail=rolling_tail,
                                meeting_title=meeting_title,
                            )
                        else:
                            chunk_text = await engine.transcribe(str(chunk_path), chunk_mime, glossary=glossary)
                        self.last_provider_used = label
                        self.last_fallback_used = idx > 0
                        last_exc = None
                        break
                    except Exception as exc:
                        last_exc = exc
                        if idx + 1 < len(attempts):
                            continue
                        raise
                if last_exc is not None:
                    raise last_exc

                cleaned = strip_whisper_hallucinations(chunk_text)
                if not cleaned:
                    continue
                if rolling_tail:
                    cleaned = deduplicate_overlap_text(rolling_tail, cleaned)
                if cleaned:
                    stitched_parts.append(cleaned)
                    rolling_tail = " ".join((rolling_tail + " " + cleaned).split()[-30:])

            return "\n".join(stitched_parts).strip()
        finally:
            cleanup_temp_dirs(cleanup_dirs)


async def test_single_provider(provider_id: str, cfg: AppConfig, prefs: AuraPreferences | None = None) -> dict[str, Any]:
    """Testa conectividade individual de cada provedor de API cadastrado em Minha AURA."""
    p = prefs or load_preferences(cfg)
    pid = (provider_id or "").strip().lower()
    keys = p.keys

    if pid == "groq":
        if not keys.groq_api_key:
            raise ValueError("Informe a Groq API Key (console.groq.com).")
        candidates = ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
        if p.ai.fast_llm == "groq" and p.ai.fast_model and p.ai.fast_model not in ("llama-3.3-70b-versatile", "llama3-70b-8192"):
            candidates = [p.ai.fast_model] + [m for m in candidates if m != p.ai.fast_model]
        last_err: Exception | None = None
        for m in candidates:
            try:
                prov = OpenAICompatProvider(base_url=GROQ_BASE_URL, api_key=keys.groq_api_key, model=m)
                reply = await prov.generate_text("Responda apenas: OK", "Responda literalmente OK.")
                return {"ok": True, "provider": f"groq ({m})", "reply": reply[:40]}
            except Exception as exc:
                last_err = exc
                if "404" in str(exc) or "model_not_found" in str(exc).lower() or "does not exist" in str(exc).lower():
                    continue
                raise
        raise last_err or RuntimeError("Não foi possível conectar ao Groq.")

    if pid == "gemini":
        key = keys.gemini_api_key or cfg.gemini_api_key
        if not key:
            raise ValueError("Informe a Google Gemini API Key (aistudio.google.com).")
        last_err: Exception | None = None
        for m in ("gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-4-hydrogen"):
            try:
                prov = GeminiProvider(api_key=key, live_model=m, deep_model=m)
                reply = await prov.generate_text("Responda apenas: OK", "Responda literalmente OK.", deep=False)
                return {"ok": True, "provider": f"gemini ({m})", "reply": reply[:40]}
            except Exception as exc:
                last_err = exc
                if "404" in str(exc) or "not found" in str(exc).lower():
                    continue
                raise
        raise last_err or RuntimeError("Não foi possível conectar ao Gemini.")

    if pid == "claude":
        key = keys.claude_api_key or cfg.claude_api_key
        if not key:
            raise ValueError("Informe a Anthropic Claude API Key.")
        prov = ClaudeProvider(api_key=key, model=cfg.claude_model)
        reply = await prov.generate_text("Responda apenas: OK", "Responda literalmente OK.")
        return {"ok": True, "provider": "claude", "reply": reply[:40]}

    if pid == "openai":
        if not keys.openai_api_key:
            raise ValueError("Informe a OpenAI API Key.")
        prov = OpenAICompatProvider(base_url=keys.openai_base_url or "https://api.openai.com/v1", api_key=keys.openai_api_key, model="gpt-4.1-mini")
        reply = await prov.generate_text("Responda apenas: OK", "Responda literalmente OK.")
        return {"ok": True, "provider": "openai", "reply": reply[:40]}

    if pid == "openrouter":
        if not keys.openrouter_api_key:
            raise ValueError("Informe a OpenRouter API Key (openrouter.ai).")
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{OPENROUTER_BASE_URL}/auth/key",
                headers={"Authorization": f"Bearer {keys.openrouter_api_key}"},
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"OpenRouter retornou HTTP {resp.status_code}: {resp.text[:200]}")
        return {"ok": True, "provider": "openrouter", "reply": "Chave válida"}

    if pid == "deepgram":
        if not keys.deepgram_api_key:
            raise ValueError("Informe a Deepgram API Key.")
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                "https://api.deepgram.com/v1/projects",
                headers={"Authorization": f"Token {keys.deepgram_api_key}"},
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Deepgram retornou HTTP {resp.status_code}: {resp.text[:200]}")
        return {"ok": True, "provider": "deepgram", "reply": "Chave válida"}

    if pid == "elevenlabs":
        if not keys.elevenlabs_api_key:
            raise ValueError("Informe a ElevenLabs API Key.")
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                "https://api.elevenlabs.io/v1/user",
                headers={"xi-api-key": keys.elevenlabs_api_key},
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"ElevenLabs retornou HTTP {resp.status_code}: {resp.text[:200]}")
        return {"ok": True, "provider": "elevenlabs", "reply": "Chave válida"}

    if pid == "ollama":
        url = f"{(keys.ollama_base_url or 'http://localhost:11434/v1').rstrip('/')}/models"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            if resp.status_code >= 400:
                raise RuntimeError(f"Ollama retornou HTTP {resp.status_code}")
            models = [m.get("id", "") for m in (resp.json().get("data") or [])]
        return {"ok": True, "provider": "ollama", "reply": f"{len(models)} modelo(s) local(is)"}

    raise ValueError(f"Provedor não suportado para teste: {provider_id}")
