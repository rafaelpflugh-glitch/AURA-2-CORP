"""Etapa 4: memória com fonte, remarcar pela conversa e sigilo dos cofres."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient

import app as app_module
import storage
from fake_ai import FakeAI, IsolatedDataTest
from services import aura_home, memory, vaults
from services.live_voice_assistant import GeminiLiveVoiceAssistant, _build_system_instruction
from config import load_config

DAY = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")
NEW_DAY = (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%d")


def actions(*items, say="Certo.") -> str:
    return f"{say}\n```aura-actions\n{json.dumps(list(items), ensure_ascii=False)}\n```"


class TestMemory(IsolatedDataTest):
    def setUp(self) -> None:
        super().setUp()
        aura_home._private_chats.clear()
        self.client = TestClient(app_module.app)
        self.manuals = self.make_meeting(
            [("Alex", "Os manuais ficam na pasta 05"), ("Rafa", "Fechado, eu organizo por modelo")], title="Organização dos manuais",
        )
        self.make_meeting([("Bia", "O almoço da equipe é na sexta")], title="Confraternização")

    def say(self, text: str, reply: str, vault: str = "geral") -> tuple[dict, FakeAI]:
        ai = self.use_ai("services.aura_home", FakeAI(text_replies=[reply]))
        r = self.client.post("/api/aura/interact", json={"message": text, "vault_id": vault})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json(), ai

    def test_answer_carries_source_and_date(self) -> None:
        res, ai = self.say("O que combinamos com o Alex sobre os manuais?", "Ficam na pasta 05 [R1].")
        self.assertIn('[R1] "Organização dos manuais"', ai.prompts[0])
        self.assertNotIn("almoço", ai.prompts[0].split("TRECHOS DAS")[1])
        self.assertIn(f"(Organização dos manuais, {datetime.now():%d/%m/%Y})", res["answer"])
        self.assertEqual([c["cta_target"] for c in res["cards"]], [self.manuals["id"]])

    def test_follow_up_keeps_subject(self) -> None:
        self.say("O que combinamos sobre os manuais?", "Pasta 05 [R1].")
        _, ai = self.say("e quem faz?", "O Rafa [R1].")
        self.assertIn("eu organizo por modelo", ai.prompts[0])

    def test_invented_source_is_removed(self) -> None:
        res, _ = self.say("E sobre foguetes?", "Não encontrei [R9].")
        self.assertEqual((res["answer"].replace(" .", "."), res["cards"]), ("Não encontrei.", []))

    def test_local_meeting_never_reaches_cloud(self) -> None:
        m = self.make_meeting([("Ana", "salário secreto do projeto Vega")], title="Sigilo Vega", local_only=True,
                              final_minutes={"markdown": "x", "action_items": [{"id": "t", "task": "Rever salário Vega", "owner": "Ana"}]})
        _, ai = self.say("O que falamos do Vega e do salário?", "Nada.")
        context = ai.prompts[0].split("MENSAGEM DO USUÁRIO")[0]
        for secret in ("Sigilo Vega", "secreto", "Rever salário"):
            self.assertNotIn(secret, context)
        self.assertNotIn("Vega", _build_system_instruction(load_config(), "geral", m["id"]))

    def test_reschedule_changes_the_same_item(self) -> None:
        item = storage.create_agenda_item("Visita na Randon", DAY, "10:00")
        res, ai = self.say("passa a visita pra outro dia", actions({"action": "update_agenda", "ref": "A1", "date": NEW_DAY, "time": ""}))
        self.assertIn("[A1] reuniao", ai.prompts[0])
        now = storage.list_agenda()
        self.assertEqual([(a["id"], a["date"], a["time"]) for a in now], [(item["id"], NEW_DAY, "10:00")])
        self.assertIn("Remarcado", res["cards"][0]["title"])

    def test_ambiguous_or_invalid_changes_nothing(self) -> None:
        for h in ("09:00", "15:00"):
            storage.create_agenda_item(f"Reunião Sicredi {h}", DAY, h)
        before = storage.list_agenda()
        for act in ({"title_query": "sicredi", "date": NEW_DAY}, {"ref": "A1", "date": "terça"}, {"ref": "A1", "time": "27:00"}, {"ref": "A9", "date": NEW_DAY}):
            res, _ = self.say("muda a do Sicredi", actions({"action": "update_agenda", **act}))
            self.assertEqual(res["cards"][0]["kind"], "warning")
        self.assertEqual(storage.list_agenda(), before)

    def test_cancel_can_be_undone(self) -> None:
        storage.create_agenda_item("Dentista", DAY, "08:00", kind="lembrete")
        res, _ = self.say("cancela o dentista", actions({"action": "cancel_agenda", "ref": "A1"}))
        self.assertEqual(storage.list_agenda(), [])
        self.assertEqual(self.client.post("/api/agenda", json=res["cards"][0]["cta_target"]).status_code, 200)
        self.assertEqual(storage.list_agenda()[0]["title"], "Dentista")

    def test_remember_use_and_forget(self) -> None:
        self.say("lembra que o Alex prefere manhã", actions({"action": "remember", "text": "Alex prefere manhã."}))
        _, ai = self.say("quando falo com o Alex?", "De manhã.")
        self.assertIn("[M1] Alex prefere manhã.", ai.prompts[0])
        self.say("esquece isso", actions({"action": "forget", "ref": "M1"}))
        self.assertEqual(self.client.get("/api/memory").json()["facts"], [])
        fid = self.client.post("/api/memory", json={"text": "Oi"}).json()["id"]
        self.assertEqual([self.client.delete(f"/api/memory/{fid}").status_code for _ in range(2)], [200, 404])

    def test_encrypted_vault_leaves_no_trace_on_disk(self) -> None:
        v = vaults.create_vault("Diretoria", encrypted=True, password="senha-teste-123")
        vaults.unlock_vault(v["id"], "senha-teste-123")
        res, _ = self.say("lembra que a fusão XPTO é em maio", actions({"action": "remember", "text": "Fusão XPTO em maio"}, say="Fusão XPTO anotada."), v["id"])
        self.assertEqual(res["cards"][0]["kind"], "warning")
        self.assertEqual(len(res["history"]), 2)
        disk = "".join(p.read_text(encoding="utf-8", errors="ignore") for p in self.data.rglob("*") if p.is_file())
        self.assertNotIn("XPTO", disk)
        vaults.lock_all_vaults()
        self.assertEqual(aura_home._load_home_chat(v["id"]), [])

    def test_failures_are_told(self) -> None:
        res, _ = self.say("gera a ata", actions({"action": "generate_minutes", "meeting_id": "nao_existe"}, say=""))
        self.assertEqual(res["cards"][0]["kind"], "warning")
        self.assertEqual(res["answer"], "Não consegui concluir.")
        res, _ = self.say("agenda aí", "Ok\n```aura-actions\n[{quebrado\n```")
        self.assertEqual(res["cards"][0]["title"], "Não executei o pedido")

    def test_shield_covers_context(self) -> None:
        storage.create_agenda_item("Ligar 54 99999-1234", DAY)
        _, ai = self.say("meu dia?", "Ok")
        self.assertNotIn("99999-1234", ai.prompts[0])

    def test_voice_has_the_same_tools(self) -> None:
        async def noop(*_):
            return None
        v = GeminiLiveVoiceAssistant(load_config(), on_audio=noop, on_event=noop)
        storage.create_agenda_item("Visita na Randon", DAY, "10:00")
        self.assertTrue(v._execute_tool("update_agenda_item", {"title_query": "randon", "date": NEW_DAY})[0]["ok"])
        self.assertEqual(storage.list_agenda()[0]["date"], NEW_DAY)
        self.assertFalse(v._execute_tool("update_agenda_item", {"title_query": "x", "date": NEW_DAY})[0]["ok"])
        self.assertEqual(v._execute_tool("search_meeting_memory", {"query": "manuais"})[0]["results"][0]["title"], "Organização dos manuais")
        self.assertTrue(v._execute_tool("remember_fact", {"text": "Gosta de café"})[0]["ok"])
        self.assertIn("Gosta de café", _build_system_instruction(load_config(), "geral", ""))


if __name__ == "__main__":
    unittest.main()
