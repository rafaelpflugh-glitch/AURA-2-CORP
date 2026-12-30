"""Testes de acesso: login no WebSocket da sala AURA Meet e senha obrigatória em modo servidor."""

from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import app as app_module
from services.auth import SESSION_COOKIE_NAME, create_session_token
from services.mesh_rooms import clear_all_meet_rooms, create_meet_room

_ENV = {"AURA_ACCESS_PASSWORD": "senha-de-teste", "AURA_SESSION_SECRET": "segredo-de-teste"}


class TestMeetWebSocketAuth(unittest.TestCase):
    def setUp(self) -> None:
        self.room, _ = create_meet_room(meeting_id="m1", title="Sala Teste", host_name="Host")

    def tearDown(self) -> None:
        clear_all_meet_rooms()

    def _assert_room_opens(self, client: TestClient) -> None:
        with client.websocket_connect(f"/ws/meet/{self.room.code}") as ws:
            self.assertEqual(ws.receive_json()["type"], "room_state")

    def test_rejects_without_login(self) -> None:
        with patch.dict(os.environ, _ENV):
            with self.assertRaises(WebSocketDisconnect) as ctx:
                self._assert_room_opens(TestClient(app_module.app))
        self.assertEqual(ctx.exception.code, 4401)

    def test_accepts_with_session_cookie(self) -> None:
        with patch.dict(os.environ, _ENV):
            client = TestClient(app_module.app, cookies={SESSION_COOKIE_NAME: create_session_token()})
            self._assert_room_opens(client)

    def test_local_pilot_without_password_still_works(self) -> None:
        with patch.dict(os.environ, {"AURA_ACCESS_PASSWORD": ""}):
            self._assert_room_opens(TestClient(app_module.app))


class TestServerRequiresPassword(unittest.TestCase):
    def _start(self, password: str) -> AsyncMock:
        env = {"AURA_HEADLESS": "1", "AURA_ACCESS_PASSWORD": password}
        with (
            patch.dict(os.environ, env),
            patch("uvicorn.Server.serve", new_callable=AsyncMock) as serve,
            patch.object(app_module, "run_auto_flow_watcher", new_callable=AsyncMock),
            patch.object(app_module, "run_agenda_notifier_loop", new_callable=AsyncMock),
        ):
            asyncio.run(app_module._serve_all())
        return serve

    def test_refuses_missing_blank_or_example_password(self) -> None:
        for password in ("", "   ", "troque-por-uma-senha-forte"):
            with self.subTest(password=password), self.assertRaises(SystemExit) as ctx:
                self._start(password)
            self.assertIn("AURA_ACCESS_PASSWORD", str(ctx.exception.code))

    def test_starts_with_real_password(self) -> None:
        self._start("senha-de-teste").assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
