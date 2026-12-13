"""Motor de Voz Natural da AURA (TTS) com sanitizador de Markdown, streaming por frase e roteador de 4 provedores."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx

from config import AppConfig
from services.preferences import AuraPreferences, load_preferences

TTS_VOICES_PTBR: list[dict[str, str]] = [
    {
        "id": "pt-BR-ThalitaMultilingualNeural",
        "label": "Thalita (Natural · Executiva)",
        "gender": "Feminina",
        "provider": "edge_tts",
    },
    {
        "id": "pt-BR-FranciscaNeural",
        "label": "Francisca (Clara · Padrão)",
        "gender": "Feminina",
        "provider": "edge_tts",
    },
    {
        "id": "pt-BR-AntonioNeural",
        "label": "Antonio (Masculina · Sóbria)",
        "gender": "Masculina",
        "provider": "edge_tts",
    },
]

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U0001FA70-\U0001FAFF"
    "\u2600-\u27BF"
    "\u2300-\u23FF"
    "]+",
    flags=re.UNICODE,
)


def sanitize_for_speech(text: str) -> str:
    """Limpa Markdown, código, URLs e símbolos visuais para soar natural em português falado."""
    if not text:
        return ""
    s = str(text)
    # Remove blocos de código cercados (ex.: mermaid / json)
    s = re.sub(r"```[\s\S]*?```", " ", s)
    # Links Markdown [rótulo](url) → rótulo
    s = re.sub(r"\[([^\]]+)\]\((?:https?://|file://|/)[^)]+\)", r"\1", s)
    # URLs soltas
    s = re.sub(r"https?://\S+", " ", s)
    # Linhas separadoras de tabela Markdown |---|---|
    s = re.sub(r"^\s*\|?(?:\s*:?-+:?\s*\|)+\s*$", " ", s, flags=re.M)
    # Pipes de tabela viram pausas naturais
    s = s.replace("|", ", ")
    # Cabeçalhos, negrito, itálico, código inline e citações
    s = re.sub(r"^\s{0,3}#{1,6}\s*", "", s, flags=re.M)
    s = re.sub(r"^\s*>\s*", "", s, flags=re.M)
    s = re.sub(r"^\s*[-*•★✓✔✕✗]\s+", "", s, flags=re.M)
    s = re.sub(r"[*_~`]+", "", s)
    # Emojis e setas
    s = _EMOJI_RE.sub(" ", s)
    s = s.replace("→", " para ").replace("↔", " e ").replace("·", ", ")
    # Normalizações úteis para português falado executivo
    s = re.sub(r"R\$\s*(\d+(?:[.,]\d+)?)", r"\1 reais", s)
    s = re.sub(r"\b(\d{1,2})h(\d{2})\b", r"\1 horas e \2", s)
    s = re.sub(r"\b(\d{1,2})h\b", r"\1 horas", s)
    # Quebras de linha viram pausa de frase
    s = re.sub(r"\r?\n+", ". ", s)
    s = re.sub(r"\.\s*\.", ".", s)
    s = re.sub(r",\s*,", ",", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def split_sentences(text: str, max_chars: int = 240) -> list[str]:
    """Divide texto sanitizado em frases curtas e naturais para reprodução em streaming (baixa latência)."""
    clean = sanitize_for_speech(text)
    if not clean:
        return []
    raw_parts = re.split(r"(?<=[.!?])\s+", clean)
    sentences: list[str] = []
    for part in raw_parts:
        p = part.strip()
        if not p:
            continue
        if len(p) <= max_chars:
            sentences.append(p)
        else:
            # Quebra em vírgulas/ponto-e-vírgula se a frase for muito longa
            sub = ""
            for piece in re.split(r"(?<=[,;:])\s+", p):
                if len(sub) + len(piece) + 1 <= max_chars:
                    sub = f"{sub} {piece}".strip()
                else:
                    if sub:
                        sentences.append(sub)
                    sub = piece.strip()
            if sub:
                sentences.append(sub)
    return sentences


def speed_to_edge_rate(speed: float) -> str:
    """Converte multiplicador (0.8..1.5) para formato de taxa do Edge TTS ('-20%'..'+50%')."""
    clamped = max(0.75, min(1.6, float(speed or 1.0)))
    pct = int(round((clamped - 1.0) * 100))
    return f"+{pct}%" if pct >= 0 else f"{pct}%"


async def _synth_edge_tts(clean_text: str, voice: str, speed: float) -> bytes:
    import edge_tts

    chosen_voice = voice or "pt-BR-ThalitaMultilingualNeural"
    rate = speed_to_edge_rate(speed)
    comm = edge_tts.Communicate(text=clean_text, voice=chosen_voice, rate=rate)
    chunks: list[bytes] = []
    async for msg in comm.stream():
        if msg.get("type") == "audio" and msg.get("data"):
            chunks.append(msg["data"])
    audio = b"".join(chunks)
    if not audio:
        raise RuntimeError("Edge TTS retornou áudio vazio.")
    return audio


async def _synth_openai_tts(clean_text: str, api_key: str, speed: float, base_url: str = "https://api.openai.com/v1") -> bytes:
    url = f"{base_url.rstrip('/')}/audio/speech"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {
        "model": "gpt-4o-mini-tts",
        "voice": "nova",
        "input": clean_text[:4000],
        "speed": max(0.75, min(1.5, float(speed or 1.0))),
        "response_format": "mp3",
    }
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            # Fallback para tts-1 se gpt-4o-mini-tts não estiver disponível
            payload["model"] = "tts-1"
            resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"OpenAI TTS erro ({resp.status_code}): {resp.text[:200]}")
        return resp.content


async def _synth_elevenlabs(clean_text: str, api_key: str, voice_id: str = "EXAVITQu4vr4xnSDxMaL") -> bytes:
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    headers = {
        "xi-api-key": api_key,
        "Accept": "audio/mpeg",
        "Content-Type": "application/json",
    }
    payload = {
        "text": clean_text[:2500],
        "model_id": "eleven_multilingual_v2",
        "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
    }
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"ElevenLabs erro ({resp.status_code}): {resp.text[:200]}")
        return resp.content


async def synthesize_speech(
    text: str,
    cfg: AppConfig,
    prefs: AuraPreferences | None = None,
    *,
    voice: str | None = None,
    speed: float | None = None,
    provider: str | None = None,
    force_local_only: bool = False,
) -> dict[str, Any]:
    """
    Sintetiza texto limpo usando o Slot 4 (`tts_provider`) configurado em Minha AURA.
    Retorna dict com `audio_bytes`, `media_type`, `provider_used`, `voice_used`, `use_browser_tts`.
    """
    p = prefs or load_preferences(cfg)
    clean_text = sanitize_for_speech(text)
    if not clean_text:
        raise ValueError("Texto vazio após limpeza para fala.")

    chosen_provider = (provider or p.ai.tts_provider or "edge_tts").strip().lower()
    chosen_voice = (voice or p.ai.tts_voice or "pt-BR-ThalitaMultilingualNeural").strip()
    chosen_speed = float(speed if speed is not None else (p.ai.tts_speed or 1.0))

    if force_local_only or p.ai.preset == "local_only" or chosen_provider == "local_tts":
        return {
            "audio_bytes": b"",
            "media_type": "application/json",
            "provider_used": "local_tts",
            "voice_used": "browser-pt-BR",
            "clean_text": clean_text,
            "speed": chosen_speed,
            "use_browser_tts": True,
        }

    # Tenta provedor pago escolhido, com fallback automático para Edge TTS gratuito
    if chosen_provider == "openai_tts" and p.keys.openai_api_key:
        try:
            audio = await _synth_openai_tts(clean_text, p.keys.openai_api_key, chosen_speed, p.keys.openai_base_url)
            return {
                "audio_bytes": audio,
                "media_type": "audio/mpeg",
                "provider_used": "openai_tts",
                "voice_used": "nova",
                "clean_text": clean_text,
                "use_browser_tts": False,
            }
        except Exception:
            pass

    if chosen_provider == "elevenlabs" and p.keys.elevenlabs_api_key:
        try:
            audio = await _synth_elevenlabs(clean_text, p.keys.elevenlabs_api_key)
            return {
                "audio_bytes": audio,
                "media_type": "audio/mpeg",
                "provider_used": "elevenlabs",
                "voice_used": "eleven_multilingual_v2",
                "clean_text": clean_text,
                "use_browser_tts": False,
            }
        except Exception:
            pass

    # Padrão gratuito: Edge TTS neural PT-BR (com 1 tentativa de fallback de voz se necessário)
    last_exc: Exception | None = None
    for candidate_voice in (chosen_voice, "pt-BR-FranciscaNeural"):
        try:
            audio = await _synth_edge_tts(clean_text, candidate_voice, chosen_speed)
            return {
                "audio_bytes": audio,
                "media_type": "audio/mpeg",
                "provider_used": "edge_tts",
                "voice_used": candidate_voice,
                "clean_text": clean_text,
                "use_browser_tts": False,
            }
        except Exception as exc:
            last_exc = exc
            if candidate_voice == "pt-BR-FranciscaNeural":
                break
            await asyncio.sleep(0.15)

    # Último recurso (ex.: máquina sem internet): devolve fallback para fala nativa do navegador
    return {
        "audio_bytes": b"",
        "media_type": "application/json",
        "provider_used": "browser_fallback",
        "voice_used": "browser-pt-BR",
        "clean_text": clean_text,
        "speed": chosen_speed,
        "use_browser_tts": True,
        "warning": str(last_exc) if last_exc else "",
    }
