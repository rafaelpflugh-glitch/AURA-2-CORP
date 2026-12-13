"""Testes automatizados da Fase 5: Rota dedicada /mobile, Token de Pareamento QR Code e Rotação."""

from __future__ import annotations

import unittest
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

import app as app_module
from services.mobile_session import (
    get_or_create_mobile_token,
    rotate_mobile_token,
    verify_mobile_token,
)


class TestRound5MobileRouteAndTokens(unittest.TestCase):
    def test_mobile_token_lifecycle_and_rotation(self) -> None:
        info1 = get_or_create_mobile_token()
        tok1 = info1["token"]
        self.assertTrue(verify_mobile_token(tok1))
        self.assertFalse(verify_mobile_token("token_invalido_123"))

        # Chamada repetida reutiliza o mesmo token válido
        info2 = get_or_create_mobile_token()
        self.assertEqual(info2["token"], tok1)

        # Rotação invalida o anterior e gera um novo
        info3 = rotate_mobile_token()
        tok3 = info3["token"]
        self.assertNotEqual(tok1, tok3)
        self.assertFalse(verify_mobile_token(tok1))
        self.assertTrue(verify_mobile_token(tok3))

    def test_mobile_route_qr_endpoint_and_assets(self) -> None:
        client = TestClient(app_module.app)

        r_qr = client.get("/api/network/mobile")
        self.assertEqual(r_qr.status_code, 200)
        data = r_qr.json()
        self.assertIn("/mobile?t=", data["url"])
        self.assertIn("<svg", data["qr_svg"])

        parsed = urlparse(data["url"])
        tok = parse_qs(parsed.query).get("t", [""])[0]
        self.assertTrue(verify_mobile_token(tok))

        # Rota dedicada /mobile serve HTML mobile-first com 3 abas e Wake Lock
        r_mob = client.get(f"/mobile?t={tok}")
        self.assertEqual(r_mob.status_code, 200)
        self.assertIn("AURA Mobile", r_mob.text)
        self.assertIn("mobViewSala", r_mob.text)
        self.assertIn("mobViewAgenda", r_mob.text)
        self.assertIn("mobViewAtas", r_mob.text)

        # Assets mobile servidos corretamente
        self.assertEqual(client.get("/static/mobile.css").status_code, 200)
        r_js = client.get("/static/mobile.js")
        self.assertEqual(r_js.status_code, 200)
        self.assertIn("aura_mobile_offline_db", r_js.text)
        self.assertIn("wakeLock", r_js.text)

        # Rotação via API revoga token antigo
        r_rot = client.post("/api/network/mobile/rotate")
        self.assertEqual(r_rot.status_code, 200)
        new_tok = parse_qs(urlparse(r_rot.json()["url"]).query).get("t", [""])[0]
        self.assertNotEqual(tok, new_tok)
        self.assertFalse(verify_mobile_token(tok))
        self.assertTrue(verify_mobile_token(new_tok))


if __name__ == "__main__":
    unittest.main()
