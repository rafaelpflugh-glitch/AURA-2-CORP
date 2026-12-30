"""Etapa 3: resumo do dia, preparo de reunião, avisos perdidos, remarcar e instância única."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient

import app as app_module
import storage
from fake_ai import IsolatedDataTest
from services import autostart, instance, notifier, preferences, routine, vaults
from services.radar import get_radar_snapshot

NOW = datetime(2027, 1, 5, 8, 30)  # terça


def task(tid, text, owner, iso):
    return {"id": tid, "task": text, "owner": owner, "deadline": "", "deadline_iso": iso, "priority": "media"}


class TestRoutine(IsolatedDataTest):
    def setUp(self) -> None:
        super().setUp()
        self.meeting = self.make_meeting(
            [("João", "ok")], title="Piloto de bancada", participants="João, Marina",
            final_minutes={
                "markdown": "x", "resolutions": [{"id": "r1", "title": "Piloto aprovado", "status": "aprovada"}],
                "action_items": [task("t1", "Enviar orçamento", "João", "2027-01-04"), task("t2", "Comprar peça", "Outro", "")],
            },
        )
        self.next = storage.create_agenda_item("Conversa com João", "2027-01-05", "09:00", participants="João")
        self.sent: list[tuple[str, str]] = []
        p = patch.object(notifier, "send_windows_notification", lambda t, b: self.sent.append((t, b)) or True)
        p.start()
        self.addCleanup(p.stop)

    def _clock(self, when: datetime):
        class Fixed(datetime):
            @classmethod
            def now(cls, tz=None):
                return when
        return patch.object(notifier, "datetime", Fixed)

    def test_today_brings_next_meeting_with_open_items(self) -> None:
        t = routine.get_today(now=NOW)
        self.assertEqual(t["next_meeting"]["title"], "Conversa com João")
        self.assertEqual([x["title"] for x in t["next_meeting"]["prep"]["pending"]], ["Enviar orçamento", "Comprar peça"][:1])
        self.assertEqual(t["next_meeting"]["prep"]["last_meeting"]["decisions"], ["Piloto aprovado"])
        self.assertEqual(t["open_count"], 2)

    def test_old_and_far_meetings_are_not_next(self) -> None:
        self.assertIsNone(routine.get_today(now=NOW.replace(hour=10, minute=30))["next_meeting"])
        self.assertIsNotNone(routine.get_today(now=NOW.replace(hour=9, minute=40))["next_meeting"])
        self.assertIsNone(routine.get_today(now=NOW - timedelta(days=20))["next_meeting"])

    def test_morning_and_evening_once_each(self) -> None:
        self.assertEqual(notifier.check_routine_once(NOW.replace(hour=7)), "")
        with patch.object(notifier, "morning_message", lambda n: "bom dia"), patch.object(notifier, "evening_message", lambda n: "tchau"):
            got = [notifier.check_routine_once(NOW.replace(hour=h)) for h in (8, 9, 14, 18, 19)]
        self.assertEqual(got, ["morning", "", "", "evening", ""])
        self.assertEqual(len(self.sent), 2)

    def test_messages_say_what_matters_or_nothing(self) -> None:
        with patch("services.radar.datetime") as d:
            d.now.return_value = NOW
            msg = routine.morning_message(NOW)
            self.assertIn("1 reunião. Primeira: 09:00 Conversa com João.", msg)
            self.assertIn("Atrasado: Enviar orçamento.", msg)
            self.assertIn("Enviar orçamento", routine.evening_message(NOW))
        storage.update_agenda_item(self.next["id"], {"done": True})
        storage.delete_meeting(self.meeting["id"])
        self.assertEqual((routine.morning_message(NOW), routine.evening_message(NOW)), ("", ""))

    def test_discreet_titles_stay_hidden(self) -> None:
        storage.update_agenda_item(self.next["id"], {"discreet": True})
        self.assertNotIn("João", routine.morning_message(NOW).split("Atrasado")[0])
        self.assertEqual(routine.prep_message(storage.get_agenda_item(self.next["id"])), "")

    def test_routine_can_be_turned_off(self) -> None:
        preferences.update_preferences_from_dict({"routine": {"enabled": False}})
        self.assertEqual(notifier.check_routine_once(NOW.replace(hour=9)), "")
        client = TestClient(app_module.app)
        self.assertNotEqual(client.put("/api/preferences", json={"routine": {"morning_time": "25:99"}}).status_code, 200)

    def test_meeting_with_pending_items_warns_at_ten_minutes(self) -> None:
        for minute, count in ((46, 0), (50, 1), (51, 1)):
            with self._clock(NOW.replace(minute=minute)):
                notifier.check_agenda_notifications_once()
            self.assertEqual(len(self.sent), count, minute)
        self.assertIn("Em aberto: Enviar orçamento (João).", self.sent[0][1])

    def test_missed_reminder_is_reported_once(self) -> None:
        with self._clock(NOW.replace(hour=11)):
            for _ in range(2):
                notifier.check_agenda_notifications_once()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("09:00 Conversa com João", self.sent[0][1])

    def test_reschedule_meeting_task_puts_it_on_agenda_once(self) -> None:
        client = TestClient(app_module.app)
        item = next(x for x in get_radar_snapshot()["items"] if x["title"] == "Enviar orçamento")
        for day in ("2027-01-06", "2027-01-08"):
            self.assertEqual(client.post("/api/today/reschedule", json={"id": item["id"], "date": day}).status_code, 200)
        same = [x for x in get_radar_snapshot()["items"] if x["title"] == "Enviar orçamento"]
        self.assertEqual([x["deadline_iso"] for x in same], ["2027-01-08"])
        self.assertEqual(client.post("/api/today/reschedule", json={"id": "act::x::y", "date": "2027-01-06"}).status_code, 404)
        self.assertEqual(client.post("/api/today/reschedule", json={"id": item["id"], "date": "2027-02-31"}).status_code, 400)

    def test_locked_vault_is_silent(self) -> None:
        v = vaults.create_vault("Sigilo", encrypted=True, password="senha-teste-123")
        vaults.lock_all_vaults()
        self.assertEqual(TestClient(app_module.app).get(f"/api/today?vault_id={v['id']}").status_code, 200)


class TestThisPc(unittest.TestCase):
    def test_commands_only_from_local_screen(self) -> None:
        remote = TestClient(app_module.app, client=("192.168.0.9", 1))
        local = TestClient(app_module.app, client=("127.0.0.1", 1))
        for path in ("/api/app/quit", "/api/app/autostart"):
            self.assertEqual(remote.post(path, json={"enabled": True}, headers={"X-Aura-Local": "1"}).status_code, 403)
            self.assertEqual(local.post(path, json={"enabled": True}).status_code, 403)

    def test_quit_stops_registered_servers(self) -> None:
        class Srv:
            should_exit = False
        srv = Srv()
        instance.register_servers([srv])
        self.addCleanup(instance.register_servers, [])
        r = TestClient(app_module.app, client=("127.0.0.1", 1)).post("/api/app/quit", headers={"X-Aura-Local": "1"})
        self.assertEqual((r.status_code, srv.should_exit), (200, True))

    def test_same_version_is_reused(self) -> None:
        with patch.object(instance, "_health", lambda p: {"server_mode": False, "code_stamp": instance.CODE_STAMP}):
            self.assertTrue(instance.already_running(1))
        with patch.object(instance, "_health", lambda p: None):
            self.assertFalse(instance.already_running(1))

    @unittest.skipUnless(os.name == "nt", "só Windows")
    def test_autostart_shortcut_on_and_off(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ini d'ação ") as tmp, patch.object(autostart, "STARTUP_DIR", Path(tmp)), \
                patch.object(autostart, "LAUNCHER", Path(__file__)):
            self.assertTrue(autostart.set_enabled(True))
            self.assertTrue(autostart.is_enabled())
            self.assertFalse(autostart.set_enabled(False))
            self.assertFalse(autostart.is_enabled())

    @unittest.skipUnless(os.name == "nt", "só Windows")
    def test_toast_xml_is_valid_with_click_and_odd_characters(self) -> None:
        with patch.dict(notifier.APP_URL, {"value": "http://127.0.0.1:8790"}):
            script = notifier._toast_script("AURA & 'cia' <b>", 'Ação "x" $HOME')
        script = script.replace(".Show($toast);", "| Out-Null; $xml.GetXml();").split("} catch {")[0] + "} catch { exit 9 }"
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(b'launch="http://127.0.0.1:8790"', out.stdout)
        self.assertIn(b"$HOME", out.stdout)


if __name__ == "__main__":
    unittest.main()
