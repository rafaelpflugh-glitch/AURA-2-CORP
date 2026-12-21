"""Disparador de notificações reais da Agenda (Windows Toast nativo + histórico deduplicado)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from datetime import datetime
from typing import Any

from config import DATA_DIR, ensure_dirs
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


def send_windows_notification(title: str, body: str) -> bool:
    """Envia uma notificação nativa do Windows (Toast/Balão) sem dependências extras."""
    if not IS_WINDOWS:
        return False

    safe_title = (title or "AURA 2 CORP").replace("'", "''").replace("\n", " ")[:100]
    safe_body = (body or "").replace("'", "''").replace("\n", " ")[:220]

    # Tenta Toast nativo do Windows 10/11; se falhar, cai para NotifyIcon balloon tip
    ps_script = (
        "$ErrorActionPreference = 'Stop'; "
        "try { "
        "  [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
        "  [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null; "
        "  $xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
        f"  $t = [System.Security.SecurityElement]::Escape('{safe_title}'); "
        f"  $b = [System.Security.SecurityElement]::Escape('{safe_body}'); "
        "  $xml.LoadXml(\"<toast><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>\"); "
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

    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            timeout=12,
        )
        return proc.returncode == 0
    except Exception:
        return False


def check_agenda_notifications_once() -> list[dict[str, Any]]:
    """Verifica compromissos de hoje e dispara notificação do Windows 15 min antes e na hora exata."""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    notified = _load_notified()
    fired: list[dict[str, Any]] = []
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

        if not stage:
            continue

        dedup_key = f"{item['id']}::{today}::{item['time']}::{stage}"
        if dedup_key in notified:
            continue

        discreet = bool(item.get("discreet"))
        title_txt = "AURA · Lembrete agora" if stage == "now" else f"AURA · Em {max(1, round(diff_min))} min"
        body_txt = (
            f"Compromisso agendado ({item['time']})"
            if discreet
            else f"{item['time']} — {item.get('title', 'Compromisso')}"
        )

        sent = send_windows_notification(title_txt, body_txt)
        notified[dedup_key] = now.isoformat(timespec="seconds")
        dirty = True
        fired.append({"id": item["id"], "stage": stage, "title": title_txt, "body": body_txt, "windows_sent": sent})

    if dirty:
        _save_notified(notified)
    return fired


async def run_agenda_notifier_loop(stop_event: asyncio.Event) -> None:
    """Loop leve em background (a cada 25s) para disparar alertas nativos no Windows mesmo sem aba aberta."""
    while not stop_event.is_set():
        try:
            await asyncio.to_thread(check_agenda_notifications_once)
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=25.0)
        except asyncio.TimeoutError:
            continue
