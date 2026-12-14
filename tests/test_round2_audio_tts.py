"""Testes automatizados da Rodada 2: Pipeline de Áudio (VAD, Overlap 1,5 s, Glossário) e Motor TTS."""

from __future__ import annotations

import asyncio
import io
import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from fastapi.testclient import TestClient

import app as app_module
from config import AppConfig
from services.audio_pipeline import (
    build_whisper_glossary_prompt,
    cleanup_temp_dirs,
    deduplicate_overlap_text,
    prepare_audio_chunks_for_stt,
    split_wav_with_overlap,
    strip_whisper_hallucinations,
    wav_has_speech,
)
from services.preferences import AuraPreferences
from services.tts_engine import (
    sanitize_for_speech,
    speed_to_edge_rate,
    split_sentences,
    synthesize_speech,
)


def _make_wav_bytes(seconds: float, *, amplitude: int = 0, freq: float = 440.0, rate: int = 16000) -> bytes:
    total = int(seconds * rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        if amplitude == 0:
            wf.writeframes(b"\x00\x00" * total)
        else:
            samples = [int(amplitude * math.sin(2.0 * math.pi * freq * i / rate)) for i in range(total)]
            wf.writeframes(struct.pack(f"<{total}h", *samples))
    return buf.getvalue()


class TestRound2AudioAndTTS(unittest.TestCase):
    def test_whisper_hallucinations_and_overlap_dedup(self) -> None:
        raw = "Legendas pela comunidade Amara.org\nVamos aprovar o piloto de telemetria CPA.\nObrigado por assistir!"
        self.assertEqual(strip_whisper_hallucinations(raw), "Vamos aprovar o piloto de telemetria CPA.")
        self.assertEqual(strip_whisper_hallucinations("sim sim sim sim sim sim"), "")

        prev = "Aprovamos o novo fluxo de bancada e peças com o Grupo CPA"
        nxt = "com o grupo CPA para começar já na segunda-feira."
        stitched = deduplicate_overlap_text(prev, nxt)
        self.assertEqual(stitched, "para começar já na segunda-feira.")

        prompt = build_whisper_glossary_prompt(
            ["Grupo CPA", "MPS", "Ricoh", "RACI"],
            previous_tail="fechamos o escopo inicial",
            meeting_title="Qualidade CPA",
        )
        self.assertIn("Grupo CPA", prompt)
        self.assertIn("Qualidade CPA", prompt)
        self.assertIn("escopo inicial", prompt)

    def test_wav_vad_and_overlap_splitting(self) -> None:
        silent_wav = _make_wav_bytes(1.5, amplitude=0)
        voice_wav = _make_wav_bytes(1.5, amplitude=8000, freq=320.0)
        self.assertFalse(wav_has_speech(silent_wav))
        self.assertTrue(wav_has_speech(voice_wav))

        with tempfile.TemporaryDirectory() as td:
            long_wav = Path(td) / "long.wav"
            long_wav.write_bytes(_make_wav_bytes(12.0, amplitude=5000))
            chunks = split_wav_with_overlap(long_wav, chunk_seconds=5.0, overlap_seconds=1.5)
            try:
                self.assertEqual(len(chunks), 3)
                # Verifica duração do primeiro chunk (~5s a 16 kHz)
                with wave.open(str(chunks[0]), "rb") as wf:
                    self.assertEqual(wf.getframerate(), 16000)
                    self.assertAlmostEqual(wf.getnframes() / 16000.0, 5.0, delta=0.1)
            finally:
                if len(chunks) > 1:
                    cleanup_temp_dirs([chunks[0].parent])

            # Arquivo curto não precisa fatiar
            short_wav = Path(td) / "short.wav"
            short_wav.write_bytes(voice_wav)
            same_chunks, dirs = prepare_audio_chunks_for_stt(short_wav, chunk_seconds=10.0)
            self.assertEqual(same_chunks, [short_wav])
            self.assertEqual(dirs, [])

    def test_tts_sanitizer_sentences_and_local_isolation(self) -> None:
        md = (
            "## Resumo Executivo\n"
            "- **Aprovado:** piloto IoT às 14h30 por R$ 150,00.\n"
            "Veja [o documento](https://exemplo.com/doc) e código ```mermaid\ngraph TD\nA-->B\n```"
        )
        clean = sanitize_for_speech(md)
        self.assertNotIn("**", clean)
        self.assertNotIn("```", clean)
        self.assertNotIn("https://", clean)
        self.assertIn("14 horas e 30", clean)
        self.assertIn("150,00 reais", clean)
        self.assertIn("o documento", clean)

        sents = split_sentences("Primeira frase clara! Segunda frase importante? Terceira frase final.")
        self.assertEqual(len(sents), 3)

        self.assertEqual(speed_to_edge_rate(1.0), "+0%")
        self.assertEqual(speed_to_edge_rate(1.25), "+25%")
        self.assertEqual(speed_to_edge_rate(0.85), "-15%")

        # Modo local_only nunca faz chamada externa
        res = asyncio.run(
            synthesize_speech(
                "**Teste** local sigiloso.",
                AppConfig(),
                AuraPreferences(),
                force_local_only=True,
            )
        )
        self.assertTrue(res["use_browser_tts"])
        self.assertEqual(res["provider_used"], "local_tts")
        self.assertEqual(res["clean_text"], "Teste local sigiloso.")

    def test_fastapi_tts_and_chunk_endpoints(self) -> None:
        client = TestClient(app_module.app)

        r_voices = client.get("/api/tts/voices")
        self.assertEqual(r_voices.status_code, 200)
        self.assertGreaterEqual(len(r_voices.json().get("voices", [])), 3)

        r_split = client.post("/api/tts/split", json={"text": "**Olá!** Tudo bem? Vamos começar."})
        self.assertEqual(r_split.status_code, 200)
        self.assertEqual(r_split.json()["sentences"], ["Olá!", "Tudo bem?", "Vamos começar."])

        r_local_tts = client.post(
            "/api/tts/synthesize",
            json={"text": "Teste sigiloso local", "local_only": True},
        )
        self.assertEqual(r_local_tts.status_code, 200)
        self.assertTrue(r_local_tts.json().get("use_browser_tts"))

        # Cria reunião temporária e testa silêncio no transcribe-chunk
        created = client.post("/api/meetings", json={"title": "Teste Rodada 2"}).json()
        mid = created["id"]
        try:
            silent_wav = _make_wav_bytes(1.0, amplitude=0)
            r_chunk = client.post(
                f"/api/meetings/{mid}/transcribe-chunk",
                files={"file": ("chunk.wav", silent_wav, "audio/wav")},
                data={"channel": "mic", "previous_tail": ""},
            )
            self.assertEqual(r_chunk.status_code, 200)
            self.assertTrue(r_chunk.json().get("skipped"))
            self.assertEqual(r_chunk.json().get("reason"), "silence")
        finally:
            client.delete(f"/api/meetings/{mid}")


if __name__ == "__main__":
    unittest.main()
