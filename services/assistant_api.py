"""Rotas da AURA secretária: fechamento de reunião, POPs, rotina do dia e memória."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from config import AppConfig, load_config
from services import autostart, instance, memory, pops, routine
from services.closing import confirm_closing, propose_closing, task_ref
from services.dates_pt import parse_date_pt
from services.sharepoint_hub import save_minutes_to_sharepoint
from services.vaults import DEFAULT_VAULT_ID, get_vault, is_vault_encrypted
from storage import list_agenda, load_meeting, save_meeting

router = APIRouter()


def _get_meeting(meeting_id: str) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    return meeting


def _ai_error(what: str, exc: Exception) -> HTTPException:
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=f"{what}: {exc}")


# ─── Fechamento da reunião ───────────────────────────────────────────────────

class ClosingConfirmRequest(BaseModel):
    decisions: list[dict[str, Any]] = Field(default_factory=list)
    tasks: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)


def _resave_minutes(meeting: dict[str, Any], cfg: AppConfig) -> None:
    vid = meeting.get("vault_id", DEFAULT_VAULT_ID)
    has_text = bool((meeting.get("final_minutes") or {}).get("markdown"))
    if not (has_text and cfg.sharepoint_folder and cfg.sharepoint_auto_save) or is_vault_encrypted(vid):
        return
    try:
        save_minutes_to_sharepoint(cfg.sharepoint_folder, meeting, vault_label=(get_vault(vid) or {}).get("name", ""))
    except Exception:
        pass  # a pasta sincronizada pode estar fora do ar; a ata já está salva na AURA


@router.post("/api/meetings/{meeting_id}/closing")
async def api_propose_closing(meeting_id: str, redo: bool = False) -> dict[str, Any]:
    """Devolve o fechamento já conferido ou lê a reunião e propõe um novo."""
    meeting = _get_meeting(meeting_id)
    saved = meeting.get("closing")
    if saved and not redo:
        # A data pode ter sido remarcada na agenda depois da conferência
        by_ref = {a.get("task_ref"): a for a in list_agenda() if a.get("task_ref")}
        for row in [*saved["tasks"], *saved["events"]]:
            item = by_ref.get(task_ref(meeting_id, row["id"]))
            if item:
                row["date"], row["time"] = item.get("date") or "", item.get("time") or ""
        return saved
    try:
        proposal = await propose_closing(meeting, load_config())
    except Exception as exc:
        raise _ai_error("Não consegui ler os combinados", exc) from exc
    return proposal


@router.post("/api/meetings/{meeting_id}/closing/confirm")
async def api_confirm_closing(meeting_id: str, req: ClosingConfirmRequest) -> dict[str, Any]:
    meeting = _get_meeting(meeting_id)
    cfg = load_config()
    try:
        result = confirm_closing(meeting, req.model_dump(), cfg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    save_meeting(meeting)
    _resave_minutes(meeting, cfg)
    return result


# ─── Entrevista que vira POP ─────────────────────────────────────────────────

class PopCreateRequest(BaseModel):
    title: str
    person: str = ""


class PopAnswerRequest(BaseModel):
    answer: str = ""


class PopEditRequest(BaseModel):
    markdown: str


def _get_pop(pop_id: str) -> dict[str, Any]:
    try:
        return pops.load_pop(pop_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/pops")
async def api_list_pops() -> dict[str, Any]:
    return {"pops": pops.list_pops()}


@router.post("/api/pops")
async def api_create_pop(req: PopCreateRequest) -> dict[str, Any]:
    try:
        return pops.create_pop(req.title, req.person)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/pops/{pop_id}")
async def api_get_pop(pop_id: str) -> dict[str, Any]:
    return _get_pop(pop_id)


@router.delete("/api/pops/{pop_id}")
async def api_delete_pop(pop_id: str) -> dict[str, Any]:
    _get_pop(pop_id)
    pops.delete_pop(pop_id)
    return {"deleted": True}


@router.post("/api/pops/{pop_id}/answer")
async def api_answer_pop(pop_id: str, req: PopAnswerRequest) -> dict[str, Any]:
    _get_pop(pop_id)
    try:
        return await pops.answer_question(pop_id, req.answer, load_config())
    except Exception as exc:
        raise _ai_error("Sua resposta está salva, mas a próxima pergunta falhou", exc) from exc


@router.post("/api/pops/{pop_id}/generate")
async def api_generate_pop(pop_id: str) -> dict[str, Any]:
    _get_pop(pop_id)
    try:
        return await pops.generate_pop(pop_id, load_config())
    except Exception as exc:
        raise _ai_error("A entrevista está salva, mas não consegui montar o POP", exc) from exc


@router.patch("/api/pops/{pop_id}")
async def api_edit_pop(pop_id: str, req: PopEditRequest) -> dict[str, Any]:
    _get_pop(pop_id)
    try:
        return pops.edit_markdown(pop_id, req.markdown)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ─── Rotina do dia ───────────────────────────────────────────────────────────

class RescheduleRequest(BaseModel):
    id: str
    date: str


@router.get("/api/today")
async def api_today(vault_id: str = DEFAULT_VAULT_ID) -> dict[str, Any]:
    return routine.get_today(vault_id)


@router.post("/api/today/reschedule")
async def api_reschedule(req: RescheduleRequest) -> dict[str, Any]:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", req.date) or not parse_date_pt(req.date):
        raise HTTPException(status_code=400, detail="Data inválida.")
    try:
        return routine.reschedule(req.id, req.date)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ─── Programa neste PC: iniciar com o Windows e encerrar ─────────────────────

class AutostartRequest(BaseModel):
    enabled: bool


def _only_this_pc(request: Request) -> None:
    """Só a tela aberta neste PC. O cabeçalho próprio impede que outro site mande o comando pelo navegador."""
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1"} or request.headers.get("x-aura-local") != "1":
        raise HTTPException(status_code=403, detail="Isso só pode ser feito no PC onde a AURA está instalada.")


@router.get("/api/app/autostart")
async def api_get_autostart() -> dict[str, Any]:
    return {"supported": autostart.is_supported(), "enabled": autostart.is_enabled()}


@router.post("/api/app/autostart", dependencies=[Depends(_only_this_pc)])
async def api_set_autostart(req: AutostartRequest) -> dict[str, Any]:
    try:
        enabled = await asyncio.to_thread(autostart.set_enabled, req.enabled)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"supported": autostart.is_supported(), "enabled": enabled}


@router.post("/api/app/quit", dependencies=[Depends(_only_this_pc)])
async def api_quit() -> dict[str, Any]:
    if not instance.request_stop():
        raise HTTPException(status_code=400, detail="Em servidor, quem encerra a AURA é o TI.")
    return {"stopping": True}


# ─── Memória ─────────────────────────────────────────────────────────────────

class MemoryRequest(BaseModel):
    text: str


@router.get("/api/memory")
async def api_list_memory() -> dict[str, Any]:
    return {"facts": memory.list_facts()[::-1]}


@router.post("/api/memory")
async def api_add_memory(req: MemoryRequest) -> dict[str, Any]:
    try:
        return memory.add_fact(req.text, "você escreveu")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/api/memory/{fact_id}")
async def api_delete_memory(fact_id: str) -> dict[str, Any]:
    if not memory.delete_fact(fact_id):
        raise HTTPException(status_code=404, detail="Isso já não está na memória.")
    return {"deleted": True}
