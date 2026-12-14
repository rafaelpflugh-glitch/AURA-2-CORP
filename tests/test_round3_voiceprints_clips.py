"""Testes automatizados da Fase 3: Identificação em 3 Camadas, Voiceprints Locais LGPD, Clipes 3s e Timestamps."""

from __future__ import annotations

import io
import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from fastapi.testclient import TestClient

import app as app_module
import services.voiceprints as vp_mod
from storage import format_transcript_text


def _synth_voice_wav(seconds: float, harmonics: list[tuple[float, float]], rate: int = 16000) -> bytes:
    """Gera WAV PCM16 mono sintético com perfil harmônico/formante específico para simular timbres distintos."""
    total = int(seconds * rate)
    samples = []
    for i in range(total):
        t = i / rate
        # Envelope leve de fala (modulação 3 Hz)
        env = 0.65 + 0.35 * math.sin(2.0 * math.pi * 3.0 * t)
        val = 0.0
        for freq, amp in harmonics:
            val += amp * math.sin(2.0 * math.pi * freq * t)
        s = max(-1.0, min(1.0, val * env))
        samples.append(int(s * 24000))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack(f"<{total}h", *samples))
    return buf.getvalue()


class TestRound3VoiceprintsAndClips(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_vp_file = vp_mod.VOICEPRINTS_FILE
        self._orig_clips_root = vp_mod.CLIPS_ROOT
        vp_mod.VOICEPRINTS_FILE = Path(self._tmp.name) / "voiceprints.json"
        vp_mod.CLIPS_ROOT = Path(self._tmp.name) / "clips"
        vp_mod._SESSION_VISITORS.clear()

    def tearDown(self) -> None:
        vp_mod.VOICEPRINTS_FILE = self._orig_vp_file
        vp_mod.CLIPS_ROOT = self._orig_clips_root
        vp_mod._SESSION_VISITORS.clear()
        self._tmp.cleanup()

    def test_3_layer_speaker_id_and_lgpd_consent(self) -> None:
        voice_a = _synth_voice_wav(4.0, [(125.0, 0.55), (250.0, 0.30), (500.0, 0.15)])
        voice_a_test = _synth_voice_wav(3.0, [(127.0, 0.52), (254.0, 0.32), (508.0, 0.14)])
        voice_b = _synth_voice_wav(4.0, [(290.0, 0.25), (1450.0, 0.45), (3200.0, 0.30)])
        voice_b_test = _synth_voice_wav(3.0, [(295.0, 0.24), (1480.0, 0.44), (3220.0, 0.29)])

        # Sem consentimento LGPD deve bloquear
        with self.assertRaises(ValueError):
            vp_mod.enroll_voiceprint(name="Carlos", wav_bytes=voice_a, consent_given=False)

        # Com consentimento LGPD cadastra localmente
        profile = vp_mod.enroll_voiceprint(name="Carlos", role="Diretoria", wav_bytes=voice_a, consent_given=True)
        self.assertEqual(profile["name"], "Carlos")
        self.assertTrue(profile["consent_given"])

        # Camada 1: canal Mic -> usuário dono do PC
        m1 = vp_mod.identify_speaker_3_layers(wav_bytes=voice_b, channel="mic", meeting_id="m_test", user_name="Rafael")
        self.assertEqual(m1["speaker"], "Rafael")
        self.assertEqual(m1["match_layer"], "channel_mic")
        self.assertFalse(m1["save_clip"])

        # Camada 2: canal PC com voz de Carlos -> reconhece Carlos localmente
        m2 = vp_mod.identify_speaker_3_layers(wav_bytes=voice_a_test, channel="system", meeting_id="m_test")
        self.assertEqual(m2["speaker"], "Carlos")
        self.assertEqual(m2["match_layer"], "voiceprint_local")
        self.assertFalse(m2["save_clip"])

        # Camada 3: canal PC com voz desconhecida -> Visitante 1 + clipe 3s, e agrupa nova fala no mesmo Visitante 1
        m3 = vp_mod.identify_speaker_3_layers(wav_bytes=voice_b, channel="system", meeting_id="m_test")
        self.assertEqual(m3["speaker"], "Visitante 1")
        self.assertTrue(m3["save_clip"])

        m4 = vp_mod.identify_speaker_3_layers(wav_bytes=voice_b_test, channel="system", meeting_id="m_test")
        self.assertEqual(m4["speaker"], "Visitante 1")
        self.assertEqual(m4["match_layer"], "visitor_cluster")

    def test_clip_3s_extraction_and_fastapi_routes(self) -> None:
        long_wav = _synth_voice_wav(7.0, [(220.0, 0.5), (880.0, 0.3)])
        clip_bytes = vp_mod.extract_3s_clip_wav(long_wav, clip_seconds=3.0)
        with wave.open(io.BytesIO(clip_bytes), "rb") as wf:
            self.assertAlmostEqual(wf.getnframes() / wf.getframerate(), 3.0, delta=0.1)

        fname = vp_mod.save_segment_clip_wav("m_clip_test", "seg1234", long_wav)
        self.assertTrue(fname.startswith("clip_seg1234"))

        client = TestClient(app_module.app)

        # Clipe válido retorna 200 audio/wav
        r_clip = client.get(f"/api/meetings/m_clip_test/clips/{fname}")
        self.assertEqual(r_clip.status_code, 200)
        self.assertIn("audio/wav", r_clip.headers.get("content-type", ""))

        # Path traversal bloqueado
        r_bad = client.get("/api/meetings/m_clip_test/clips/..secret.wav")
        self.assertEqual(r_bad.status_code, 404)

        # Cadastro + listagem + remoção LGPD via API
        r_no_consent = client.post(
            "/api/voiceprints/enroll",
            data={"name": "Ana", "role": "Qualidade", "consent_given": "false"},
            files={"file": ("vp.wav", long_wav, "audio/wav")},
        )
        self.assertEqual(r_no_consent.status_code, 400)

        r_ok = client.post(
            "/api/voiceprints/enroll",
            data={"name": "Ana", "role": "Qualidade", "consent_given": "true"},
            files={"file": ("vp.wav", long_wav, "audio/wav")},
        )
        self.assertEqual(r_ok.status_code, 200)
        vp_id = r_ok.json()["voiceprint"]["id"]

        r_list = client.get("/api/voiceprints")
        self.assertEqual(r_list.status_code, 200)
        self.assertEqual(len(r_list.json()["voiceprints"]), 1)
        self.assertNotIn("embedding", r_list.json()["voiceprints"][0])

        r_del = client.delete(f"/api/voiceprints/{vp_id}")
        self.assertEqual(r_del.status_code, 200)
        self.assertEqual(len(client.get("/api/voiceprints").json()["voiceprints"]), 0)

    def test_format_transcript_text_uses_mmss_offsets(self) -> None:
        meeting = {
            "transcript": [
                {"time": "14:01:14", "offset_mmss": "01:14", "speaker": "Rafael", "text": "Aprovado o piloto."},
                {"time": "14:02:00", "speaker": "Visitante 1", "text": "Combinado para sexta."},
            ]
        }
        txt = format_transcript_text(meeting)
        self.assertIn("[01:14] Rafael: Aprovado o piloto.", txt)
        self.assertIn("[14:02:00] Visitante 1: Combinado para sexta.", txt)


if __name__ == "__main__":
    unittest.main()
