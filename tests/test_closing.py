"""Etapa 1: datas faladas, fechamento da reunião, agenda e Radar."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient

import app as app_module
import storage
from fake_ai import FakeAI, IsolatedDataTest
from services import preferences as prefs_mod, vaults
from services.closing import replace_plan_section
from services.dates_pt import parse_date_pt, parse_time_pt
from services.radar import get_radar_snapshot, toggle_radar_item

WED = date(2026, 12, 30)  # quarta-feira

REPLY = {
    "decisions": [{"title": "Piloto aprovado", "status": "aprovada"}],
    "tasks": [
        {"task": "Enviar o orçamento", "owner": "João", "deadline": "até sexta", "priority": "alta", "evidence": "eu envio até sexta"},
        {"task": "Revisar o POP", "owner": "Rafael", "deadline": "05/01", "priority": "media", "evidence": "reviso"},
        {"task": "Ver a sala", "owner": "", "deadline": "", "priority": "baixa", "evidence": "alguém vê"},
    ],
    "events": [{"title": "Próxima reunião", "when": "terça às 10h", "participants": "João"}],
}


class TestDates(unittest.TestCase):
    def test_spoken_dates(self) -> None:
        cases = {
            "até sexta": "2027-01-01", "sexta-feira": "2027-01-01", "amanhã": "2026-12-31", "hoje": "2026-12-30",
            "depois de amanhã": "2027-01-01", "terça às 10h": "2027-01-05", "quarta": "2027-01-06",
            "05/01": "2027-01-05", "28/12": "2026-12-28", "15/03/27": "2027-03-15", "2027-01-05": "2027-01-05",
            "semana que vem": "2027-01-08", "segunda da semana que vem": "2027-01-04", "fim do mês": "2026-12-31",
            "em 10 dias": "2027-01-09", "daqui a duas semanas": "2027-01-13", "em um mês": "2027-01-30",
            "dia 15": "2027-01-15", "terça, dia 12": "2027-01-12", "dia 5 do mês que vem": "2027-01-05",
            "10 de janeiro": "2027-01-10", "essa semana": "2027-01-01", "mês que vem": "2027-01-31",
            "31/02": "", "o quanto antes": "", "a definir": "", "": "",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_date_pt(raw, WED), expected)

    def test_spoken_times(self) -> None:
        cases = {
            "terça às 10h": "10:00", "14:30": "14:30", "10h30": "10:30", "às 3 da tarde": "15:00", "3 da tarde": "15:00",
            "meio-dia": "12:00", "às 9": "09:00", "terça às dez": "10:00", "às duas e meia da tarde": "14:30",
            "nove horas": "09:00", "às oito da noite": "20:00", "daqui a dez dias": "", "em duas semanas": "", "sexta": "", "05/01": "", "25:00": "", "10 homens": "",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_time_pt(raw), expected)


class TestClosing(IsolatedDataTest):
    def setUp(self) -> None:
        super().setUp()
        p = prefs_mod.load_preferences()
        p.identity.user_name = "Rafael Pflug"
        prefs_mod.save_preferences(p, sync_config=False)
        self.client = TestClient(app_module.app)
        self.meeting = self.make_meeting([("João", "Eu envio o orçamento até sexta")])
        self.url = f"/api/meetings/{self.meeting['id']}/closing"

    def _propose(self, reply=REPLY):
        self.use_ai("services.closing", FakeAI(json_replies=[reply]))
        r = self.client.post(self.url)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _confirm(self, body):
        r = self.client.post(f"{self.url}/confirm", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_proposal_changes_nothing_until_confirmed(self) -> None:
        p = self._propose()
        self.assertEqual([t["date"] for t in p["tasks"]], ["2027-01-01", "2027-01-05", ""])
        self.assertEqual([t["to_agenda"] for t in p["tasks"]], [False, True, False])
        self.assertEqual((p["events"][0]["date"], p["events"][0]["time"]), ("2027-01-05", "10:00"))
        self.assertEqual(storage.list_agenda(), [])
        self.assertNotIn("closing", storage.load_meeting(self.meeting["id"]))

    def test_confirm_feeds_agenda_radar_and_messages_once(self) -> None:
        p = self._propose()
        res = self._confirm(p)
        self._confirm(res["closing"])  # confirmar de novo não duplica
        agenda = storage.list_agenda()
        self.assertEqual(sorted(a["title"] for a in agenda), ["Próxima reunião", "Revisar o POP"])
        radar = get_radar_snapshot()
        self.assertEqual(sorted(i["title"] for i in radar["items"]), ["Enviar o orçamento", "Revisar o POP", "Ver a sala"])
        self.assertEqual([m["owner"] for m in res["messages"]], ["João"])
        self.assertIn("01/01", res["messages"][0]["text"])

    def test_done_is_shared_between_agenda_and_radar(self) -> None:
        self._confirm(self._propose())
        item = next(i for i in get_radar_snapshot()["items"] if i["title"] == "Revisar o POP")
        toggle_radar_item(item["id"], True)
        ag = next(a for a in storage.list_agenda() if a["title"] == "Revisar o POP")
        self.assertTrue(ag["done"])
        storage.update_agenda_item(ag["id"], {"done": False, "date": "2027-02-10"})
        item = next(i for i in get_radar_snapshot()["items"] if i["title"] == "Revisar o POP")
        self.assertFalse(item["done"])
        self.assertEqual(item["deadline_iso"], "2027-02-10")
        reopened = self.client.post(self.url).json()
        self.assertEqual(next(t for t in reopened["tasks"] if t["task"] == "Revisar o POP")["date"], "2027-02-10")

    def test_unchecked_rows_are_dropped_and_event_needs_date(self) -> None:
        p = self._propose()
        p["events"][0]["date"] = ""
        self.assertEqual(self.client.post(f"{self.url}/confirm", json=p).status_code, 400)
        self.assertEqual(storage.list_agenda(), [])
        p["events"][0]["include"] = False
        for t in p["tasks"]:
            t["include"] = t["task"] == "Ver a sala"
        self._confirm(p)
        self.assertEqual(storage.list_agenda(), [])
        self.assertEqual([i["title"] for i in get_radar_snapshot()["items"]], ["Ver a sala"])

    def test_minutes_redone_keep_what_was_checked(self) -> None:
        self._confirm(self._propose())
        self.assertFalse(storage.list_meetings()[0]["has_minutes"])  # confirmar tarefas não é ter ata
        self.use_ai("services.copilot_engine", FakeAI(text_replies=["# Ata\n## Resumo Executivo\nOk\n## Plano de Ação\n| errado |"]))
        minutes = self.client.post(f"/api/meetings/{self.meeting['id']}/minutes").json()
        self.assertIn("| Enviar o orçamento | João | 01/01 | alta |", minutes["markdown"])
        self.assertNotIn("errado", minutes["markdown"])
        self.assertEqual(len(minutes["action_items"]), 3)

    def test_without_ai_uses_live_analysis(self) -> None:
        m = self.make_meeting([("A", "oi")], live_analysis={"action_items": [{"task": "Ligar", "owner": "", "deadline": "amanhã"}]})
        self.use_ai("services.closing", FakeAI(error=RuntimeError("fora do ar")))
        p = self.client.post(f"/api/meetings/{m['id']}/closing").json()
        self.assertEqual((p["source"], p["tasks"][0]["date"]), ("live_analysis", "2026-12-31"))
        self.assertEqual(self.client.post(self.url).status_code, 500)

    def test_encrypted_vault_never_leaks_to_agenda(self) -> None:
        vault = vaults.create_vault("Diretoria", encrypted=True, password="senha-teste-123")
        vaults.unlock_vault(vault["id"], "senha-teste-123")
        self.addCleanup(vaults.lock_all_vaults)
        m = storage.create_meeting(title="Fusão secreta", vault_id=vault["id"])
        m["transcript"] = [{"id": "1", "speaker": "A", "text": "segredo"}]
        storage.save_meeting(m)
        self.use_ai("services.closing", FakeAI(json_replies=[REPLY]))
        url = f"/api/meetings/{m['id']}/closing"
        p = self.client.post(url).json()
        for t in p["tasks"]:
            t["to_agenda"] = bool(t["date"])
        self.assertEqual(self.client.post(f"{url}/confirm", json=p).status_code, 200)
        raw = (self.data / "agenda.json").read_text(encoding="utf-8")
        for secret in ("Fusão", "orçamento", "POP", "João"):
            self.assertNotIn(secret, raw)
        self.assertTrue(all(a["discreet"] for a in storage.list_agenda()))

    def test_plan_section_replacement_keeps_the_rest(self) -> None:
        md = "# Ata\n## Plano de Ação\n| velho |\n## Anexos\ntexto"
        out = replace_plan_section(md, [])
        self.assertIn("## Anexos\ntexto", out)
        self.assertNotIn("velho", out)


if __name__ == "__main__":
    unittest.main()
