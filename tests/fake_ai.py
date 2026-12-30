"""Apoio de teste: IA de mentira e pasta de dados isolada (nunca usa a data/ real nem a internet)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import config
import storage


class FakeAI:
    name = "fake"

    def __init__(self, *, json_replies=None, text_replies=None, error: Exception | None = None) -> None:
        self.json_replies = list(json_replies or [])
        self.text_replies = list(text_replies or [])
        self.error = error
        self.prompts: list[str] = []
        self.systems: list[str] = []

    def _next(self, prompt, system, queue):
        self.prompts.append(prompt)
        self.systems.append(system)
        if self.error:
            raise self.error
        return queue.pop(0)

    async def generate_json(self, prompt, system_instruction, schema, *, deep=False):
        return self._next(prompt, system_instruction, self.json_replies)

    async def generate_text(self, prompt, system_instruction, *, deep=False):
        return self._next(prompt, system_instruction, self.text_replies)


class IsolatedDataTest(unittest.TestCase):
    """Redireciona todos os caminhos de dados para uma pasta temporária."""

    def setUp(self) -> None:
        import sys

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        real = config.DATA_DIR
        for name, module in list(sys.modules.items()):
            if name not in {"config", "storage", "app"} and not name.startswith("services."):
                continue
            for attr, value in list(vars(module).items()):
                if isinstance(value, Path) and (value == real or real in value.parents):
                    p = patch.object(module, attr, self.data / value.relative_to(real))
                    p.start()
                    self.addCleanup(p.stop)
        config.ensure_dirs()

    def use_ai(self, module: str, fake: FakeAI) -> FakeAI:
        p = patch(f"{module}.get_provider", lambda *a, **k: fake)
        p.start()
        self.addCleanup(p.stop)
        return fake

    def make_meeting(self, lines, *, title="Reunião de teste", created_at="2026-12-30T10:00:00", **extra):
        m = storage.create_meeting(title=title)
        m["created_at"] = created_at
        m["transcript"] = [{"id": str(i), "speaker": s, "text": t} for i, (s, t) in enumerate(lines)]
        m.update(extra)
        storage.save_meeting(m)
        return m
