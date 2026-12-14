"""Testes automatizados da Rodada 1 — Preferências ('Minha AURA') e Roteador de IA em 4 Slots."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config as cfg_mod
from providers.base import AIProvider
from providers.router import RoutedAIProvider
import services.preferences as pref_mod


class _DummyProvider(AIProvider):
    def __init__(self, name: str, *, fail_with: Exception | None = None, reply: str = "OK") -> None:
        self.name = name
        self._fail_with = fail_with
        self._reply = reply

    async def generate_text(self, prompt: str, system_instruction: str, *, deep: bool = False) -> str:
        if self._fail_with:
            raise self._fail_with
        return f"{self.name}:{self._reply}"

    async def generate_json(
        self, prompt: str, system_instruction: str, schema: dict, *, deep: bool = False
    ) -> dict:
        if self._fail_with:
            raise self._fail_with
        return {"provider": self.name, "deep": deep}


class TestRound1PreferencesAndRouter(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._tmp_path = Path(self._tmp.name)
        self._orig_pref_file = pref_mod.PREFERENCES_FILE
        self._orig_cfg_file = cfg_mod.CONFIG_FILE
        self._orig_data_dir = cfg_mod.DATA_DIR

        cfg_mod.DATA_DIR = self._tmp_path
        cfg_mod.CONFIG_FILE = self._tmp_path / "config.json"
        pref_mod.DATA_DIR = self._tmp_path
        pref_mod.PREFERENCES_FILE = self._tmp_path / "preferences.json"

    def tearDown(self) -> None:
        pref_mod.PREFERENCES_FILE = self._orig_pref_file
        pref_mod.DATA_DIR = self._orig_data_dir
        cfg_mod.CONFIG_FILE = self._orig_cfg_file
        cfg_mod.DATA_DIR = self._orig_data_dir
        self._tmp.cleanup()

    def test_preferences_crud_presets_masking_and_reset(self) -> None:
        prefs = pref_mod.load_preferences()
        self.assertEqual(prefs.ai.preset, "free_optimized")
        self.assertEqual(prefs.ai.stt_provider, "groq_whisper")
        self.assertEqual(prefs.ai.fast_llm, "groq")
        self.assertEqual(prefs.ai.deep_llm, "gemini_hydrogen")
        self.assertEqual(prefs.ai.tts_provider, "edge_tts")

        updated = pref_mod.update_preferences_from_dict(
            {
                "identity": {"name": "AURA CPA", "tone": "direta", "minutes_detail": "detalhada"},
                "glossary": ["Grupo CPA", "Ricoh", "Sicredi"],
                "extra_confidential_terms": ["Projeto Secreto"],
                "keys": {"groq_api_key": "gsk_super_secret_123456", "gemini_api_key": "AIzaSecretKey987654"},
                "lenses": [
                    {
                        "id": "custom_ti",
                        "label": "TI & Infra",
                        "description": "Servidores e redes",
                        "guidance": "Focar em uptime e segurança.",
                    }
                ],
            }
        )
        self.assertTrue(pref_mod.PREFERENCES_FILE.exists())
        self.assertEqual(updated.identity.tone, "direta")
        self.assertEqual(len(updated.lenses), 1)
        self.assertEqual(updated.lenses[0].id, "custom_ti")

        # Mascaramento nunca pode vazar chaves puras
        masked = pref_mod.mask_preferences_for_api(updated)
        self.assertEqual(masked["keys"]["groq_api_key"], "")
        self.assertTrue(masked["keys"]["has_groq_api_key"])
        self.assertNotIn("gsk_super_secret_123456", json.dumps(masked))
        self.assertTrue(masked["using_free_external_api"])

        # Aplicar preset max_precision (Neon alto)
        pref_mod.apply_preset_to_preferences(updated, "max_precision")
        pref_mod.save_preferences(updated)
        reloaded = pref_mod.load_preferences()
        self.assertEqual(reloaded.ai.deep_llm, "gemini_neon_high")
        self.assertEqual(reloaded.ai.deep_model, "gemini-4-neon")
        self.assertEqual(reloaded.ai.deep_reasoning, "high")

        # Resetar lentes preserva chaves salvas
        after_reset = pref_mod.reset_preferences("lenses")
        self.assertEqual(len(after_reset.lenses), 5)
        self.assertEqual(after_reset.keys.groq_api_key, "gsk_super_secret_123456")

    def test_router_429_fallback_and_local_only_isolation(self) -> None:
        prefs = pref_mod.load_preferences()
        prefs.keys.groq_api_key = "gsk_dummy"
        prefs.keys.gemini_api_key = "AIza_dummy"
        cfg = cfg_mod.AppConfig(gemini_api_key="AIza_dummy")

        router = RoutedAIProvider(cfg, prefs, force_local_only=False)
        fast_chain = router._build_chain(deep=False)
        deep_chain = router._build_chain(deep=True)
        self.assertTrue(fast_chain[0].name.startswith("groq:"))
        self.assertTrue(deep_chain[0].name.startswith("gemini:gemini-4-hydrogen"))

        # Modo 100% Local bloqueia qualquer provedor externo mesmo com chaves preenchidas
        local_router = RoutedAIProvider(cfg, prefs, force_local_only=True)
        local_chain = local_router._build_chain(deep=True)
        self.assertEqual(len(local_chain), 1)
        self.assertEqual(local_chain[0].name, "openai_compat")

        # Fallback automático em erro 429
        router._build_chain = lambda *, deep=False: [  # type: ignore[method-assign]
            _DummyProvider("groq:primary", fail_with=RuntimeError("HTTP 429 Too Many Requests")),
            _DummyProvider("gemini:fallback", reply="FALLBACK_OK"),
        ]
        result = asyncio.run(router.generate_text("ola", "sys", deep=False))
        self.assertEqual(result, "gemini:fallback:FALLBACK_OK")
        self.assertTrue(router.last_fallback_used)
        self.assertEqual(router.last_provider_used, "gemini:fallback")


if __name__ == "__main__":
    unittest.main()
