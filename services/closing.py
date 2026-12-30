"""Fechamento da reunião: transforma a conversa em tarefas e compromissos que o usuário confere e confirma."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import quote

from config import AppConfig
from providers import get_provider
from services.dates_pt import format_date_br, parse_date_pt, parse_time_pt, to_ref_date
from services.preferences import get_merged_confidential_terms, load_preferences
from services.privacy_shield import PrivacyShield
from services.vaults import DEFAULT_VAULT_ID, get_vault, is_vault_encrypted
from storage import (
    create_agenda_item,
    delete_agenda_item,
    format_transcript_text,
    list_agenda,
    now_iso,
    update_agenda_item,
)

NO_OWNER = "A definir"
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

CLOSING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "status": {"type": "string", "enum": ["aprovada", "pendente", "revisitar"]},
                },
                "required": ["title", "status"],
            },
        },
        "tasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "task": {"type": "string"},
                    "owner": {"type": "string", "description": "Nome dito na reunião; vazio se ninguém assumiu"},
                    "deadline": {"type": "string", "description": "Prazo COMO FOI FALADO, ex.: 'até sexta'; vazio se não houve"},
                    "priority": {"type": "string", "enum": ["alta", "media", "baixa"]},
                    "evidence": {"type": "string", "description": "Trecho curto da fala que originou a tarefa"},
                },
                "required": ["task", "owner", "deadline", "priority", "evidence"],
            },
        },
        "events": {
            "type": "array",
            "description": "Próximas reuniões, visitas ou ligações combinadas",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "when": {"type": "string", "description": "Data e hora COMO FORAM FALADAS, ex.: 'terça às 10h'"},
                    "participants": {"type": "string"},
                },
                "required": ["title", "when"],
            },
        },
    },
    "required": ["decisions", "tasks", "events"],
}


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _is_mine(owner: str, user_name: str) -> bool:
    """Tarefa minha ou sem dono vai para a agenda; a dos outros fica só no Radar, para cobrança."""
    low = owner.strip().lower()
    if low in {"", NO_OWNER.lower(), "eu", "você", "voce"}:
        return True
    first = user_name.strip().lower().split()[:1]
    return bool(first) and first[0] in re.findall(r"\w+", low)


def _task_row(raw: dict[str, Any], ref, user_name: str) -> dict[str, Any] | None:
    task = str(raw.get("task") or "").strip()
    if not task:
        return None
    owner = str(raw.get("owner") or "").strip() or NO_OWNER
    deadline = str(raw.get("deadline") or "").strip()
    if deadline.lower() in {"a definir", "sem prazo", "não informado", "n/a"}:
        deadline = ""
    iso = parse_date_pt(deadline, ref)
    return {
        "id": str(raw.get("id") or _new_id("tsk")),
        "task": task,
        "owner": owner,
        "deadline_text": deadline,
        "date": iso,
        "time": parse_time_pt(deadline) if iso else "",
        "priority": str(raw.get("priority") or "media"),
        "evidence": str(raw.get("evidence") or "").strip()[:240],
        "to_agenda": bool(iso) and _is_mine(owner, user_name),
        "include": True,
    }


def _build_proposal(raw: dict[str, Any], meeting: dict[str, Any], cfg: AppConfig, source: str) -> dict[str, Any]:
    ref = to_ref_date(meeting.get("created_at", ""))
    user_name = load_preferences(cfg).identity.user_name
    tasks = [row for t in raw.get("tasks") or [] if isinstance(t, dict) and (row := _task_row(t, ref, user_name))]
    decisions = [
        {
            "id": str(d.get("id") or _new_id("res")),
            "title": str(d["title"]).strip(),
            "status": d.get("status") if d.get("status") in {"aprovada", "pendente", "revisitar"} else "pendente",
            "owner": str(d.get("owner") or ""),
            "deadline": str(d.get("deadline") or ""),
            "include": True,
        }
        for d in raw.get("decisions") or []
        if isinstance(d, dict) and str(d.get("title") or "").strip()
    ]
    events = []
    for e in raw.get("events") or []:
        if not isinstance(e, dict) or not str(e.get("title") or "").strip():
            continue
        when = str(e.get("when") or "").strip()
        events.append({
            "id": _new_id("evt"),
            "title": str(e["title"]).strip(),
            "when_text": when,
            "date": parse_date_pt(when, ref),
            "time": parse_time_pt(when),
            "participants": str(e.get("participants") or "").strip(),
            "include": True,
        })
    return {
        "status": "review",
        "source": source,
        "decisions": decisions,
        "tasks": tasks,
        "events": events,
        "generated_at": now_iso(),
    }


def _proposal_from_live(meeting: dict[str, Any], cfg: AppConfig) -> dict[str, Any]:
    live = meeting.get("live_analysis") or {}
    raw = {"decisions": live.get("resolutions") or [], "tasks": live.get("action_items") or [], "events": []}
    return _build_proposal(raw, meeting, cfg, "live_analysis")


async def propose_closing(meeting: dict[str, Any], cfg: AppConfig) -> dict[str, Any]:
    """Lê a reunião INTEIRA e propõe decisões, tarefas e próximos encontros. Nada é gravado na agenda aqui."""
    transcript = format_transcript_text(meeting)
    if not transcript.strip():
        raise ValueError("Ainda não há falas nesta reunião para fechar.")

    shield = PrivacyShield(cfg.privacy_shield_enabled, get_merged_confidential_terms(cfg))
    token_map: dict[str, str] = {}
    safe_title, _ = shield.redact(meeting.get("title", ""), token_map)
    safe_people, _ = shield.redact(meeting.get("participants", ""), token_map)
    safe_transcript, _ = shield.redact(transcript, token_map)

    prompt = f"""Extraia o que ficou combinado nesta reunião.

Título: {safe_title}
Participantes: {safe_people or "não informados"}

TRANSCRIÇÃO COMPLETA:
{safe_transcript}

REGRAS:
- Só entra o que foi REALMENTE dito. Não crie tarefa a partir de ideia solta nem sugira nada.
- Leia até o fim: os combinados finais costumam ser os mais importantes. Se algo mudou no meio, vale a última versão.
- Escreva a tarefa começando por verbo, curta e completa ("Enviar o orçamento ao cliente").
- "deadline" e "when": copie como foi falado. NÃO calcule a data.
- Se ninguém assumiu a tarefa, deixe "owner" vazio. Nunca adivinhe.
- Próxima reunião, visita ou ligação marcada vai em "events", não em "tasks"."""

    try:
        provider = get_provider(cfg, local_only=bool(meeting.get("local_only")))
        raw = await provider.generate_json(
            prompt=prompt,
            system_instruction="Você organiza os combinados de reuniões de trabalho em português do Brasil, com precisão e sem inventar.",
            schema=CLOSING_SCHEMA,
            deep=False,
        )
        return _build_proposal(shield.unmask_value(raw, token_map), meeting, cfg, "transcript")
    except Exception:
        # Sem IA disponível, ainda aproveita o que foi captado durante a gravação
        fallback = _proposal_from_live(meeting, cfg)
        if fallback["tasks"] or fallback["decisions"]:
            return fallback
        raise


def _clean_date(value: Any) -> str:
    txt = str(value or "").strip()
    return txt if _ISO_DATE.match(txt) and parse_date_pt(txt) else ""


def _clean_time(value: Any) -> str:
    txt = str(value or "").strip()[:5]
    return txt if _HHMM.match(txt) else ""


def task_ref(meeting_id: str, task_id: str) -> str:
    return f"act::{meeting_id}::{task_id}"


def _deadline_label(task: dict[str, Any]) -> str:
    if not task["date"]:
        return task.get("deadline_text") or ""
    return " ".join(x for x in [format_date_br(task["date"]), task["time"]] if x)


def _plan_table(tasks: list[dict[str, Any]]) -> str:
    def cell(value: str) -> str:
        return (value or "—").replace("|", "/").replace("\n", " ")

    lines = ["## Plano de Ação", "| Ação | Responsável | Prazo | Prioridade |", "| :--- | :--- | :--- | :--- |"]
    lines += [f"| {cell(t['task'])} | {cell(t['owner'])} | {cell(_deadline_label(t))} | {cell(t['priority'])} |" for t in tasks]
    return "\n".join(lines) if tasks else "## Plano de Ação\nNenhuma tarefa combinada."


def replace_plan_section(markdown: str, tasks: list[dict[str, Any]]) -> str:
    """Troca só a seção Plano de Ação da ata pelo que foi conferido; o resto do texto fica intacto."""
    table = _plan_table(tasks)
    pattern = re.compile(r"^##\s*Plano de A[çc][ãa]o.*?(?=^#{1,2}\s|\Z)", re.IGNORECASE | re.MULTILINE | re.DOTALL)
    if pattern.search(markdown):
        return pattern.sub(lambda _: table + "\n\n", markdown, count=1).rstrip()
    return f"{markdown.rstrip()}\n\n{table}".strip()


def apply_confirmed_closing(meeting: dict[str, Any], minutes: dict[str, Any]) -> dict[str, Any]:
    """Se o usuário já conferiu o fechamento, a conferência dele manda na ata (mesmo que ela seja refeita)."""
    closing = meeting.get("closing") or {}
    if closing.get("status") != "confirmed":
        return minutes
    tasks = closing["tasks"]
    minutes["action_items"] = [
        {
            "id": t["id"],
            "task": t["task"],
            "owner": t["owner"],
            "deadline": _deadline_label(t),
            "deadline_iso": t["date"],
            "priority": t["priority"],
        }
        for t in tasks
    ]
    minutes["resolutions"] = [
        {k: d[k] for k in ("id", "title", "status", "owner", "deadline")} for d in closing["decisions"]
    ]
    if minutes.get("markdown"):
        minutes["markdown"] = replace_plan_section(minutes["markdown"], tasks)
    return minutes


def build_owner_messages(meeting_title: str, tasks: list[dict[str, Any]], user_name: str = "") -> list[dict[str, Any]]:
    """Uma mensagem de WhatsApp por responsável, pronta para o usuário revisar e enviar."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for t in tasks:
        if not _is_mine(t["owner"], user_name):
            grouped.setdefault(t["owner"], []).append(t)
    out = []
    for owner, items in grouped.items():
        lines = [f"Oi, {owner}! Tudo bem? Da reunião \"{meeting_title}\" ficou com você:"]
        for t in items:
            due = _deadline_label(t)
            lines.append(f"• {t['task']}" + (f" (prazo: {due})" if due else ""))
        lines.append("Está certo assim? Qualquer coisa me avisa. Obrigado!")
        text = "\n".join(lines)
        out.append({"owner": owner, "count": len(items), "text": text, "url": f"https://wa.me/?text={quote(text)}"})
    return out


def _sync_agenda(meeting: dict[str, Any], tasks: list[dict[str, Any]], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cria ou atualiza os itens deste fechamento. Repetir a confirmação não duplica nada."""
    vid = meeting.get("vault_id") or DEFAULT_VAULT_ID
    secret = is_vault_encrypted(vid)
    vault_name = (get_vault(vid) or {}).get("name", "protegido")
    prefix = f"act::{meeting['id']}::"
    existing = {a["task_ref"]: a for a in list_agenda() if (a.get("task_ref") or "").startswith(prefix)}
    wanted: dict[str, dict[str, Any]] = {}
    for t in tasks:
        if t["to_agenda"] and t["date"]:
            wanted[task_ref(meeting["id"], t["id"])] = {
                "title": t["task"], "date": t["date"], "time": t["time"], "kind": "prazo", "participants": t["owner"],
            }
    for e in events:
        if e["date"]:
            wanted[task_ref(meeting["id"], e["id"])] = {
                "title": e["title"], "date": e["date"], "time": e["time"], "kind": "reuniao", "participants": e["participants"],
            }

    saved = []
    for ref, data in wanted.items():
        if secret:
            # A agenda não é criptografada: nada do conteúdo do cofre pode aparecer nela
            data |= {"title": f"Pendência do cofre {vault_name}", "participants": ""}
        if ref in existing:
            saved.append(update_agenda_item(existing[ref]["id"], data))
        else:
            notes = "" if secret else f"Combinado na reunião \"{meeting.get('title', '')}\""
            saved.append(create_agenda_item(**data, notes=notes, lens=meeting.get("lens") or "", discreet=secret, task_ref=ref))
    for ref, item in existing.items():
        if ref not in wanted:
            delete_agenda_item(item["id"])
    return [s for s in saved if s]


def confirm_closing(meeting: dict[str, Any], payload: dict[str, Any], cfg: AppConfig) -> dict[str, Any]:
    """Grava o que o usuário conferiu: Radar, agenda, ata e mensagens. Quem chama salva a reunião."""
    def kept(rows: Any) -> list[dict[str, Any]]:
        return [r for r in rows or [] if isinstance(r, dict) and r.get("include", True)]

    tasks = [
        {
            "id": str(t.get("id") or _new_id("tsk")),
            "task": str(t["task"]).strip(),
            "owner": str(t.get("owner") or "").strip() or NO_OWNER,
            "deadline_text": str(t.get("deadline_text") or "").strip(),
            "date": _clean_date(t.get("date")),
            "time": _clean_time(t.get("time")),
            "priority": t.get("priority") if t.get("priority") in {"alta", "media", "baixa"} else "media",
            "evidence": str(t.get("evidence") or "")[:240],
            "to_agenda": bool(t.get("to_agenda")),
            "include": True,
        }
        for t in kept(payload.get("tasks"))
        if str(t.get("task") or "").strip()
    ]
    events = [
        {
            "id": str(e.get("id") or _new_id("evt")),
            "title": str(e["title"]).strip(),
            "when_text": str(e.get("when_text") or ""),
            "date": _clean_date(e.get("date")),
            "time": _clean_time(e.get("time")),
            "participants": str(e.get("participants") or "").strip(),
            "include": True,
        }
        for e in kept(payload.get("events"))
        if str(e.get("title") or "").strip()
    ]
    if missing := [e["title"] for e in events if not e["date"]]:
        raise ValueError(f"Falta a data de: {', '.join(missing)}. Preencha ou desmarque.")
    decisions = [
        {
            "id": str(d.get("id") or _new_id("res")),
            "title": str(d["title"]).strip(),
            "status": d.get("status") if d.get("status") in {"aprovada", "pendente", "revisitar"} else "pendente",
            "owner": str(d.get("owner") or ""),
            "deadline": str(d.get("deadline") or ""),
            "include": True,
        }
        for d in kept(payload.get("decisions"))
        if str(d.get("title") or "").strip()
    ]

    agenda = _sync_agenda(meeting, tasks, events)
    meeting["closing"] = {
        "status": "confirmed",
        "tasks": tasks,
        "events": events,
        "decisions": decisions,
        "confirmed_at": datetime.now().isoformat(timespec="seconds"),
    }
    meeting["final_minutes"] = apply_confirmed_closing(meeting, meeting.get("final_minutes") or {})
    user_name = load_preferences(cfg).identity.user_name
    return {
        "closing": meeting["closing"],
        "final_minutes": meeting["final_minutes"],
        "agenda_count": len(agenda),
        "messages": build_owner_messages(meeting.get("title", "Reunião"), tasks, user_name),
    }
