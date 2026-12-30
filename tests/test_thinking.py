"""Etapa 6: parceira para pensar. Também confere a tela Hoje (ids usados pelo JavaScript)."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient

import app as app_module
from fake_ai import FakeAI, IsolatedDataTest

ROOT = Path(__file__).resolve().parent.parent


class TestThinking(IsolatedDataTest):
    def setUp(self) -> None:
        super().setUp()
        self.client = TestClient(app_module.app)

    def say(self, message, mode, reply="Certo?"):
        ai = self.use_ai("services.thinking", FakeAI(text_replies=[reply]))
        return self.client.post("/api/aura/interact", json={"message": message, "mode": mode}), ai

    def test_thread_then_plan(self) -> None:
        r, ai = self.say("Quero vender manutenção por assinatura. Fale com a@b.com", "think", "Quem paga a peça?")
        self.assertIn("MODO PENSAR JUNTO", ai.systems[0])
        self.assertNotIn("a@b.com", ai.prompts[0])
        _, ai = self.say("O cliente paga", "think")
        self.assertIn("AURA: Quem paga a peça?", ai.prompts[0])
        r, ai = self.say("", "think_close", "**A ideia em uma frase**")
        self.assertIn("PLANO FINAL", ai.prompts[0])
        self.assertEqual([h.get("mode") for h in r.json()["history"]], ["think"] * 4 + ["plan"])
        self.assertEqual(r.json()["cards"][0]["cta_target"], "**A ideia em uma frase**")
        # Depois do plano, uma nova ideia começa do zero
        _, ai = self.say("Outra ideia", "think")
        self.assertNotIn("assinatura", ai.prompts[0])

    def test_nothing_to_close(self) -> None:
        r, _ = self.say("", "think_close")
        self.assertEqual(r.status_code, 400)

    def test_failure_keeps_history_clean(self) -> None:
        self.use_ai("services.thinking", FakeAI(error=RuntimeError("sem cota")))
        r = self.client.post("/api/aura/interact", json={"message": "x", "mode": "think"})
        self.assertEqual(r.status_code, 500)
        self.assertEqual(self.client.get("/api/aura/home").json()["history"], [])


class TestScreenWiring(unittest.TestCase):
    def test_every_required_id_exists_once(self) -> None:
        html = (ROOT / "static/index.html").read_text(encoding="utf-8")
        ids = re.findall(r'\bid="([^"]+)"', html)
        self.assertEqual({i for i in ids if ids.count(i) > 1}, set())
        for name in ("app.js", "aura_plus.js"):
            js = (ROOT / "static" / name).read_text(encoding="utf-8")
            made = set(re.findall(r'\bid="([\w-]+)"', js)) | set(re.findall(r'\.id = "([\w-]+)"', js))
            # Uso direto ($("x").algo, sem "?.") quebra a tela inteira se o elemento não existir
            needed = set(re.findall(r'\$\("([\w-]+)"\)\.', js))
            self.assertEqual(needed - set(ids) - made, set(), name)


if __name__ == "__main__":
    unittest.main()
