"""Serviço de transcrição de áudio ao vivo via Gemini Live Transcribe (WebSocket)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from google import genai
from google.genai import types

from services.usage_tracker import record_audio_usage


class GeminiLiveTranscriber:
    """Mantém sessão de streaming PCM 16kHz -> Gemini 3.5 Transcribe Live."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-transcribe-live",
        on_event: Callable[[dict], Awaitable[None]] | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = model or "gemini-3.5-transcribe-live"
        self.on_event = on_event
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=200)
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._bytes_sent = 0

    async def start(self) -> None:
        if not self.api_key:
            raise ValueError("Gemini API Key não configurada para transcrição ao vivo.")
        self._task = asyncio.create_task(self._run_loop())

    async def send_pcm(self, chunk: bytes) -> None:
        if self._stop_event.is_set():
            return
        try:
            self._queue.put_nowait(chunk)
            self._bytes_sent += len(chunk)
        except asyncio.QueueFull:
            # Descarta o bloco mais antigo para evitar atraso acumulado
            try:
                _ = self._queue.get_nowait()
                self._queue.put_nowait(chunk)
            except Exception:
                pass

    async def stop(self) -> None:
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except Exception:
                self._task.cancel()
        if self._bytes_sent > 0:
            record_audio_usage(model=self.model, feature="Transcrição ao Vivo", audio_in_sec=self._bytes_sent / 32000.0)
            self._bytes_sent = 0

    async def _emit(self, payload: dict) -> None:
        if self.on_event:
            await self.on_event(payload)

    async def _run_loop(self) -> None:
        client = genai.Client(api_key=self.api_key, http_options={"api_version": "v1beta"})
        config = types.LiveConnectConfig(
            response_modalities=["TEXT"],
            input_audio_transcription=types.AudioTranscriptionConfig(),
        )

        # Reconecta automaticamente se a sessão atingir limite (~10 min) enquanto o usuário grava
        while not self._stop_event.is_set():
            try:
                await self._emit({"type": "status", "status": "connecting", "message": "Conectando ao Gemini Live Transcribe..."})
                async with client.aio.live.connect(model=self.model, config=config) as session:
                    await self._emit({"type": "status", "status": "connected", "message": f"Escutando ao vivo ({self.model})"})

                    sender = asyncio.create_task(self._sender(session))
                    receiver = asyncio.create_task(self._receiver(session))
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
                break
            except Exception as exc:
                if self._stop_event.is_set():
                    break
                await self._emit(
                    {
                        "type": "error",
                        "message": f"Falha na transcrição ao vivo ({self.model}): {exc}",
                    }
                )
                # Evita loop infinito imediato em caso de erro de chave/rede
                await asyncio.sleep(3.0)
                if any(k in str(exc).lower() for k in ("api key", "401", "403", "invalid", "permission")):
                    break

        await self._emit({"type": "status", "status": "stopped", "message": "Escuta encerrada."})

    async def _sender(self, session) -> None:
        while not self._stop_event.is_set():
            chunk = await self._queue.get()
            if chunk is None:
                try:
                    await session.send_realtime_input(audio_stream_end=True)
                except Exception:
                    pass
                return
            if chunk:
                await session.send_realtime_input(
                    audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
                )

    async def _receiver(self, session) -> None:
        async for msg in session.receive():
            if self._stop_event.is_set():
                return
            server_content = getattr(msg, "server_content", None)
            if not server_content:
                continue

            interim = getattr(server_content, "interim_input_transcription", None)
            if interim and getattr(interim, "text", None):
                text = interim.text.strip()
                if text:
                    await self._emit({"type": "interim", "text": text})

            final_tr = getattr(server_content, "input_transcription", None)
            if final_tr and getattr(final_tr, "text", None):
                text = final_tr.text.strip()
                if text:
                    await self._emit({"type": "final", "text": text})

            # Alguns modelos/modos retornam o texto diretamente em model_turn
            model_turn = getattr(server_content, "model_turn", None)
            if model_turn and getattr(model_turn, "parts", None):
                parts_text = " ".join(
                    p.text.strip() for p in model_turn.parts if getattr(p, "text", None)
                ).strip()
                if parts_text:
                    await self._emit({"type": "final", "text": parts_text})
