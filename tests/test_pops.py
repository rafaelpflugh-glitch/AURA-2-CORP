"""Etapa 2: entrevista que vira POP."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient

import app as app_module
from fake_ai import FakeAI, IsolatedDataTest
from services import pops
from services.pops import _clean_steps, build_mermaid

DOC = {
    "title": "Troca de fusor", "objective": "Evitar retrabalho", "scope": "Bancada", "trigger": "Erro de fusor",
    "materials": ["Chave"], "cautions": ["Está quente"], "done_when": "Teste limpo", "open_points": ["Quem autoriza?"],
    "steps": [
        {"id": "tem", "text": 'Tem "fusor" [novo]?', "owner": "Técnico", "detail": "", "is_decision": True, "yes_goto": "trocar", "no_goto": "Pedir"},
        {"id": "trocar", "text": "Trocar", "owner": "Técnico", "detail": "", "ends": True},
        {"id": "pedir", "text": "Pedir ao estoque", "owner": "Estoque", "detail": "", "next": "tem"},
    ],
}


class TestPops(IsolatedDataTest):
    def setUp(self) -> None:
        super().setUp()
        self.client = TestClient(app_module.app)
        self.pop = self.client.post("/api/pops", json={"title": "Troca de fusor", "person": "Marina"}).json()
        self.url = f"/api/pops/{self.pop['id']}"

    def test_interview_then_document(self) -> None:
        ai = self.use_ai("services.pops", FakeAI(json_replies=[
            {"next_question": "E se não tem peça?", "covered": ["passos"], "enough": False},
            {"next_question": "", "covered": ["passos", "exceção"], "enough": True},
            DOC,
        ]))
        p = self.client.post(f"{self.url}/answer", json={"answer": "Eu troco o fusor. CPF 123.456.789-09"}).json()
        self.assertEqual(p["turns"][-1]["question"], "E se não tem peça?")
        self.assertNotIn("123.456.789-09", ai.prompts[0])
        p = self.client.post(f"{self.url}/answer", json={"answer": "Peço ao estoque"}).json()
        self.assertTrue(p["enough"])
        p = self.client.post(f"{self.url}/generate").json()
        self.assertEqual(p["status"], "ready")
        self.assertIn("Sim: passo 2. Não: passo 3.", p["markdown"])
        self.assertIn("Vá para o passo 1.", p["markdown"])
        self.assertIn("## Falta confirmar\n- Quem autoriza?", p["markdown"])
        self.assertEqual(self.client.get("/api/pops").json()["pops"][0]["status"], "ready")

    def test_answer_survives_ai_failure(self) -> None:
        self.use_ai("services.pops", FakeAI(error=RuntimeError("sem cota")))
        r = self.client.post(f"{self.url}/answer", json={"answer": "Relato importante"})
        self.assertEqual(r.status_code, 500)
        self.assertEqual(self.client.get(self.url).json()["turns"][0]["answer"], "Relato importante")

    def test_interview_has_an_end(self) -> None:
        self.use_ai("services.pops", FakeAI(json_replies=[{"next_question": f"P{i}?", "covered": [], "enough": False} for i in range(20)]))
        for _ in range(pops.MAX_QUESTIONS):
            p = self.client.post(f"{self.url}/answer", json={"answer": "x"}).json()
        self.assertEqual(len(p["turns"]), pops.MAX_QUESTIONS)
        self.assertTrue(p["enough"])

    def test_wrong_arrows_are_retried_then_flagged(self) -> None:
        broken = {**DOC, "steps": [*DOC["steps"][:2], {"id": "solto", "text": "Solto", "owner": "", "detail": ""}]}
        for replies, warned in (([broken, DOC], False), ([broken, broken], True)):
            ai = self.use_ai("services.pops", FakeAI(json_replies=[{"next_question": "", "covered": [], "enough": True}, *replies]))
            self.client.post(f"{self.url}/answer", json={"answer": "Relato"})
            p = self.client.post(f"{self.url}/generate").json()
            self.assertIn("não existe", ai.prompts[-1])
            self.assertEqual("Conferir a ordem dos passos" in p["markdown"], warned)

    def test_edit_delete_and_bad_ids(self) -> None:
        self.assertEqual(self.client.post(f"{self.url}/generate").status_code, 400)
        self.assertTrue(self.client.patch(self.url, json={"markdown": "# Meu"}).json()["edited"])
        self.assertEqual(self.client.delete(self.url).status_code, 200)
        for bad in (self.url, "/api/pops/..%5Cagenda", "/api/pops/pop_xyz"):
            self.assertEqual(self.client.get(bad).status_code, 404)
        self.assertEqual(self.client.post("/api/pops", json={"title": "  "}).status_code, 400)


class TestFlowchart(unittest.TestCase):
    def test_paths_and_safe_labels(self) -> None:
        code = build_mermaid(_clean_steps(DOC["steps"])[0])
        self.assertIn('S1{"1. Tem fusor novo ?"}', code)
        for arrow in ("S1 -->|Sim| S2", "S1 -->|Não| S3", "S2 --> F", "S3 --> S1"):
            self.assertIn(arrow, code)

    def test_broken_paths_are_found(self) -> None:
        steps, problems = _clean_steps([
            {"id": "a", "text": "A?", "is_decision": True, "yes_goto": "nada", "no_goto": "b"},
            {"id": "b", "text": "B", "next": "d"},
            {"id": "c", "text": "C"},
            {"id": "d", "text": "D"},
        ])
        self.assertEqual([(s["is_decision"], s["next"]) for s in steps], [(False, 2), (False, 4), (False, 4), (False, None)])
        self.assertTrue(any("não existe" in p for p in problems))
        self.assertIn('nenhum caminho chega em "C"', problems)
        self.assertEqual(_clean_steps(DOC["steps"])[1], [])
        self.assertIn("nenhum caminho chega ao fim", _clean_steps([{"id": "a", "text": "A", "next": "a"}])[1])


if __name__ == "__main__":
    unittest.main()
