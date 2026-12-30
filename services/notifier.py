"""Disparador de notificações reais da Agenda (Windows Toast nativo + histórico deduplicado)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from datetime import datetime
from typing import Any

from config import DATA_DIR, ensure_dirs
from services.preferences import load_preferences
from services.routine import evening_message, morning_message, prep_message
from storage import list_agenda

NOTIFIED_FILE = DATA_DIR / "notified_agenda.json"
IS_WINDOWS = os.name == "nt"


def _load_notified() -> dict[str, str]:
    ensure_dirs()
    if not NOTIFIED_FILE.exists():
        return {}
    try:
        data = json.loads(NOTIFIED_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_notified(data: dict[str, str]) -> None:
    ensure_dirs()
    # Mantém apenas chaves recentes (máx 200)
    if len(data) > 200:
        keys = list(data.keys())[-150:]
        data = {k: data[k] for k in keys}
    NOTIFIED_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


# Endereço aberto ao clicar no aviso (preenchido quando o servidor local sobe)
APP_URL = {"value": ""}


def _toast_script(title: str, body: str) -> str:
    safe_title = (title or "AURA 2 CORP").replace("'", "''").replace("\n", " ")[:100]
    safe_body = (body or "").replace("'", "''").replace("\n", " ")[:220]
    # O endereço é gerado pela própria AURA, sem texto do usuário
    launch = f" activationType='protocol' launch='{APP_URL['value']}'" if APP_URL["value"] else ""

    # Tenta Toast nativo do Windows 10/11; se falhar, cai para NotifyIcon balloon tip
    return (
        "$ErrorActionPreference = 'Stop'; "
        "try { "
        "  [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
        "  [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null; "
        "  $xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
        f"  $t = [System.Security.SecurityElement]::Escape('{safe_title}'); "
        f"  $b = [System.Security.SecurityElement]::Escape('{safe_body}'); "
        f"  $xml.LoadXml(\"<toast{launch}><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>\"); "
        "  $toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
        "  $appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'; "
        "  [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast); "
        "} catch { "
        "  Add-Type -AssemblyName System.Windows.Forms; "
        "  Add-Type -AssemblyName System.Drawing; "
        "  $n = New-Object System.Windows.Forms.NotifyIcon; "
        "  $n.Icon = [System.Drawing.SystemIcons]::Information; "
        "  $n.Visible = $true; "
        f"  $n.ShowBalloonTip(7000, '{safe_title}', '{safe_body}', [System.Windows.Forms.ToolTipIcon]::Info); "
        "  Start-Sleep -Seconds 2; "
        "  $n.Dispose(); "
        "}"
    )


def send_windows_notification(title: str, body: str) -> bool:
    """Envia uma notificação nativa do Windows (Toast/Balão) sem dependências extras."""
    if not IS_WINDOWS:
        return False
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", _toast_script(title, body)],
            capture_output=True,
            timeout=12,
        )
        return proc.returncode == 0
    except Exception:
        return False


def check_agenda_notifications_once() -> list[dict[str, Any]]:
    """Avisa antes e na hora de cada compromisso. Reunião com pendências avisa 10 min antes e já diz quais são."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    notified = _load_notified()
    fired: list[dict[str, Any]] = []
    missed: list[str] = []
    known = len(notified)
    dirty = False

    for item in list_agenda():
        if item.get("done") or item.get("date") != today or not item.get("time"):
            continue
        try:
            hh, mm = [int(x) for x in str(item["time"]).split(":")[:2]]
            target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        except Exception:
            continue

        diff_min = (target - now).total_seconds() / 60.0
        stage = None
        if -5.0 <= diff_min <= 0.5:
            stage = "now"
        elif 0.5 < diff_min <= 15.5:
            stage = "15min"
        elif diff_min < -5.0:
            _note_missed(item, target, notified, today, missed)

        if not stage:
            continue

        dedup_key = f"{item['id']}::{today}::{item['time']}::{stage}"
        if dedup_key in notified:
            continue
        prep = prep_message(item) if stage == "15min" and item.get("kind") == "reuniao" else ""
        if prep and diff_min > 10.5:
            continue

        discreet = bool(item.get("discreet"))
        title_txt = "AURA · Lembrete agora" if stage == "now" else f"AURA · Em {max(1, round(diff_min))} min"
        body_txt = (
            f"Compromisso agendado ({item['time']})"
            if discreet
            else f"{item['time']} — {item.get('title', 'Compromisso')}"
        )
        if prep:
            body_txt += f". {prep}"

        sent = send_windows_notification(title_txt, body_txt)
        notified[dedup_key] = now.isoformat(timespec="seconds")
        dirty = True
        fired.append({"id": item["id"], "stage": stage, "title": title_txt, "body": body_txt, "windows_sent": sent})

    dirty = dirty or len(notified) != known
    if missed:
        body_txt = f"{'; '.join(missed[:3])}. Ainda dá tempo de remarcar."
        sent = send_windows_notification("AURA · Passou enquanto eu estava fechada", body_txt)
        dirty = True
        fired.append({"id": "missed", "stage": "missed", "title": "", "body": body_txt, "windows_sent": sent})

    if dirty:
        _save_notified(notified)
    return fired


def _note_missed(item: dict[str, Any], target: datetime, notified: dict[str, str], today: str, missed: list[str]) -> None:
    """Horário que passou com a AURA fechada. Ignora o que foi anotado depois da hora."""
    base = f"{item['id']}::{today}::{item['time']}"
    if f"{base}::now" in notified or f"{base}::missed" in notified:
        return
    notified[f"{base}::missed"] = datetime.now().isoformat(timespec="seconds")
    if (item.get("created_at") or "")[:16] < target.isoformat()[:16]:
        missed.append(f"{item['time']} " + ("compromisso reservado" if item.get("discreet") else item.get("title", "Compromisso")))


def check_routine_once(now: datetime | None = None) -> str:
    """Um resumo de manhã e um fechamento no fim do dia, uma vez cada. Devolve qual foi enviado."""
    now = now or datetime.now()
    prefs = load_preferences().routine
    if not prefs.enabled:
        return ""
    clock = now.strftime("%H:%M")
    if prefs.morning_time <= clock < "12:00":
        name, title, build = "morning", "AURA · Seu dia", morning_message
    elif prefs.evening_time <= clock < "22:00":
        name, title, build = "evening", "AURA · Fechando o dia", evening_message
    else:
        return ""
    key = f"routine::{now:%Y-%m-%d}::{name}"
    notified = _load_notified()
    if key in notified:
        return ""
    notified[key] = now.isoformat(timespec="seconds")
    _save_notified(notified)
    body = build(now)
    if not body:
        return ""
    send_windows_notification(title, body)
    return name


async def run_agenda_notifier_loop(stop_event: asyncio.Event) -> None:
    """Loop leve em background (a cada 25s) para disparar alertas nativos no Windows mesmo sem aba aberta."""
    while not stop_event.is_set():
        try:
            await asyncio.to_thread(check_agenda_notifications_once)
        except Exception:
            pass
        try:
            await asyncio.to_thread(check_routine_once)
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=25.0)
        except asyncio.TimeoutError:
            continue
