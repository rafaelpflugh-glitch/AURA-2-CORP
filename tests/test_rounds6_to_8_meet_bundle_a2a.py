"""Testes automatizados das Fases 6, 7 e 8: AURA Meet (Speaker Lock 150ms), MeetingBundle + Para Mim e A2A Free/Busy Cego."""

from __future__ import annotations

import json
import unittest
from datetime import date, timedelta

from fastapi.testclient import TestClient

import app as app_module
from services.a2a_protocol import export_blind_free_busy, negotiate_common_slots
from services.mesh_rooms import SpeakerLockArbitrator, build_meeting_bundle, clear_all_meet_rooms


class TestRounds6To8MeetBundleA2A(unittest.TestCase):
    def tearDown(self) -> None:
        clear_all_meet_rooms()

    def test_phase6_speaker_lock_delta_db_150ms(self) -> None:
        arb = SpeakerLockArbitrator(window_ms=150.0, delta_db=4.0, silence_floor_db=-45.0, expire_ms=900.0)

        # Peer A fala a -20 dB -> assume o lock
        s1 = arb.update_level("peer_a", -20.0, now_ms=1000.0)
        self.assertEqual(s1["holder_peer_id"], "peer_a")

        # Peer B capta eco a -22 dB (50 ms depois) -> Peer A mantém o lock
        s2 = arb.update_level("peer_b", -22.0, now_ms=1050.0)
        self.assertEqual(s2["holder_peer_id"], "peer_a")
        self.assertFalse(arb.can_peer_speak("peer_b", now_ms=1060.0))
        self.assertTrue(arb.can_peer_speak("peer_a", now_ms=1060.0))

        # Peer B fala muito mais perto do seu microfone (-14 dB >= -20 + 4 dB) -> toma o lock
        s3 = arb.update_level("peer_b", -14.0, now_ms=1100.0)
        self.assertEqual(s3["holder_peer_id"], "peer_b")
        self.assertTrue(arb.can_peer_speak("peer_b", now_ms=1110.0))

    def test_phase6_and_7_meet_room_bundle_and_private_for_me(self) -> None:
        client = TestClient(app_module.app)
        created = client.post("/api/meetings", json={"title": "Reunião AURA Meet Teste"}).json()
        mid = created["id"]
        imported_id = None
        try:
            # Cria sala AURA Meet
            r_room = client.post("/api/meet/rooms", json={"meeting_id": mid, "host_name": "Rafael"})
            self.assertEqual(r_room.status_code, 200)
            room_data = r_room.json()
            code = room_data["room"]["code"]
            host_id = room_data["host_peer"]["peer_id"]
            self.assertIn("<svg", room_data["qr_svg"])

            # Colega entra na sala
            r_join = client.post(f"/api/meet/rooms/{code}/join", json={"name": "Marina", "role": "TI", "device": "Celular"})
            self.assertEqual(r_join.status_code, 200)
            marina_id = r_join.json()["peer"]["peer_id"]

            # Arbitragem de áudio: Rafael assume o lock
            r_lvl = client.post(f"/api/meet/rooms/{code}/audio-level", json={"peer_id": host_id, "rms_db": -18.0})
            self.assertTrue(r_lvl.json()["has_lock"])

            # Marina tenta falar sem lock -> bloqueada para evitar duplicação
            r_blk = client.post(f"/api/meet/rooms/{code}/speak", json={"peer_id": marina_id, "text": "Eco duplicado"})
            self.assertFalse(r_blk.json()["accepted"])

            # Rafael fala com lock -> aceito e gravado na reunião
            r_ok = client.post(f"/api/meet/rooms/{code}/speak", json={"peer_id": host_id, "text": "Vamos aprovar o piloto IoT até sexta."})
            self.assertTrue(r_ok.json()["accepted"])
            self.assertEqual(r_ok.json()["segment"]["speaker"], "Rafael")

            # Fase 7: Gera visão privada "Para Mim" (funciona mesmo offline com fallback determinístico)
            r_fm = client.post(f"/api/meetings/{mid}/for-me", json={"user_name": "Rafael"})
            self.assertEqual(r_fm.status_code, 200)
            self.assertTrue(r_fm.json().get("private"))

            # Fecha sala e gera MeetingBundle — garante que private_for_me NÃO vaza no bundle!
            r_close = client.post(f"/api/meet/rooms/{code}/close")
            self.assertEqual(r_close.status_code, 200)
            bundle = r_close.json()["bundle"]
            self.assertEqual(bundle["protocol"], "aura-meeting-bundle-v1")
            self.assertNotIn("private_for_me", bundle)
            self.assertNotIn("chat_history", bundle)
            self.assertEqual(len(bundle["transcript"]), 1)

            # Importa o MeetingBundle como nova reunião
            r_imp = client.post("/api/meetings/import-bundle", json=bundle)
            self.assertEqual(r_imp.status_code, 200)
            imported_id = r_imp.json()["meeting"]["id"]
            self.assertEqual(len(r_imp.json()["meeting"]["transcript"]), 1)
        finally:
            client.delete(f"/api/meetings/{mid}")
            if imported_id:
                client.delete(f"/api/meetings/{imported_id}")

    def test_phase8_a2a_blind_free_busy_privacy_and_negotiation(self) -> None:
        # Encontra próxima segunda-feira para garantir dia útil determinístico
        d = date.today()
        while d.weekday() != 0:
            d += timedelta(days=1)
        mon = d.isoformat()

        secret_title = "CONFIDENCIAL_SALARIO_DIRETORIA_999"
        local_agenda = [
            {"id": "1", "title": secret_title, "date": mon, "time": "10:00", "notes": "Assunto ultra sigiloso", "done": False},
            {"id": "2", "title": "Concluido", "date": mon, "time": "14:00", "done": True},
        ]

        local_fb = export_blind_free_busy(local_agenda, owner_label="Rafael", start_date=mon, days=1)
        raw_json = json.dumps(local_fb, ensure_ascii=False)
        # Privacidade absoluta: nenhum título ou nota vaza!
        self.assertNotIn(secret_title, raw_json)
        self.assertNotIn("sigiloso", raw_json)
        self.assertEqual(len(local_fb["busy_blocks"]), 1)
        self.assertEqual(local_fb["busy_blocks"][0]["start"], "10:00")
        self.assertEqual(local_fb["busy_blocks"][0]["end"], "11:00")

        peer_fb = {
            "protocol": "aura-a2a-freebusy-v1",
            "owner_label": "Marina",
            "range": {"start_date": mon, "end_date": mon, "days": 1},
            "busy_blocks": [
                {"date": mon, "start": "09:00", "end": "10:00", "status": "busy"},
                {"date": mon, "start": "11:00", "end": "12:00", "status": "busy"},
            ],
        }

        neg = negotiate_common_slots(local_fb, [peer_fb], duration_minutes=60, work_start="09:00", work_end="18:00")
        slots = neg["common_slots"]
        self.assertGreater(len(slots), 0)
        # 09-10 (Marina), 10-11 (Rafael) e 11-12 (Marina) ocupados -> primeiro horário livre comum é 12:00-13:00!
        self.assertEqual(slots[0]["date"], mon)
        self.assertEqual(slots[0]["start"], "12:00")
        self.assertEqual(slots[0]["end"], "13:00")

        # Smoke test nas rotas FastAPI A2A
        client = TestClient(app_module.app)
        r_fb = client.get("/api/a2a/free-busy?days=3")
        self.assertEqual(r_fb.status_code, 200)
        self.assertEqual(r_fb.json()["protocol"], "aura-a2a-freebusy-v1")

        r_neg = client.post("/api/a2a/negotiate", json={"peer_bundles": [peer_fb], "duration_minutes": 60, "days": 5})
        self.assertEqual(r_neg.status_code, 200)
        self.assertIn("common_slots", r_neg.json())


if __name__ == "__main__":
    unittest.main()
