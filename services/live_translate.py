"""Tradução Simultânea em Tempo Real (Speech-to-Speech + Legendas Duplas).

Suporta dois modos via Gemini Live API (v1beta):
- mode="direct": usa `gemini-3.5-live-translate-preview` com `TranslationConfig`
  (qualquer idioma falado -> idioma destino, ideal para reuniões/vídeos/treinamentos internacionais).
- mode="bilateral": usa `gemini-3.8-live` como intérprete simultâneo bidirecional
  (ex.: Português <-> Inglês/Espanhol/Chinês em conversa ao vivo).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from google import genai
from google.genai import types

from config import AppConfig
from services.usage_tracker import record_audio_usage

LIVE_TRANSLATE_MODEL = "gemini-3.5-live-translate-preview"
BILATERAL_TRANSLATE_MODEL = "gemini-3.8-live"
TRANSLATE_VOICE_NAME = "Aoede"

TRANSLATE_LANGUAGES: dict[str, str] = {
    "pt": "Português (BR)",
    "en": "English",
    "es": "Español",
    "zh": "中文 (Chinês)",
    "ja": "日本語 (Japonês)",
    "de": "Deutsch",
    "fr": "Français",
    "it": "Italiano",
    "ko": "한국어 (Coreano)",
}


def _normalize_lang(code: str, default: str = "pt") -> str:
    clean = (code or "").strip().lower().split("-")[0]
    return clean if clean in TRANSLATE_LANGUAGES else default


def _build_bilateral_instruction(lang_a: str, lang_b: str) -> str:
    name_a = TRANSLATE_LANGUAGES.get(lang_a, lang_a)
    name_b = TRANSLATE_LANGUAGES.get(lang_b, lang_b)
    return (
        f"Você é um intérprete simultâneo corporativo em tempo real entre {name_a} e {name_b}.\n"
        "REGRAS ABSOLUTAS:\n"
        f"1. Se a fala recebida estiver em {name_a}, fale IMEDIATAMENTE APENAS a tradução natural e fiel em {name_b}.\n"
        f"2. Se a fala recebida estiver em {name_b}, fale IMEDIATAMENTE APENAS a tradução natural e fiel em {name_a}.\n"
        f"3. Se alguém falar em outro idioma, traduza para {name_a}.\n"
        "4. NUNCA responda perguntas, NUNCA dê opiniões, NUNCA diga 'claro', 'a tradução é' ou qualquer comentário extra.\n"
        "5. Preserve fielmente nomes próprios, marcas, modelos e siglas técnicas (ex.: Grupo CPA, Ricoh, Kyocera, MPS, POP, Part Number).\n"
    )


class GeminiLiveTranslator:
    """Ponte WebSocket <-> Gemini Live API para tradução simultânea de voz + legendas."""

    def __init__(
        self,
        cfg: AppConfig,
        *,
        mode: str = "direct",
        target_lang: str = "pt",
        source_lang: str = "pt",
        echo_target: bool = False,
        on_audio: Callable[[bytes], Awaitable[None]],
        on_event: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        self.cfg = cfg
        self.mode = "bilateral" if (mode or "").strip().lower() == "bilateral" else "direct"
        self.target_lang = _normalize_lang(target_lang, "pt")
        self.source_lang = _normalize_lang(source_lang, "pt")
        if self.mode == "bilateral" and self.target_lang == self.source_lang:
            self.target_lang = "en" if self.source_lang == "pt" else "pt"
        self.echo_target = bool(echo_target)
        self.on_audio = on_audio
        self.on_event = on_event

        self.model_name = (
            BILATERAL_TRANSLATE_MODEL if self.mode == "bilateral" else LIVE_TRANSLATE_MODEL
        )
        self._in_queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=250)
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._bytes_in = 0
        self._bytes_out = 0

    async def start(self) -> None:
        if not self.cfg.gemini_api_key:
            raise ValueError("Gemini API Key não configurada.")
        self._task = asyncio.create_task(self._run_session())

    async def send_audio(self, pcm_bytes: bytes) -> None:
        if self._stop_event.is_set() or not pcm_bytes:
            return
        try:
            self._in_queue.put_nowait(pcm_bytes)
        except asyncio.QueueFull:
            try:
                _ = self._in_queue.get_nowait()
                self._in_queue.put_nowait(pcm_bytes)
            except Exception:
                pass

    async def stop(self) -> None:
        self._stop_event.set()
        try:
            self._in_queue.put_nowait(None)
        except Exception:
            pass
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=4.0)
            except Exception:
                self._task.cancel()
        if self._bytes_in > 0 or self._bytes_out > 0:
            record_audio_usage(
                model=self.model_name,
                feature="Tradução Simultânea",
                audio_in_sec=self._bytes_in / 32000.0,
                audio_out_sec=self._bytes_out / 48000.0,
            )
            self._bytes_in = 0
            self._bytes_out = 0

    def _build_live_config(self) -> types.LiveConnectConfig:
        if self.mode == "direct":
            return types.LiveConnectConfig(
                response_modalities=[types.Modality.AUDIO],
                translation_config=types.TranslationConfig(
                    target_language_code=self.target_lang,
                    echo_target_language=self.echo_target,
                ),
                input_audio_transcription=types.AudioTranscriptionConfig(),
                output_audio_transcription=types.AudioTranscriptionConfig(),
                context_window_compression=types.ContextWindowCompressionConfig(
                    sliding_window=types.SlidingWindow()
                ),
            )

        return types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=TRANSLATE_VOICE_NAME
                    )
                )
            ),
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    silence_duration_ms=700,
                )
            ),
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow()
            ),
            system_instruction=types.Content(
                parts=[
                    types.Part(
                        text=_build_bilateral_instruction(self.source_lang, self.target_lang)
                    )
                ]
            ),
        )

    async def _run_session(self) -> None:
        client = genai.Client(
            api_key=self.cfg.gemini_api_key,
            http_options={"api_version": "v1beta"},
        )
        live_cfg = self._build_live_config()
        target_label = TRANSLATE_LANGUAGES.get(self.target_lang, self.target_lang)
        source_label = TRANSLATE_LANGUAGES.get(self.source_lang, self.source_lang)

        try:
            await self.on_event(
                {
                    "type": "status",
                    "status": "connecting",
                    "message": "Conectando intérprete simultâneo…",
                }
            )
            async with client.aio.live.connect(
                model=self.model_name, config=live_cfg
            ) as session:
                ready_msg = (
                    f"Intérprete bilateral ativo: {source_label} ↔ {target_label}"
                    if self.mode == "bilateral"
                    else f"Traduzindo ao vivo → {target_label}"
                )
                await self.on_event(
                    {
                        "type": "status",
                        "status": "connected",
                        "mode": self.mode,
                        "model": self.model_name,
                        "source_lang": self.source_lang,
                        "target_lang": self.target_lang,
                        "message": ready_msg,
                    }
                )

                sender = asyncio.create_task(self._sender_loop(session))
                receiver = asyncio.create_task(self._receiver_loop(session))
                done, pending = await asyncio.wait(
                    {sender, receiver},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                for task in done:
                    exc = task.exception()
                    if exc and not isinstance(exc, asyncio.CancelledError):
                        raise exc
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            if not self._stop_event.is_set():
                await self.on_event(
                    {
                        "type": "error",
                        "message": f"Tradução simultânea encerrada: {exc}",
                    }
                )

    async def _sender_loop(self, session: Any) -> None:
        while not self._stop_event.is_set():
            payload = await self._in_queue.get()
            if payload is None:
                break
            self._bytes_in += len(payload)
            await session.send_realtime_input(
                audio=types.Blob(data=payload, mime_type="audio/pcm;rate=16000")
            )

    async def _receiver_loop(self, session: Any) -> None:
        while not self._stop_event.is_set():
            async for msg in session.receive():
                if self._stop_event.is_set():
                    return
                sc = msg.server_content
                if not sc:
                    continue

                if sc.interrupted:
                    await self.on_event({"type": "interrupted"})

                if sc.input_transcription and sc.input_transcription.text:
                    await self.on_event(
                        {
                            "type": "input_transcript",
                            "text": sc.input_transcription.text,
                        }
                    )

                if sc.output_transcription and sc.output_transcription.text:
                    await self.on_event(
                        {
                            "type": "output_transcript",
                            "text": sc.output_transcription.text,
                        }
                    )

                if sc.model_turn and sc.model_turn.parts:
                    for part in sc.model_turn.parts:
                        if part.inline_data and part.inline_data.data:
                            self._bytes_out += len(part.inline_data.data)
                            await self.on_audio(part.inline_data.data)

                if sc.turn_complete:
                    await self.on_event({"type": "turn_complete"})
