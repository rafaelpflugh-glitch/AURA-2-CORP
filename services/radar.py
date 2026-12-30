"""Radar Visual de Pendências — consolida todas as cobranças de reuniões + Agenda com 1 clique pro WhatsApp."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from urllib.parse import quote

from config import DATA_DIR, MEETINGS_DIR, ensure_dirs
from services.dates_pt import format_date_br, parse_date_pt, to_ref_date
from services.vaults import DEFAULT_VAULT_ID, decrypt_json_payload, is_vault_unlocked
from storage import list_agenda, update_agenda_item

RADAR_DONE_FILE = DATA_DIR / "radar_done.json"


def _load_done_map() -> dict[str, str]:
    ensure_dirs()
    if not RADAR_DONE_FILE.exists():
        return {}
    try:
        data = json.loads(RADAR_DONE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_done_map(done_map: dict[str, str]) -> None:
    ensure_dirs()
    RADAR_DONE_FILE.write_text(json.dumps(done_map, indent=2, ensure_ascii=False), encoding="utf-8")


def _parse_deadline_iso(raw: str, said_on: str = "") -> str:
    """Entende o prazo como foi falado, contando a partir do dia da reunião."""
    return parse_date_pt(raw, to_ref_date(said_on))


def _urgency_for_date(iso_date: str, done: bool) -> str:
    if done:
        return "done"
    if not iso_date:
        return "open"
    today = datetime.now().strftime("%Y-%m-%d")
    if iso_date < today:
        return "overdue"
    if iso_date == today:
        return "today"
    return "upcoming"


def _deadline_label(spoken: str, iso: str) -> str:
    """Mostra a data real no lugar de "sexta" ou "amanhã", que perdem o sentido com o passar dos dias."""
    return format_date_br(iso) if iso else spoken


def _build_whatsapp_followup(owner: str, task: str, source_title: str, deadline: str) -> str:
    greeting = f"Olá {owner}, tudo bem?" if owner and owner.lower() not in {"a definir", "equipe", "geral"} else "Olá, tudo bem?"
    prazo_txt = f" (prazo combinado: {deadline})" if deadline and deadline.lower() != "a definir" else ""
    return (
        f"{greeting} Passando só para alinhar sobre o item da reunião \"{source_title}\": "
        f"{task}{prazo_txt}. Consegue me atualizar como está o andamento? Obrigado!"
    )


def get_radar_snapshot(vault_id: str = DEFAULT_VAULT_ID) -> dict[str, Any]:
    """Reúne pendências de todas as reuniões destrancadas do cofre ativo + prazos da Agenda."""
    ensure_dirs()
    vid = (vault_id or DEFAULT_VAULT_ID).strip() or DEFAULT_VAULT_ID
    done_map = _load_done_map()
    agenda = list_agenda()
    linked = {a["task_ref"]: a for a in agenda if a.get("task_ref")}
    shown_refs: set[str] = set()

    def _from_agenda(key: str) -> tuple[bool, str]:
        """Se a pendência também está na agenda, vale a conclusão e a data de lá."""
        shown_refs.add(key)
        ag_item = linked.get(key)
        return (bool(ag_item.get("done")), ag_item.get("date") or "") if ag_item else (key in done_map, "")

    items: list[dict[str, Any]] = []

    # 1. Itens de ação e resoluções pendentes das reuniões do cofre ativo
    if is_vault_unlocked(vid):
        for path in sorted(MEETINGS_DIR.glob("*.json"), reverse=True):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if (raw.get("vault_id") or DEFAULT_VAULT_ID) != vid:
                    continue
                m = decrypt_json_payload(raw)
            except Exception:
                continue

            mid = m.get("id", path.stem)
            mtitle = m.get("title", "Reunião")
            mdate = (m.get("created_at") or "")[:10]
            minutes = m.get("final_minutes") or {}
            live = m.get("live_analysis") or {}

            actions = minutes.get("action_items") or live.get("action_items") or []
            for idx, a in enumerate(actions):
                task = (a.get("task") or "").strip()
                if not task:
                    continue
                key = f"act::{mid}::{a.get('id') or idx}"
                done, moved_to = _from_agenda(key)
                owner = (a.get("owner") or "A definir").strip() or "A definir"
                deadline_raw = (a.get("deadline") or "").strip()
                iso = moved_to or a.get("deadline_iso") or _parse_deadline_iso(deadline_raw, mdate)
                deadline_raw = _deadline_label(deadline_raw, iso)
                wa_text = _build_whatsapp_followup(owner, task, mtitle, deadline_raw)
                items.append({
                    "id": key,
                    "source": "meeting_action",
                    "source_label": "Encaminhamento",
                    "meeting_id": mid,
                    "meeting_title": mtitle,
                    "meeting_date": mdate,
                    "title": task,
                    "owner": owner,
                    "deadline": deadline_raw or "Sem prazo",
                    "deadline_iso": iso,
                    "urgency": _urgency_for_date(iso, done),
                    "done": done,
                    "whatsapp_text": wa_text,
                    "whatsapp_url": f"https://wa.me/?text={quote(wa_text)}",
                })

            resolutions = minutes.get("resolutions") or live.get("resolutions") or []
            for idx, r in enumerate(resolutions):
                status = (r.get("status") or "pendente").lower()
                if status == "aprovada":
                    continue
                rtitle = (r.get("title") or "").strip()
                if not rtitle:
                    continue
                key = f"res::{mid}::{r.get('id') or idx}"
                done, moved_to = _from_agenda(key)
                owner = (r.get("owner") or "Diretoria / Equipe").strip()
                deadline_raw = (r.get("deadline") or "").strip()
                iso = moved_to or _parse_deadline_iso(deadline_raw, mdate)
                deadline_raw = _deadline_label(deadline_raw, iso)
                wa_text = _build_whatsapp_followup(owner, f"Decisão pendente: {rtitle}", mtitle, deadline_raw)
                items.append({
                    "id": key,
                    "source": "meeting_resolution",
                    "source_label": "Decisão pendente" if status == "pendente" else "Revisitar",
                    "meeting_id": mid,
                    "meeting_title": mtitle,
                    "meeting_date": mdate,
                    "title": rtitle,
                    "owner": owner,
                    "deadline": deadline_raw or "A alinhar",
                    "deadline_iso": iso,
                    "urgency": _urgency_for_date(iso, done),
                    "done": done,
                    "whatsapp_text": wa_text,
                    "whatsapp_url": f"https://wa.me/?text={quote(wa_text)}",
                })

    # 2. Prazos e entregas pendentes da Agenda
    for ag in agenda:
        if ag.get("kind") not in {"prazo", "lembrete"} or ag.get("task_ref") in shown_refs:
            continue
        done = bool(ag.get("done"))
        iso = ag.get("date") or ""
        owner = (ag.get("participants") or "Você").strip() or "Você"
        deadline_raw = f"{iso.split('-')[2]}/{iso.split('-')[1]}" if len(iso) == 10 else "Sem data"
        if ag.get("time"):
            deadline_raw += f" {ag['time']}"
        wa_text = _build_whatsapp_followup(owner, ag.get("title", ""), "Agenda CPA", deadline_raw)
        items.append({
            "id": f"agenda::{ag['id']}",
            "source": "agenda",
            "source_label": "Prazo Agenda" if ag.get("kind") == "prazo" else "Lembrete",
            "meeting_id": ag.get("meeting_id") or "",
            "meeting_title": "Agenda Corporativa",
            "meeting_date": iso,
            "title": ag.get("title", ""),
            "owner": owner,
            "deadline": deadline_raw,
            "deadline_iso": iso,
            "urgency": _urgency_for_date(iso, done),
            "done": done,
            "whatsapp_text": wa_text,
            "whatsapp_url": f"https://wa.me/?text={quote(wa_text)}",
        })

    # Ordena: atrasadas -> hoje -> próximas -> abertas -> concluídas
    order = {"overdue": 0, "today": 1, "upcoming": 2, "open": 3, "done": 4}
    items.sort(key=lambda x: (order.get(x["urgency"], 3), x["deadline_iso"] or "9999-99-99"))

    owners = sorted({x["owner"] for x in items if x["owner"]})
    counts = {
        "total": len(items),
        "open": sum(1 for x in items if not x["done"]),
        "overdue": sum(1 for x in items if x["urgency"] == "overdue"),
        "today": sum(1 for x in items if x["urgency"] == "today"),
        "done": sum(1 for x in items if x["done"]),
    }
    return {"counts": counts, "owners": owners, "items": items}


def toggle_radar_item(item_id: str, done: bool) -> dict[str, Any]:
    if item_id.startswith("agenda::"):
        ag_id = item_id.split("agenda::", 1)[1]
        upd = update_agenda_item(ag_id, {"done": bool(done)})
        if not upd:
            raise FileNotFoundError("Item de agenda não encontrado.")
        return {"id": item_id, "done": bool(done)}

    for ag in list_agenda():
        if ag.get("task_ref") == item_id:
            update_agenda_item(ag["id"], {"done": bool(done)})

    done_map = _load_done_map()
    if done:
        done_map[item_id] = datetime.now().isoformat(timespec="seconds")
    else:
        done_map.pop(item_id, None)
    _save_done_map(done_map)
    return {"id": item_id, "done": bool(done)}
