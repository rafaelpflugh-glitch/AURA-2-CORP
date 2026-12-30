"""Rotina do dia: resumo da manhã, preparo de reuniões e fechamento, tudo calculado localmente (sem custo de IA)."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from typing import Any

from services.radar import get_radar_snapshot
from services.vaults import DEFAULT_VAULT_ID, get_vault, is_vault_encrypted, is_vault_unlocked, list_vaults
from storage import create_agenda_item, list_agenda, list_meetings, load_meeting, update_agenda_item

_COMMON = {
    "reuniao", "alinhamento", "semanal", "mensal", "sobre", "para", "com", "das", "dos", "uma", "cpa", "grupo",
    "projeto", "equipe", "geral", "conversa", "ligacao", "visita", "acompanhamento", "proxima",
    "sala", "falante", "participante", "microfone", "voce", "nota", "voz", "definir",
}


def _words(text: str) -> set[str]:
    plain = unicodedata.normalize("NFKD", (text or "").lower())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return {w for w in re.findall(r"[a-z0-9]{3,}", plain) if w not in _COMMON}


def _brief_item(x: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "title", "owner", "deadline", "deadline_iso", "urgency", "source", "meeting_id", "meeting_title", "whatsapp_text")
    return {k: x[k] for k in keys}


def meeting_prep(item: dict[str, Any], vault_id: str = DEFAULT_VAULT_ID) -> dict[str, Any]:
    """O que ficou em aberto com aquelas pessoas ou naquele assunto, e o que foi decidido da última vez."""
    people = _words(item.get("participants", ""))
    topic = _words(item.get("title", ""))

    def related(owner_or_people: str, title: str) -> bool:
        return bool(people & _words(owner_or_people)) or len(topic & _words(title)) >= min(2, len(topic) or 9)

    pending = [
        _brief_item(x)
        for x in get_radar_snapshot(vault_id)["items"]
        if not x["done"] and x["source"] != "agenda" and related(x["owner"], x["meeting_title"])
    ]
    last = None
    if is_vault_unlocked(vault_id):
        for m in list_meetings(vault_id=vault_id):
            if m["id"] == item.get("meeting_id") or not related(m.get("participants", ""), m.get("title", "")):
                continue
            full = load_meeting(m["id"]) or {}
            block = full.get("final_minutes") or full.get("live_analysis") or {}
            last = {
                "id": m["id"],
                "title": m["title"],
                "date": (m.get("created_at") or "")[:10],
                "decisions": [r.get("title", "") for r in block.get("resolutions") or [] if r.get("title")][:3],
            }
            break
    return {"pending": pending[:5], "last_meeting": last}


def get_today(vault_id: str = DEFAULT_VAULT_ID, now: datetime | None = None) -> dict[str, Any]:
    """Tudo que a tela inicial precisa para responder: o que importa agora?"""
    now = now or datetime.now()
    today, clock = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
    agenda = [a for a in list_agenda() if not a.get("done")]
    meetings = sorted(
        (a for a in agenda if a.get("kind") == "reuniao" and (a.get("date") or "") >= today),
        key=lambda a: (a["date"], a.get("time") or "99:99"),
    )
    # Reunião que começou há menos de 1 hora ainda é "agora"
    recent = (now - timedelta(hours=1)).strftime("%H:%M") if now.hour else "00:00"
    upcoming = [a for a in meetings if a["date"] > today or (a.get("time") or "99:99") >= recent]
    nxt = upcoming[0] if upcoming else None
    limit = (now + timedelta(days=7)).strftime("%Y-%m-%d")
    if nxt and nxt["date"] > limit:
        nxt = None

    radar = [x for x in get_radar_snapshot(vault_id)["items"] if not x["done"]]
    urgent = [_brief_item(x) for x in radar if x["urgency"] in {"overdue", "today"}]
    undated = [_brief_item(x) for x in radar if not x["deadline_iso"]]
    return {
        "date": today,
        "time": clock,
        "next_meeting": {**nxt, "is_today": nxt["date"] == today, "prep": meeting_prep(nxt, vault_id)} if nxt else None,
        "meetings_today": [a for a in meetings if a["date"] == today],
        "urgent": urgent,
        "undated_count": len(undated),
        "open_count": len(radar),
    }


def reschedule(item_id: str, new_date: str) -> dict[str, Any]:
    """Remarca uma pendência. Se ela veio de reunião e não estava na agenda, passa a estar."""
    agenda = list_agenda()
    found = next((a for a in agenda if f"agenda::{a['id']}" == item_id or a.get("task_ref") == item_id), None)
    if found:
        return update_agenda_item(found["id"], {"date": new_date}) or found

    parts = item_id.split("::")
    meeting = load_meeting(parts[1]) if len(parts) == 3 else None
    vid = (meeting or {}).get("vault_id") or DEFAULT_VAULT_ID
    item = next((x for x in get_radar_snapshot(vid)["items"] if x["id"] == item_id), None) if meeting else None
    if not item:
        raise FileNotFoundError("Pendência não encontrada.")
    secret = is_vault_encrypted(vid)
    title = f"Pendência do cofre {(get_vault(vid) or {}).get('name', 'protegido')}" if secret else item["title"]
    return create_agenda_item(
        title=title, date=new_date, kind="prazo", participants="" if secret else item["owner"], discreet=secret, task_ref=item_id
    )


# ─── Textos dos avisos (só cofres sem criptografia: o aviso aparece na tela para qualquer um) ──

def _public_today(now: datetime) -> dict[str, Any]:
    brief = get_today(DEFAULT_VAULT_ID, now)
    seen = {x["id"] for x in brief["urgent"]}
    for v in list_vaults():
        if v["id"] == DEFAULT_VAULT_ID or v.get("encrypted"):
            continue
        for x in get_today(v["id"], now)["urgent"]:
            if x["id"] not in seen:
                seen.add(x["id"])
                brief["urgent"].append(x)
    return brief


def _names(titles: list[str], limit: int = 2) -> str:
    shown = ", ".join(titles[:limit])
    return f"{shown} e mais {len(titles) - limit}" if len(titles) > limit else shown


def _title(item: dict[str, Any], discreet_ids: set[str]) -> str:
    return "compromisso reservado" if item["id"] in discreet_ids else item["title"]


def _discreet_ids() -> set[str]:
    out = set()
    for a in list_agenda():
        if a.get("discreet"):
            out |= {a["id"], f"agenda::{a['id']}", a.get("task_ref") or a["id"]}
    return out


def morning_message(now: datetime) -> str:
    """Vazio quando não há nada a dizer: aviso sem conteúdo só atrapalha."""
    brief, hidden = _public_today(now), _discreet_ids()
    parts = []
    if meetings := brief["meetings_today"]:
        first = meetings[0]
        parts.append(f"{len(meetings)} {'reunião' if len(meetings) == 1 else 'reuniões'}. Primeira: {first.get('time') or 'sem hora'} {_title(first, hidden)}.")
    today = [_title(x, hidden) for x in brief["urgent"] if x["urgency"] == "today"]
    late = [_title(x, hidden) for x in brief["urgent"] if x["urgency"] == "overdue"]
    if today:
        parts.append(f"Para hoje: {_names(today)}.")
    if late:
        parts.append(f"Atrasado: {_names(late)}.")
    return " ".join(parts)


def evening_message(now: datetime) -> str:
    brief, hidden = _public_today(now), _discreet_ids()
    left = [_title(x, hidden) for x in brief["urgent"]]
    return f"Ficou aberto: {_names(left, 3)}. Feito ou remarcamos?" if left else ""


def prep_message(item: dict[str, Any]) -> str:
    if item.get("discreet"):
        return ""
    pending = [f"{x['title']} ({x['owner']})" for x in meeting_prep(item)["pending"]]
    return f"Em aberto: {_names(pending)}." if pending else ""
