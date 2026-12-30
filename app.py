"""CPA Copilot — Servidor FastAPI principal (HTTP PC + HTTPS móvel QR Code)."""

from __future__ import annotations

import asyncio
import os
import re
import socket
import tempfile
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import ensure_dirs, load_config, mask_secret, save_config
from providers import get_provider, test_single_provider
from providers.gemini_provider import GeminiProvider
from services.audio_pipeline import (
    deduplicate_overlap_text,
    strip_whisper_hallucinations,
    wav_has_speech,
)
from services.tts_engine import (
    TTS_VOICES_PTBR,
    split_sentences,
    synthesize_speech,
)
from services.voiceprints import (
    delete_voiceprint,
    enroll_voiceprint,
    format_offset_mmss,
    get_segment_clip_path,
    identify_speaker_3_layers,
    list_voiceprints_public,
    save_segment_clip_wav,
)
from services.preferences import (
    AI_PRESETS,
    apply_preset_to_preferences,
    get_lens_map,
    load_preferences,
    mask_preferences_for_api,
    reset_preferences,
    save_preferences,
    update_preferences_from_dict,
)
from services.auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    check_rate_limit,
    clear_failed_attempts,
    create_session_token,
    is_auth_enabled,
    is_https_request,
    is_request_authenticated,
    record_failed_attempt,
    server_password_problem,
    verify_password,
)
from services import instance
from services.assistant_api import router as assistant_router
from services.aura_home import (
    append_home_message,
    clear_home_chat,
    get_home_snapshot,
    interact_with_aura,
)
from services.auto_flow import get_auto_flow_events, run_auto_flow_watcher, scan_inbox_once
from services.backup_service import export_safe_backup_zip, import_safe_backup_zip
from services.a2a_protocol import export_blind_free_busy, negotiate_common_slots
from services.copilot_engine import (
    MEETING_LENSES,
    analyze_live_meeting,
    ask_copilot,
    generate_deliverable,
    generate_final_minutes,
    generate_private_for_me_briefing,
    list_available_models,
    test_provider_connection,
)
from services.mesh_rooms import (
    build_meeting_bundle,
    create_meet_room,
    get_meet_room,
    list_meet_rooms,
)
from services.doc_parser import extract_document_text
from services.knowledge_base import (
    ask_knowledge_base,
    delete_knowledge_upload,
    list_knowledge_docs,
    save_knowledge_upload,
    start_background_sync,
)
from services.live_transcribe import GeminiLiveTranscriber
from services.live_voice_assistant import GeminiLiveVoiceAssistant
from services.live_translate import GeminiLiveTranslator
from services.mobile_session import get_or_create_mobile_token, rotate_mobile_token, verify_mobile_token
from services.network_lan import ensure_local_https_cert, get_lan_ip, make_qr_svg
from services.thinking import think
from services.notifier import APP_URL, run_agenda_notifier_loop, send_windows_notification
from services.radar import get_radar_snapshot, toggle_radar_item
from services.trello_bridge import (
    add_comment as trello_add_comment,
    attach_file_to_card as trello_attach_file,
    create_card as trello_create_card,
    list_board_lists as trello_list_board_lists,
    move_card as trello_move_card,
    search_cards as trello_search_cards,
    test_trello_connection,
)
from services.usage_tracker import get_usage_summary, reset_usage
from services.vision_reader import analyze_image_bytes
from services.sharepoint_hub import (
    CLIPS_DIR,
    IMAGE_EXTS,
    add_image_clip,
    add_text_clip,
    copy_clip_to_clipboard,
    copy_image_to_windows_clipboard,
    copy_text_to_windows_clipboard,
    delete_quick_clip,
    ensure_sharepoint_structure,
    get_clip_by_id,
    list_quick_clips,
    move_to_processed,
    open_in_explorer,
    pick_windows_folder,
    resolve_safe_file,
    save_deliverable_to_sharepoint,
    save_minutes_to_sharepoint,
    scan_sharepoint,
)
from services.vaults import (
    DEFAULT_VAULT_ID,
    VaultLockedError,
    create_vault,
    delete_vault,
    enable_vault_encryption,
    get_vault,
    is_vault_encrypted,
    list_vaults,
    lock_all_vaults,
    lock_vault,
    unlock_vault,
)
from storage import (
    add_meeting_attachment,
    count_meetings_by_vault,
    create_agenda_item,
    create_meeting,
    delete_agenda_item,
    delete_meeting,
    delete_meeting_attachment,
    delete_transcript_segment,
    export_minutes_markdown,
    get_agenda_item,
    get_meeting_audio_path,
    get_meeting_disk_preview,
    list_agenda,
    list_meetings,
    load_meeting,
    move_meeting_to_vault,
    read_meeting_audio_bytes,
    reencrypt_vault_meetings,
    rename_speaker_in_meeting,
    save_meeting,
    save_meeting_audio,
    update_agenda_item,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

ensure_dirs()

# Estado em runtime das portas ativas (preenchido na inicialização)
RUNTIME_NETWORK: dict[str, Any] = {
    "http_port": 8790,
    "https_port": None,
    "lan_ip": get_lan_ip(),
}

try:
    app = FastAPI(
        title="AURA Corporativo (CPA)",
        version="2.2.0",
        telemetry={"tracing": False, "metrics": False, "logs": False},
    )
except TypeError:
    app = FastAPI(title="AURA Corporativo (CPA)", version="2.2.0")

app.include_router(assistant_router)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _is_server_mode() -> bool:
    return (
        os.getenv("AURA_HEADLESS", "0") == "1"
        or os.getenv("AURA_SERVER_MODE", "0") == "1"
        or bool(os.getenv("RENDER", "").strip())
    )


_PUBLIC_API_PATHS = {
    "/api/health",
    "/api/auth/status",
    "/api/auth/login",
    "/api/auth/logout",
}


@app.middleware("http")
async def auth_and_cache_middleware(request: Request, call_next):
    path = request.url.path
    if is_auth_enabled() and path.startswith("/api/") and path not in _PUBLIC_API_PATHS:
        mobile_tok = request.headers.get("x-mobile-token") or request.query_params.get("t")
        if not is_request_authenticated(request) and not verify_mobile_token(mobile_tok):
            return JSONResponse(
                status_code=401,
                content={"detail": "Autenticação necessária.", "auth_required": True},
            )

    response = await call_next(request)
    # Cabeçalhos corporativos de segurança HTTP
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), payment=(), usb=()")
    if path in {"/", "/mobile", "/sw.js", "/manifest.webmanifest"} or path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    if path == "/sw.js":
        response.headers["Service-Worker-Allowed"] = "/"
    return response


@app.exception_handler(VaultLockedError)
async def vault_locked_handler(request: Request, exc: VaultLockedError) -> JSONResponse:
    return JSONResponse(
        status_code=423,
        content={"detail": str(exc), "vault_locked": True, "vault_id": exc.vault_id},
    )


# ─── Schemas ─────────────────────────────────────────────────────────────────

class CreateMeetingRequest(BaseModel):
    title: str = ""
    mode: str = "presencial"
    participants: str = ""
    lens: str | None = None
    local_only: bool = False
    vault_id: str = DEFAULT_VAULT_ID


class UpdateMeetingRequest(BaseModel):
    title: str | None = None
    mode: str | None = None
    participants: str | None = None
    lens: str | None = None
    local_only: bool | None = None
    vault_id: str | None = None


class CreateVaultRequest(BaseModel):
    name: str
    description: str = ""
    default_lens: str = "solucoes_digitais"
    encrypted: bool = False
    password: str = ""


class VaultPasswordRequest(BaseModel):
    password: str


class TranscriptSegmentRequest(BaseModel):
    speaker: str = "Sala"
    text: str
    source: str = "manual"


class RenameSpeakerRequest(BaseModel):
    old_name: str
    new_name: str


class AnalyzeRequest(BaseModel):
    focus: str = ""


class ReprocessRequest(BaseModel):
    focus: str = ""
    retranscribe_audio: bool = False


class MinutesEditRequest(BaseModel):
    markdown: str


class ResolutionStatusRequest(BaseModel):
    status: str  # aprovada | pendente | revisitar


class ChatRequest(BaseModel):
    question: str


class AuraInteractRequest(BaseModel):
    message: str
    vault_id: str = DEFAULT_VAULT_ID
    meeting_id: str = ""
    mode: str = ""  # "" conversa e ações | "think" pensar junto | "think_close" fechar o plano


class RadarToggleRequest(BaseModel):
    done: bool


class KnowledgeAskRequest(BaseModel):
    question: str


class KnowledgeFolderRequest(BaseModel):
    folder: str = ""
    pick: bool = False


class VisionSaveFlowchartRequest(BaseModel):
    title: str
    summary: str = ""
    mermaid_code: str
    extracted_text: str = ""
    vault_id: str = DEFAULT_VAULT_ID


class DeliverableRequest(BaseModel):
    kind: str  # flowchart | raci | followup


class AgendaCreateRequest(BaseModel):
    title: str
    date: str = ""
    time: str = ""
    kind: str = "reuniao"
    participants: str = ""
    notes: str = ""
    lens: str = "solucoes_digitais"
    meeting_id: str | None = None
    discreet: bool = False


class AgendaUpdateRequest(BaseModel):
    title: str | None = None
    date: str | None = None
    time: str | None = None
    kind: str | None = None
    participants: str | None = None
    notes: str | None = None
    lens: str | None = None
    meeting_id: str | None = None
    discreet: bool | None = None
    done: bool | None = None


class ConfigUpdateRequest(BaseModel):
    ai_provider: str | None = None
    gemini_api_key: str | None = None
    gemini_live_model: str | None = None
    gemini_deep_model: str | None = None
    gemini_transcribe_model: str | None = None
    gemini_live_transcribe_model: str | None = None
    claude_api_key: str | None = None
    claude_model: str | None = None
    openai_compat_base_url: str | None = None
    openai_compat_api_key: str | None = None
    openai_compat_model: str | None = None
    live_transcription_mode: str | None = None
    default_lens: str | None = None
    auto_analyze_interval_sec: int | None = None
    privacy_shield_enabled: bool | None = None
    custom_confidential_terms: list[str] | None = None
    mobile_https_enabled: bool | None = None
    company_context: str | None = None
    export_folder: str | None = None
    sharepoint_folder: str | None = None
    sharepoint_auto_save: bool | None = None
    sharepoint_auto_flow: bool | None = None
    trello_api_key: str | None = None
    trello_token: str | None = None
    trello_board_id: str | None = None
    trello_default_list_id: str | None = None


class TrelloCreateCardRequest(BaseModel):
    name: str
    desc: str = ""
    list_id: str = ""
    clip_id: str = ""


class TrelloCommentRequest(BaseModel):
    text: str


class TrelloMoveRequest(BaseModel):
    list_id: str


class SharePointSetupRequest(BaseModel):
    folder: str
    auto_save: bool = True


class SharePointImportRequest(BaseModel):
    rel_path: str
    meeting_id: str | None = None
    create_new_meeting: bool = False
    move_after: bool = True


class SharePointOpenRequest(BaseModel):
    subfolder: str = ""


class SharePointSaveDeliverableRequest(BaseModel):
    kind: str
    svg_content: str = ""


class SharePointCopyRequest(BaseModel):
    rel_path: str


class QuickClipTextRequest(BaseModel):
    text: str
    auto_copy: bool = True


class LoginRequest(BaseModel):
    password: str


# ─── Rotas Base, PWA, Autenticação & Rede ────────────────────────────────────

@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/manifest.webmanifest")
async def pwa_manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
async def pwa_service_worker() -> FileResponse:
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")


@app.post("/share-target")
async def pwa_share_target(
    request: Request,
    title: str = Form(default=""),
    text: str = Form(default=""),
    url: str = Form(default=""),
    file: UploadFile | None = File(default=None),
) -> RedirectResponse:
    """Recebe áudio, foto, PDF ou texto compartilhado direto do WhatsApp (Android PWA Share Target)."""
    if is_auth_enabled() and not is_request_authenticated(request):
        return RedirectResponse(url="/?auth_needed=1", status_code=303)

    if file and file.filename:
        try:
            await api_aura_upload(file=file, vault_id=DEFAULT_VAULT_ID, meeting_id="", instruction=text or title)
            return RedirectResponse(url="/?shared=file", status_code=303)
        except Exception:
            pass

    combined = " ".join(x.strip() for x in (title, text, url) if x and x.strip()).strip()
    if combined:
        cfg = load_config()
        try:
            await interact_with_aura(combined, vault_id=DEFAULT_VAULT_ID, current_meeting_id="", cfg=cfg)
        except Exception:
            append_home_message("user", combined)
            append_home_message("aura", "Recebi o conteúdo compartilhado do WhatsApp!")
        return RedirectResponse(url="/?shared=text", status_code=303)

    return RedirectResponse(url="/", status_code=303)


@app.get("/api/auth/status")
async def api_auth_status(request: Request) -> dict[str, Any]:
    return {
        "auth_enabled": is_auth_enabled(),
        "authenticated": is_request_authenticated(request),
        "server_mode": _is_server_mode(),
        "is_windows": os.name == "nt",
    }


@app.post("/api/auth/login")
async def api_auth_login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    if not is_auth_enabled():
        return {"authenticated": True, "auth_enabled": False}

    client_ip = (
        (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    allowed, retry_after = check_rate_limit(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Muitas tentativas incorretas. Aguarde {retry_after}s para tentar novamente.",
        )

    if not verify_password(req.password):
        record_failed_attempt(client_ip)
        raise HTTPException(status_code=401, detail="Senha incorreta.")

    clear_failed_attempts(client_ip)
    token = create_session_token()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_https_request(request),
        path="/",
    )
    return {"authenticated": True, "auth_enabled": True}


@app.post("/api/auth/logout")
async def api_auth_logout(response: Response) -> dict[str, Any]:
    lock_all_vaults()
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"authenticated": False, "auth_enabled": is_auth_enabled()}


@app.get("/api/health")
async def health(request: Request) -> dict[str, Any]:
    auth_on = is_auth_enabled()
    if auth_on and not is_request_authenticated(request):
        return {
            "status": "ok",
            "auth_enabled": True,
            "server_mode": _is_server_mode(),
            "code_stamp": instance.CODE_STAMP,
        }
    cfg = load_config()
    return {
        "status": "ok",
        "provider": cfg.ai_provider,
        "has_gemini_key": bool(cfg.gemini_api_key),
        "has_claude_key": bool(cfg.claude_api_key),
        "privacy_shield_enabled": cfg.privacy_shield_enabled,
        "https_active": RUNTIME_NETWORK["https_port"] is not None,
        "auth_enabled": auth_on,
        "server_mode": _is_server_mode(),
        "code_stamp": instance.CODE_STAMP,
    }


@app.get("/api/lenses")
async def api_lenses() -> list[dict[str, str]]:
    lens_map = get_lens_map()
    return [
        {"id": k, "label": v["label"], "description": v.get("description", "")}
        for k, v in lens_map.items()
    ]


@app.get("/mobile")
async def serve_mobile(request: Request, t: str = "") -> FileResponse:
    """Rota dedicada mobile-first (1 mão / thumb-zone) pareada via QR Code com token de sessão."""
    resp = FileResponse(str(STATIC_DIR / "mobile.html"))
    if t and verify_mobile_token(t):
        if is_auth_enabled():
            resp.set_cookie(
                key=SESSION_COOKIE_NAME,
                value=create_session_token(),
                httponly=True,
                samesite="lax",
                secure=is_https_request(request),
                max_age=SESSION_TTL_SECONDS,
            )
    return resp


@app.get("/api/network/mobile")
async def api_mobile_connect(request: Request) -> dict[str, Any]:
    public_url = os.getenv("AURA_PUBLIC_URL", "").strip().rstrip("/")
    server_mode = _is_server_mode()
    lan_ip = get_lan_ip()
    RUNTIME_NETWORK["lan_ip"] = lan_ip
    https_port = RUNTIME_NETWORK.get("https_port")
    http_port = RUNTIME_NETWORK.get("http_port", 8790)

    if public_url:
        base_url = public_url
        protocol = "https" if public_url.startswith("https://") else "http"
    elif server_mode:
        proto = "https" if is_https_request(request) else request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or f"{lan_ip}:{http_port}"
        base_url = f"{proto}://{host}".rstrip("/")
        protocol = proto
    elif https_port:
        base_url = f"https://{lan_ip}:{https_port}"
        protocol = "https"
    else:
        base_url = f"http://{lan_ip}:{http_port}"
        protocol = "http"

    tok_info = get_or_create_mobile_token()
    mobile_url = f"{base_url}/mobile?t={tok_info['token']}"

    qr_svg = ""
    try:
        qr_svg = make_qr_svg(mobile_url)
    except Exception:
        qr_svg = ""

    return {
        "lan_ip": lan_ip,
        "url": mobile_url,
        "base_url": base_url,
        "protocol": protocol,
        "https_port": https_port,
        "http_port": http_port,
        "token_ttl_hours": tok_info["ttl_hours"],
        "server_mode": server_mode or bool(public_url),
        "qr_svg": qr_svg,
    }


@app.post("/api/network/mobile/rotate")
async def api_mobile_rotate(request: Request) -> dict[str, Any]:
    """Revoga o QR Code anterior e gera um novo token de pareamento móvel."""
    rotate_mobile_token()
    return await api_mobile_connect(request)


# ─── Configurações & Provedores ──────────────────────────────────────────────

@app.get("/api/config")
async def get_config() -> dict[str, Any]:
    cfg = load_config()
    data = cfg.model_dump()
    data["gemini_api_key_masked"] = mask_secret(cfg.gemini_api_key)
    data["claude_api_key_masked"] = mask_secret(cfg.claude_api_key)
    data["trello_api_key_masked"] = mask_secret(cfg.trello_api_key)
    data["trello_token_masked"] = mask_secret(cfg.trello_token)
    data["has_gemini_key"] = bool(cfg.gemini_api_key)
    data["has_claude_key"] = bool(cfg.claude_api_key)
    data["has_trello"] = bool(cfg.trello_api_key and cfg.trello_token)
    data["gemini_api_key"] = ""
    data["claude_api_key"] = ""
    data["trello_api_key"] = ""
    data["trello_token"] = ""
    return data


@app.get("/api/usage")
async def api_usage_summary() -> dict[str, Any]:
    return get_usage_summary()


@app.post("/api/usage/reset")
async def api_usage_reset() -> dict[str, Any]:
    return reset_usage()


@app.post("/api/notifications/test")
async def api_test_notification() -> dict[str, Any]:
    sent = await asyncio.to_thread(
        send_windows_notification,
        "AURA 2 CORP · Notificações ativas",
        "Seus lembretes da Agenda aparecerão aqui antes e no horário exato.",
    )
    return {"windows_sent": sent}


@app.get("/api/backup/export")
async def api_backup_export() -> Response:
    raw_zip, filename = await asyncio.to_thread(export_safe_backup_zip)
    return Response(
        content=raw_zip,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/backup/import")
async def api_backup_import(file: UploadFile = File(...)) -> dict[str, Any]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Arquivo de backup vazio.")
    try:
        return await asyncio.to_thread(import_safe_backup_zip, content)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Backup inválido: {exc}") from exc


@app.post("/api/config")
async def update_config(payload: ConfigUpdateRequest) -> dict[str, Any]:
    cfg = load_config()
    updates = payload.model_dump(exclude_none=True)

    for key, val in updates.items():
        if key in {"gemini_api_key", "claude_api_key", "trello_api_key", "trello_token"}:
            cleaned = str(val).strip()
            if cleaned and "••••" not in cleaned:
                setattr(cfg, key, cleaned)
        else:
            setattr(cfg, key, val)

    save_config(cfg)
    return await get_config()


# ─── Integração Trello (Criar, Buscar, Comentar, Mover & Anexar) ────────────

@app.post("/api/trello/test")
async def api_trello_test() -> dict[str, Any]:
    cfg = load_config()
    try:
        return await test_trello_connection(cfg.trello_api_key, cfg.trello_token)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Falha ao conectar no Trello: {exc}") from exc


@app.get("/api/trello/boards/{board_id}/lists")
async def api_trello_board_lists(board_id: str) -> list[dict[str, Any]]:
    cfg = load_config()
    try:
        return await trello_list_board_lists(cfg.trello_api_key, cfg.trello_token, board_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/trello/cards")
async def api_trello_cards(q: str = "") -> list[dict[str, Any]]:
    cfg = load_config()
    try:
        return await trello_search_cards(
            cfg.trello_api_key,
            cfg.trello_token,
            query=q,
            board_id=cfg.trello_board_id,
        )
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/trello/cards")
async def api_trello_create_card(req: TrelloCreateCardRequest) -> dict[str, Any]:
    cfg = load_config()
    target_list = (req.list_id or cfg.trello_default_list_id or "").strip()
    try:
        card = await trello_create_card(
            cfg.trello_api_key,
            cfg.trello_token,
            list_id=target_list,
            name=req.name,
            desc=req.desc,
        )
        # Se veio com clip_id (ex.: foto da Visão AURA), anexa a foto automaticamente no cartão!
        if req.clip_id:
            clip = get_clip_by_id(req.clip_id)
            if clip and clip.get("kind") == "image" and clip.get("stored_name"):
                img_path = CLIPS_DIR / clip["stored_name"]
                if img_path.is_file():
                    await trello_attach_file(
                        cfg.trello_api_key,
                        cfg.trello_token,
                        card_id=card["id"],
                        filename=clip.get("filename") or img_path.name,
                        content=img_path.read_bytes(),
                        mime_type="image/png" if img_path.suffix.lower() == ".png" else "image/jpeg",
                    )
                    card["attached_image"] = True
        return card
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/trello/cards/{card_id}/comment")
async def api_trello_comment(card_id: str, req: TrelloCommentRequest) -> dict[str, Any]:
    cfg = load_config()
    try:
        return await trello_add_comment(cfg.trello_api_key, cfg.trello_token, card_id, req.text)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/trello/cards/{card_id}/move")
async def api_trello_move(card_id: str, req: TrelloMoveRequest) -> dict[str, Any]:
    cfg = load_config()
    try:
        return await trello_move_card(cfg.trello_api_key, cfg.trello_token, card_id, req.list_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/trello/cards/{card_id}/attach")
async def api_trello_attach(card_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    cfg = load_config()
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Arquivo vazio.")
    try:
        return await trello_attach_file(
            cfg.trello_api_key,
            cfg.trello_token,
            card_id=card_id,
            filename=file.filename or "anexo.bin",
            content=content,
            mime_type=file.content_type or "application/octet-stream",
        )
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/providers/test")
async def api_test_provider() -> dict[str, Any]:
    cfg = load_config()
    try:
        return await test_provider_connection(cfg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao conectar: {exc}") from exc


@app.post("/api/providers/test/{provider_id}")
async def api_test_single_provider(provider_id: str) -> dict[str, Any]:
    cfg = load_config()
    try:
        return await test_single_provider(provider_id, cfg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao testar {provider_id}: {exc}") from exc


@app.get("/api/preferences")
async def api_get_preferences() -> dict[str, Any]:
    cfg = load_config()
    prefs = load_preferences(cfg)
    return mask_preferences_for_api(prefs)


@app.put("/api/preferences")
async def api_put_preferences(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        updated = update_preferences_from_dict(payload)
        return mask_preferences_for_api(updated)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Preferências inválidas: {exc}") from exc


@app.post("/api/preferences/reset")
async def api_reset_preferences(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    section = str((payload or {}).get("section") or "all").strip().lower()
    updated = reset_preferences(section=section)
    return mask_preferences_for_api(updated)


@app.post("/api/preferences/apply-preset")
async def api_apply_preset(payload: dict[str, Any]) -> dict[str, Any]:
    preset_id = str((payload or {}).get("preset") or "").strip()
    if preset_id not in AI_PRESETS:
        raise HTTPException(status_code=400, detail=f"Preset inválido: {preset_id}")
    prefs = load_preferences()
    prefs = apply_preset_to_preferences(prefs, preset_id)
    save_preferences(prefs)
    return mask_preferences_for_api(prefs)


class TtsSynthesizeRequest(BaseModel):
    text: str
    voice: str | None = None
    speed: float | None = None
    provider: str | None = None
    local_only: bool = False


@app.get("/api/tts/voices")
async def api_tts_voices() -> dict[str, Any]:
    cfg = load_config()
    prefs = load_preferences(cfg)
    return {
        "provider": prefs.ai.tts_provider,
        "voice": prefs.ai.tts_voice,
        "speed": prefs.ai.tts_speed,
        "voices": TTS_VOICES_PTBR,
    }


@app.post("/api/tts/split")
async def api_tts_split(payload: dict[str, Any]) -> dict[str, Any]:
    raw_text = str((payload or {}).get("text") or "")
    return {"sentences": split_sentences(raw_text)}


@app.post("/api/tts/synthesize")
async def api_tts_synthesize(req: TtsSynthesizeRequest) -> Response:
    cfg = load_config()
    prefs = load_preferences(cfg)
    try:
        res = await synthesize_speech(
            req.text,
            cfg,
            prefs,
            voice=req.voice,
            speed=req.speed,
            provider=req.provider,
            force_local_only=bool(req.local_only),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Erro ao sintetizar voz: {exc}") from exc

    if res.get("use_browser_tts"):
        return JSONResponse(
            {
                "use_browser_tts": True,
                "clean_text": res.get("clean_text", ""),
                "speed": res.get("speed", prefs.ai.tts_speed),
                "provider_used": res.get("provider_used", "local_tts"),
                "voice_used": res.get("voice_used", "browser-pt-BR"),
            }
        )
    return Response(
        content=res["audio_bytes"],
        media_type=res.get("media_type", "audio/mpeg"),
        headers={
            "X-TTS-Provider": str(res.get("provider_used", "")),
            "X-TTS-Voice": str(res.get("voice_used", "")),
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/tts/test")
async def api_tts_test(payload: dict[str, Any] | None = None) -> Response:
    body = payload or {}
    cfg = load_config()
    prefs = load_preferences(cfg)
    name = (prefs.identity.name or "AURA").strip()
    user_part = f", {prefs.identity.user_name.strip()}" if prefs.identity.user_name.strip() else ""
    sample_text = (
        f"Olá{user_part}! Eu sou a {name} do Grupo CPA. "
        "Minha voz natural está configurada e pronta para acompanhar suas reuniões."
    )
    req = TtsSynthesizeRequest(
        text=str(body.get("text") or sample_text),
        voice=body.get("voice") or None,
        speed=float(body["speed"]) if body.get("speed") is not None else None,
        provider=body.get("provider") or None,
        local_only=bool(body.get("local_only", False)),
    )
    return await api_tts_synthesize(req)


# ─── Perfis Vocais Locais (Identificação em 3 Camadas · Opt-in LGPD) ─────────


@app.get("/api/voiceprints")
async def api_list_voiceprints() -> dict[str, Any]:
    return {"voiceprints": list_voiceprints_public()}


@app.post("/api/voiceprints/enroll")
async def api_enroll_voiceprint(
    name: str = Form(...),
    role: str = Form(""),
    consent_given: str = Form("false"),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    consent_ok = str(consent_given).strip().lower() in ("1", "true", "yes", "sim", "on")
    content = await file.read()
    try:
        profile = enroll_voiceprint(
            name=name,
            role=role,
            wav_bytes=content,
            consent_given=consent_ok,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao cadastrar voz local: {exc}") from exc
    return {"enrolled": True, "voiceprint": profile}


@app.delete("/api/voiceprints/{vp_id}")
async def api_delete_voiceprint(vp_id: str) -> dict[str, Any]:
    if not delete_voiceprint(vp_id):
        raise HTTPException(status_code=404, detail="Perfil vocal não encontrado.")
    return {"deleted": True, "id": vp_id}


@app.get("/api/providers/models")
async def api_list_models() -> dict[str, Any]:
    cfg = load_config()
    try:
        models = await list_available_models(cfg)
        return {"provider": cfg.ai_provider, "models": models}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Não foi possível listar modelos: {exc}") from exc


# ─── Cofres Corporativos (Isolamento por Setor & Criptografia AES-256-GCM) ───

@app.get("/api/vaults")
async def api_list_vaults() -> list[dict[str, Any]]:
    counts = count_meetings_by_vault()
    items = list_vaults()
    for v in items:
        v["meeting_count"] = counts.get(v["id"], 0)
    return items


@app.post("/api/vaults")
async def api_create_vault(req: CreateVaultRequest) -> dict[str, Any]:
    try:
        vault = create_vault(
            req.name,
            description=req.description,
            default_lens=req.default_lens,
            encrypted=req.encrypted,
            password=req.password,
        )
        vault["meeting_count"] = 0
        return vault
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/vaults/{vault_id}/encrypt")
async def api_encrypt_vault(vault_id: str, req: VaultPasswordRequest) -> dict[str, Any]:
    try:
        vault = enable_vault_encryption(vault_id, req.password)
        migrated = reencrypt_vault_meetings(vault_id)
        vault["meeting_count"] = count_meetings_by_vault().get(vault_id, 0)
        return {"vault": vault, "encrypted_meetings": migrated}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/vaults/{vault_id}/unlock")
async def api_unlock_vault(vault_id: str, req: VaultPasswordRequest) -> dict[str, Any]:
    try:
        vault = unlock_vault(vault_id, req.password)
        vault["meeting_count"] = count_meetings_by_vault().get(vault_id, 0)
        return {"vault": vault}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@app.post("/api/vaults/{vault_id}/lock")
async def api_lock_vault(vault_id: str) -> dict[str, Any]:
    try:
        vault = lock_vault(vault_id)
        vault["meeting_count"] = count_meetings_by_vault().get(vault_id, 0)
        return {"vault": vault}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.delete("/api/vaults/{vault_id}")
async def api_delete_vault(vault_id: str) -> dict[str, Any]:
    counts = count_meetings_by_vault()
    if counts.get(vault_id, 0) > 0:
        raise HTTPException(
            status_code=400,
            detail="Mova ou exclua as reuniões deste cofre antes de removê-lo.",
        )
    try:
        if not delete_vault(vault_id):
            raise HTTPException(status_code=404, detail="Cofre não encontrado.")
        return {"deleted": True, "id": vault_id}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ─── Reuniões (CRUD + Tratamento Pós-Reunião) ────────────────────────────────

@app.get("/api/meetings")
async def api_list_meetings(vault_id: str | None = None) -> list[dict[str, Any]]:
    return list_meetings(vault_id=vault_id)


@app.post("/api/meetings")
async def api_create_meeting(req: CreateMeetingRequest) -> dict[str, Any]:
    cfg = load_config()
    vault = get_vault(req.vault_id)
    default_lens = (vault or {}).get("default_lens") or cfg.default_lens
    return create_meeting(
        title=req.title,
        mode=req.mode,
        participants=req.participants,
        lens=req.lens or default_lens,
        local_only=req.local_only,
        vault_id=req.vault_id or DEFAULT_VAULT_ID,
    )


@app.get("/api/meetings/{meeting_id}")
async def api_get_meeting(meeting_id: str) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    meeting["has_audio"] = get_meeting_audio_path(meeting) is not None
    meeting["encrypted"] = is_vault_encrypted(meeting.get("vault_id", DEFAULT_VAULT_ID))
    return meeting


@app.get("/api/meetings/{meeting_id}/disk-preview")
async def api_meeting_disk_preview(meeting_id: str) -> dict[str, Any]:
    try:
        return get_meeting_disk_preview(meeting_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.patch("/api/meetings/{meeting_id}")
async def api_update_meeting(meeting_id: str, req: UpdateMeetingRequest) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    if req.title is not None:
        meeting["title"] = req.title.strip() or meeting["title"]
    if req.mode is not None:
        meeting["mode"] = req.mode
    if req.participants is not None:
        meeting["participants"] = req.participants.strip()
    if req.lens is not None and (req.lens in get_lens_map() or req.lens in MEETING_LENSES):
        meeting["lens"] = req.lens
    if req.local_only is not None:
        meeting["local_only"] = bool(req.local_only)
    if req.vault_id is not None and req.vault_id != meeting.get("vault_id", DEFAULT_VAULT_ID):
        try:
            return move_meeting_to_vault(meeting, req.vault_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return save_meeting(meeting)


@app.delete("/api/meetings/{meeting_id}")
async def api_delete_meeting(meeting_id: str) -> dict[str, Any]:
    if not delete_meeting(meeting_id):
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    return {"deleted": True, "id": meeting_id}


# ─── Transcrição, Áudio Integral & Falantes ──────────────────────────────────

def _append_segment(
    meeting: dict[str, Any],
    text: str,
    speaker: str = "Sala",
    source: str = "live",
    *,
    seg_id: str | None = None,
    channel: str = "",
    offset_sec: float | None = None,
    confidence: float | None = None,
    voiceprint_id: str = "",
    match_layer: str = "",
    clip_file: str = "",
) -> dict[str, Any]:
    seg: dict[str, Any] = {
        "id": seg_id or uuid.uuid4().hex[:8],
        "time": datetime.now().strftime("%H:%M:%S"),
        "speaker": speaker.strip() or "Sala",
        "text": text.strip(),
        "source": source,
    }
    if channel:
        seg["channel"] = channel
    if offset_sec is not None and offset_sec >= 0:
        seg["offset_sec"] = round(float(offset_sec), 1)
        seg["offset_mmss"] = format_offset_mmss(offset_sec)
    if confidence is not None:
        seg["confidence"] = round(float(confidence), 3)
    if voiceprint_id:
        seg["voiceprint_id"] = voiceprint_id
    if match_layer:
        seg["match_layer"] = match_layer
    if clip_file:
        seg["clip_file"] = clip_file
    meeting.setdefault("transcript", []).append(seg)
    save_meeting(meeting)
    return seg


def _parse_transcript_lines(raw_text: str) -> list[tuple[str, str]]:
    parsed: list[tuple[str, str]] = []
    for line in (ln.strip() for ln in raw_text.splitlines() if ln.strip()):
        match = re.match(r"^\[?([A-Za-zÀ-ÿ0-9 _.-]{2,30})\]?\s*:\s*(.+)$", line)
        if match:
            parsed.append((match.group(1), match.group(2)))
        else:
            parsed.append(("Áudio", line))
    return parsed


@app.post("/api/meetings/{meeting_id}/transcript")
async def api_add_transcript(meeting_id: str, req: TranscriptSegmentRequest) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="Texto vazio.")
    seg = _append_segment(meeting, text=req.text, speaker=req.speaker, source=req.source)
    return {"segment": seg, "total_segments": len(meeting["transcript"])}


@app.delete("/api/meetings/{meeting_id}/transcript/{seg_id}")
async def api_delete_segment(meeting_id: str, seg_id: str) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    if not delete_transcript_segment(meeting, seg_id):
        raise HTTPException(status_code=404, detail="Fala não encontrada.")
    return {"deleted": True, "id": seg_id}


@app.post("/api/meetings/{meeting_id}/rename-speaker")
async def api_rename_speaker(meeting_id: str, req: RenameSpeakerRequest) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    changed = rename_speaker_in_meeting(meeting, req.old_name, req.new_name)
    return {"changed": changed, "meeting": load_meeting(meeting_id)}


@app.post("/api/meetings/{meeting_id}/save-audio")
async def api_save_audio(meeting_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Arquivo de áudio vazio.")
    suffix = Path(file.filename or "recording.webm").suffix or ".webm"
    path = save_meeting_audio(meeting, content, ext=suffix)
    return {"saved": True, "size_bytes": len(content), "file": path.name}


@app.post("/api/meetings/{meeting_id}/upload-audio")
async def api_upload_audio(meeting_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    if meeting.get("local_only"):
        raise HTTPException(status_code=400, detail="Reunião marcada como '100% Local': envio de áudio à nuvem bloqueado.")

    cfg = load_config()
    suffix = Path(file.filename or "audio.mp3").suffix or ".mp3"
    content = await file.read()
    saved_path = save_meeting_audio(meeting, content, ext=suffix)

    try:
        provider = get_provider(cfg, local_only=bool(meeting.get("local_only")))
        raw_text = await provider.transcribe_audio_file(
            str(saved_path), mime_type=file.content_type or "audio/mpeg"
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao transcrever áudio: {exc}") from exc

    added = [
        _append_segment(meeting, text=text, speaker=speaker, source="upload")
        for speaker, text in _parse_transcript_lines(raw_text)
    ]
    return {"added_count": len(added), "segments": added}


@app.post("/api/meetings/{meeting_id}/transcribe-chunk")
async def api_transcribe_chunk(
    meeting_id: str,
    file: UploadFile = File(...),
    channel: str = Form("mic"),
    previous_tail: str = Form(""),
    offset_sec: float = Form(-1.0),
) -> dict[str, Any]:
    """Recebe chunk 16 kHz mono WAV (VAD + overlap 1,5 s), identifica falante em 3 camadas e transcreve via Slot STT."""
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    if meeting.get("local_only"):
        raise HTTPException(status_code=400, detail="Reunião 100% Local: transcrição em nuvem bloqueada.")

    content = await file.read()
    if not content or len(content) < 512:
        return {"skipped": True, "reason": "empty"}

    suffix = Path(file.filename or "chunk.wav").suffix.lower() or ".wav"
    if suffix == ".wav" and not wav_has_speech(content):
        return {"skipped": True, "reason": "silence"}

    cfg = load_config()
    prefs = load_preferences(cfg)
    provider = get_provider(cfg, local_only=bool(meeting.get("local_only")))

    ch = (channel or "mic").strip().lower()
    # Identificação em 3 camadas (100% local, zero biometria na nuvem)
    speaker_info = await asyncio.to_thread(
        identify_speaker_3_layers,
        wav_bytes=content if suffix == ".wav" else b"",
        channel=ch,
        meeting_id=meeting_id,
        user_name=prefs.identity.user_name,
    )
    default_speaker = speaker_info["speaker"]

    # Cauda recente para guiar o Whisper e deduplicar overlap de 1,5 s
    tail = (previous_tail or "").strip()
    if not tail:
        recent = [s.get("text", "") for s in (meeting.get("transcript") or [])[-2:] if s.get("text")]
        tail = " ".join(recent).strip()

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    try:
        raw_text = await provider.transcribe_audio_file(
            tmp_path,
            mime_type=file.content_type or ("audio/wav" if suffix == ".wav" else "audio/webm"),
            previous_tail=tail,
            meeting_title=meeting.get("title", ""),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao transcrever bloco: {exc}") from exc
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    cleaned = strip_whisper_hallucinations(raw_text)
    if tail and cleaned:
        cleaned = deduplicate_overlap_text(tail, cleaned)
    if not cleaned or len(cleaned) < 2:
        return {"skipped": True, "reason": "empty_after_clean"}

    seg_id = uuid.uuid4().hex[:8]
    clip_file = ""
    if speaker_info.get("save_clip") and suffix == ".wav":
        clip_file = await asyncio.to_thread(save_segment_clip_wav, meeting_id, seg_id, content)

    seg = _append_segment(
        meeting,
        text=cleaned,
        speaker=default_speaker,
        source=f"live_{ch}",
        seg_id=seg_id,
        channel=ch,
        offset_sec=offset_sec if offset_sec >= 0 else None,
        confidence=speaker_info.get("confidence"),
        voiceprint_id=speaker_info.get("voiceprint_id", ""),
        match_layer=speaker_info.get("match_layer", ""),
        clip_file=clip_file,
    )
    return {
        "skipped": False,
        "segment": seg,
        "text": cleaned,
        "provider": getattr(provider, "last_provider_used", provider.name),
    }


@app.get("/api/meetings/{meeting_id}/clips/{clip_name}")
async def api_get_segment_clip(meeting_id: str, clip_name: str) -> FileResponse:
    """Serve clipe curto de 3 segundos de um visitante para identificação e renomeação em 1 clique."""
    clip_path = get_segment_clip_path(meeting_id, clip_name)
    if not clip_path:
        raise HTTPException(status_code=404, detail="Clipe de áudio não encontrado.")
    return FileResponse(str(clip_path), media_type="audio/wav", filename=clip_name)


@app.websocket("/ws/live-transcribe/{meeting_id}")
async def ws_live_transcribe(websocket: WebSocket, meeting_id: str) -> None:
    if is_auth_enabled() and not is_request_authenticated(websocket):
        await websocket.close(code=4401, reason="Unauthorized")
        return
    await websocket.accept()
    meeting = load_meeting(meeting_id)
    if not meeting:
        await websocket.send_json({"type": "error", "message": "Reunião não encontrada."})
        await websocket.close()
        return

    if meeting.get("local_only"):
        await websocket.send_json(
            {"type": "error", "message": "Reunião marcada como '100% Local'. Use transcrição do navegador ou desative o bloqueio."}
        )
        await websocket.close()
        return

    cfg = load_config()
    if not cfg.gemini_api_key:
        await websocket.send_json(
            {"type": "error", "message": "Gemini API Key não configurada. Abra Configurações ou use o modo Navegador (gratuito)."}
        )
        await websocket.close()
        return

    async def handle_event(event: dict[str, Any]) -> None:
        if event.get("type") == "final" and event.get("text"):
            fresh_meeting = load_meeting(meeting_id)
            if fresh_meeting:
                seg = _append_segment(fresh_meeting, text=event["text"], speaker="Sala", source="gemini_live")
                event["segment"] = seg
        try:
            await websocket.send_json(event)
        except Exception:
            pass

    transcriber = GeminiLiveTranscriber(
        api_key=cfg.gemini_api_key,
        model=cfg.gemini_live_transcribe_model,
        on_event=handle_event,
    )

    try:
        await transcriber.start()
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            if message.get("bytes"):
                await transcriber.send_pcm(message["bytes"])
            elif message.get("text") == "STOP":
                break
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        try:
            await websocket.send_json({"type": "error", "message": str(exc)})
        except Exception:
            pass
    finally:
        await transcriber.stop()


@app.websocket("/ws/voice-assistant")
async def ws_voice_assistant(
    websocket: WebSocket,
    meeting_id: str = "",
    vault_id: str = DEFAULT_VAULT_ID,
    vad_mode: str = "auto",
) -> None:
    """Conversa por voz bidirecional em tempo real com a AURA (Gemini 3.8 Live)."""
    if is_auth_enabled() and not is_request_authenticated(websocket):
        await websocket.close(code=4401, reason="Unauthorized")
        return
    await websocket.accept()

    cfg = load_config()
    if not cfg.gemini_api_key:
        await websocket.send_json({"type": "error", "message": "Configure a Gemini API Key nas Configurações."})
        await websocket.close()
        return

    async def on_audio(pcm_24k: bytes) -> None:
        try:
            await websocket.send_bytes(pcm_24k)
        except Exception:
            pass

    async def on_event(evt: dict[str, Any]) -> None:
        try:
            await websocket.send_json(evt)
        except Exception:
            pass

    assistant = GeminiLiveVoiceAssistant(
        cfg,
        vault_id=vault_id,
        meeting_id=meeting_id,
        vad_mode=vad_mode,
        on_audio=on_audio,
        on_event=on_event,
    )

    try:
        await assistant.start()
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes"):
                await assistant.send_audio(msg["bytes"])
            elif msg.get("text"):
                raw_txt = msg["text"]
                if raw_txt == "STOP":
                    break
                try:
                    import json as _json
                    cmd = _json.loads(raw_txt)
                    ctype = cmd.get("type")
                    if ctype == "activity_start":
                        await assistant.send_activity_start()
                    elif ctype == "activity_end":
                        await assistant.send_activity_end()
                    elif ctype == "text" and cmd.get("text"):
                        await assistant.send_text(str(cmd["text"]))
                    elif ctype == "stop":
                        break
                except Exception:
                    pass
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        try:
            await websocket.send_json({"type": "error", "message": str(exc)})
        except Exception:
            pass
    finally:
        await assistant.stop()


@app.websocket("/ws/live-translate")
async def ws_live_translate(
    websocket: WebSocket,
    mode: str = "direct",
    target_lang: str = "pt",
    source_lang: str = "pt",
    echo_target: str = "0",
) -> None:
    """Tradução simultânea de voz + legendas em tempo real (Gemini Live Translate / 3.8 Live)."""
    if is_auth_enabled() and not is_request_authenticated(websocket):
        await websocket.close(code=4401, reason="Unauthorized")
        return
    await websocket.accept()

    cfg = load_config()
    if not cfg.gemini_api_key:
        await websocket.send_json({"type": "error", "message": "Configure a Gemini API Key nas Configurações."})
        await websocket.close()
        return

    async def on_audio(pcm_24k: bytes) -> None:
        try:
            await websocket.send_bytes(pcm_24k)
        except Exception:
            pass

    async def on_event(evt: dict[str, Any]) -> None:
        try:
            await websocket.send_json(evt)
        except Exception:
            pass

    translator = GeminiLiveTranslator(
        cfg,
        mode=mode,
        target_lang=target_lang,
        source_lang=source_lang,
        echo_target=str(echo_target).strip().lower() in ("1", "true", "yes", "sim"),
        on_audio=on_audio,
        on_event=on_event,
    )

    try:
        await translator.start()
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes"):
                await translator.send_audio(msg["bytes"])
            elif msg.get("text"):
                raw_txt = msg["text"]
                if raw_txt == "STOP":
                    break
                try:
                    import json as _json
                    cmd = _json.loads(raw_txt)
                    if cmd.get("type") == "stop":
                        break
                except Exception:
                    pass
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        try:
            await websocket.send_json({"type": "error", "message": str(exc)})
        except Exception:
            pass
    finally:
        await translator.stop()


# ─── Inteligência (Análise, Ata, Reprocessar, Edição Inline, Resoluções, Chat)

@app.post("/api/meetings/{meeting_id}/analyze")
async def api_analyze_meeting(meeting_id: str, req: AnalyzeRequest | None = None) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    cfg = load_config()
    focus = req.focus if req else ""
    try:
        analysis = await analyze_live_meeting(meeting, cfg, focus=focus)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Erro na análise: {exc}") from exc

    meeting["live_analysis"] = analysis
    save_meeting(meeting)
    return analysis


@app.post("/api/meetings/{meeting_id}/minutes")
async def api_generate_minutes(meeting_id: str, req: AnalyzeRequest | None = None) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    cfg = load_config()
    focus = req.focus if req else ""
    try:
        minutes = await generate_final_minutes(meeting, cfg, focus=focus)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Erro ao gerar ata: {exc}") from exc

    meeting["final_minutes"] = minutes
    save_meeting(meeting)

    # Auto-salva a Ata organizada no SharePoint (somente em cofres abertos; cofres criptografados não vazam para pasta comum)
    vid = meeting.get("vault_id", DEFAULT_VAULT_ID)
    if cfg.sharepoint_folder and cfg.sharepoint_auto_save and not is_vault_encrypted(vid):
        try:
            v_info = get_vault(vid) or {}
            sp_path = save_minutes_to_sharepoint(cfg.sharepoint_folder, meeting, vault_label=v_info.get("name", ""))
            minutes["sharepoint_path"] = str(sp_path)
        except Exception:
            pass
    return minutes


@app.patch("/api/meetings/{meeting_id}/minutes")
async def api_edit_minutes(meeting_id: str, req: MinutesEditRequest) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    cfg = load_config()
    minutes = meeting.get("final_minutes") or {}
    minutes["markdown"] = req.markdown
    minutes["edited_at"] = datetime.now().isoformat(timespec="seconds")
    meeting["final_minutes"] = minutes
    save_meeting(meeting)

    vid = meeting.get("vault_id", DEFAULT_VAULT_ID)
    if cfg.sharepoint_folder and cfg.sharepoint_auto_save and not is_vault_encrypted(vid):
        try:
            v_info = get_vault(vid) or {}
            sp_path = save_minutes_to_sharepoint(cfg.sharepoint_folder, meeting, vault_label=v_info.get("name", ""))
            minutes["sharepoint_path"] = str(sp_path)
        except Exception:
            pass
    return minutes


@app.patch("/api/meetings/{meeting_id}/resolutions/{res_id}")
async def api_update_resolution_status(
    meeting_id: str, res_id: str, req: ResolutionStatusRequest
) -> dict[str, Any]:
    if req.status not in {"aprovada", "pendente", "revisitar"}:
        raise HTTPException(status_code=400, detail="Status inválido.")
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")

    updated = False
    for block_key in ("live_analysis", "final_minutes"):
        block = meeting.get(block_key)
        if not isinstance(block, dict):
            continue
        for res in block.get("resolutions") or []:
            if res.get("id") == res_id:
                res["status"] = req.status
                updated = True

    if not updated:
        raise HTTPException(status_code=404, detail="Resolução não encontrada.")
    save_meeting(meeting)
    return {"updated": True, "id": res_id, "status": req.status}


@app.post("/api/meetings/{meeting_id}/reprocess")
async def api_reprocess_meeting(meeting_id: str, req: ReprocessRequest) -> dict[str, Any]:
    """Reprocessa a reunião em alta precisão (opcionalmente retranscrevendo o áudio salvo)."""
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    cfg = load_config()

    if req.retranscribe_audio:
        audio_bytes = read_meeting_audio_bytes(meeting)
        if not audio_bytes:
            raise HTTPException(status_code=400, detail="Nenhum áudio gravado salvo para esta reunião.")
        provider = get_provider(cfg, local_only=bool(meeting.get("local_only")))
        suffix = Path(meeting.get("audio_file") or "audio.webm").suffix or ".webm"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(audio_bytes)
            tmp_path = tmp.name
        try:
            raw_text = await provider.transcribe_audio_file(tmp_path, mime_type="audio/webm")
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        meeting["transcript"] = []
        for speaker, text in _parse_transcript_lines(raw_text):
            _append_segment(meeting, text=text, speaker=speaker, source="reprocess")
        meeting = load_meeting(meeting_id) or meeting

    try:
        analysis = await analyze_live_meeting(meeting, cfg, focus=req.focus)
        meeting["live_analysis"] = analysis
        minutes = await generate_final_minutes(meeting, cfg, focus=req.focus)
        meeting["final_minutes"] = minutes
        save_meeting(meeting)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao reprocessar: {exc}") from exc

    return {"meeting": meeting}


@app.post("/api/meetings/{meeting_id}/export")
async def api_export_minutes(meeting_id: str) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    cfg = load_config()
    try:
        filepath = export_minutes_markdown(meeting, export_folder=cfg.export_folder)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Erro ao exportar: {exc}") from exc
    return {"exported": True, "path": str(filepath)}


@app.post("/api/meetings/{meeting_id}/chat")
async def api_chat(meeting_id: str, req: ChatRequest) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    question = req.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Digite ou fale uma mensagem.")

    cfg = load_config()
    try:
        res = await ask_copilot(meeting, question, cfg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Erro no copiloto: {exc}") from exc

    answer = res["answer"]
    executed = res.get("executed_actions") or []
    now_str = datetime.now().strftime("%H:%M")
    meeting.setdefault("chat_history", []).append({"role": "user", "text": question, "time": now_str})
    meeting["chat_history"].append(
        {"role": "assistant", "text": answer, "time": now_str, "actions": executed}
    )
    save_meeting(meeting)
    return {
        "answer": answer,
        "executed_actions": executed,
        "chat_history": meeting["chat_history"],
    }


@app.post("/api/assistant/command")
async def api_assistant_command(req: ChatRequest) -> dict[str, Any]:
    """Comando rápido em linguagem natural (texto ou voz) para criar agendamentos, lembretes e tarefas."""
    question = req.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Digite ou fale um comando.")
    cfg = load_config()
    try:
        return await ask_copilot(None, question, cfg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Erro ao processar comando: {exc}") from exc


# ─── AURA Home (Assistente Central Viva, Visual e Resolutiva) ────────────────

@app.get("/api/aura/home")
async def api_aura_home(vault_id: str = DEFAULT_VAULT_ID) -> dict[str, Any]:
    cfg = load_config()
    return get_home_snapshot(vault_id, cfg)


@app.post("/api/aura/interact")
async def api_aura_interact(req: AuraInteractRequest) -> dict[str, Any]:
    cfg = load_config()
    try:
        if req.mode in {"think", "think_close"}:
            return await think(req.message, req.vault_id, cfg, close=req.mode == "think_close")
        return await interact_with_aura(
            req.message,
            vault_id=req.vault_id,
            current_meeting_id=req.meeting_id,
            cfg=cfg,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"AURA não conseguiu responder: {exc}") from exc


@app.post("/api/aura/clear")
async def api_aura_clear(vault_id: str = DEFAULT_VAULT_ID) -> dict[str, Any]:
    clear_home_chat(vault_id)
    return {"cleared": True}


@app.post("/api/aura/upload")
async def api_aura_upload(
    file: UploadFile = File(...),
    vault_id: str = DEFAULT_VAULT_ID,
    meeting_id: str = "",
    instruction: str = "",
) -> dict[str, Any]:
    """Envio inteligente direto no chat da AURA: imagem -> Ctrl+V + Leitura Vision, áudio -> reunião transcrita, doc -> anexo."""
    from services.sharepoint_hub import AUDIO_EXTS, DOC_EXTS

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Arquivo vazio.")
    filename = file.filename or "arquivo"
    ext = Path(filename).suffix.lower()
    cfg = load_config()

    # 1. Imagem -> salva no Ctrl+V/SharePoint + Leitura Inteligente Gemini Vision!
    if ext in IMAGE_EXTS:
        clip = await asyncio.to_thread(
            add_image_clip,
            filename,
            content,
            auto_copy=True,
            mirror_sp_root=cfg.sharepoint_folder,
        )
        img_url = f"/api/clipboard/{clip['id']}/image"
        clip_note = "Já copiada no Ctrl+V do PC!" if clip.get("copied_to_pc") else "Salva no SharePoint / Clips."

        vision: dict[str, Any] | None = None
        if cfg.gemini_api_key:
            try:
                vision = await analyze_image_bytes(content, filename, cfg, user_instruction=instruction)
            except Exception:
                vision = None

        cards: list[dict[str, Any]] = []
        if vision:
            cat = vision.get("category", "geral")
            cat_labels = {
                "quadro_branco": "Quadro Branco / Fluxograma",
                "equipamento_erro": "Diagnóstico Técnico / Equipamento",
                "documento_nota": "Documento / Nota",
                "geral": "Leitura Visual",
            }
            card: dict[str, Any] = {
                "kind": f"vision_{cat}",
                "category": cat,
                "category_label": cat_labels.get(cat, "Leitura Visual"),
                "title": vision.get("title") or filename,
                "subtitle": clip_note,
                "image_url": img_url,
                "clip_id": clip["id"],
                "fields": vision.get("fields") or [],
                "diagnosis_steps": vision.get("diagnosis_steps") or [],
                "mermaid_code": vision.get("mermaid_code") or "",
                "ticket_draft": vision.get("ticket_draft") or "",
                "extracted_text": vision.get("extracted_text") or "",
            }
            if card["mermaid_code"]:
                card["cta_label"] = "Salvar Fluxograma como Reunião"
                card["cta_action"] = "save_vision_flowchart"
            elif card["ticket_draft"]:
                card["cta_label"] = "Copiar Chamado / WhatsApp"
                card["cta_action"] = "copy_text"
                card["cta_target"] = card["ticket_draft"]
            else:
                card["cta_label"] = "Abrir SharePoint"
                card["cta_action"] = "open_view"
                card["cta_target"] = "sharepoint"
            cards.append(card)
            reply_txt = vision.get("summary") or f"Analisei a imagem **{filename}**. {clip_note}"
        else:
            cards.append({
                "kind": "image",
                "title": filename,
                "subtitle": clip_note,
                "image_url": img_url,
                "cta_label": "Abrir SharePoint",
                "cta_action": "open_view",
                "cta_target": "sharepoint",
            })
            reply_txt = f"Recebi a imagem **{filename}**! {clip_note}"

        user_msg = f"Foto enviada: {filename}" + (f" ({instruction.strip()})" if instruction.strip() else "")
        append_home_message("user", user_msg, vault_id=vault_id)
        append_home_message("aura", reply_txt, cards=cards, vault_id=vault_id)
        return {
            "kind": "image",
            "vision": vision,
            "card": cards[0],
            "refresh_areas": ["sharepoint"],
            "snapshot": get_home_snapshot(vault_id, cfg),
        }

    # 2. Áudio -> cria reunião no cofre ativo e transcreve automaticamente
    if ext in AUDIO_EXTS:
        meeting = create_meeting(title=Path(filename).stem.replace("_", " "), vault_id=vault_id)
        saved_audio = save_meeting_audio(meeting, content, ext=ext)
        provider = get_provider(cfg, local_only=bool(meeting.get("local_only")))
        # Se cofre criptografado, descriptografa temporariamente para enviar ao transcriber
        raw_audio_bytes = read_meeting_audio_bytes(meeting) or content
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            tmp.write(raw_audio_bytes)
            tmp_path = tmp.name
        try:
            raw_text = await provider.transcribe_audio_file(tmp_path, mime_type=f"audio/{ext.lstrip('.') or 'webm'}")
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        added = [
            _append_segment(meeting, text=txt, speaker=spk, source="aura_upload")
            for spk, txt in _parse_transcript_lines(raw_text)
        ]
        card = {
            "kind": "meeting",
            "title": meeting["title"],
            "subtitle": f"Áudio transcrito ({len(added)} falas) · pronto para gerar Ata ou Fluxograma",
            "cta_label": "Abrir reunião",
            "cta_action": "open_meeting",
            "cta_target": meeting["id"],
        }
        append_home_message("user", f"Enviei o áudio: {filename}", vault_id=vault_id)
        append_home_message("aura", f"Transcrevi o áudio **{filename}** ({len(added)} trechos)! Quer que eu já gere a Ata ou um Fluxograma?", cards=[card], vault_id=vault_id)
        return {"kind": "audio", "card": card, "refresh_areas": ["meetings"], "snapshot": get_home_snapshot(vault_id, cfg)}

    # 3. Documento (PDF, XLSX, MD, TXT) -> anexa na reunião ativa ou cria uma
    if ext in DOC_EXTS:
        extracted = extract_document_text(filename, content)
        meeting = load_meeting(meeting_id) if meeting_id else None
        if not meeting:
            meeting = create_meeting(title=f"Pauta · {Path(filename).stem}", vault_id=vault_id)
        add_meeting_attachment(meeting, filename, extracted)
        card = {
            "kind": "document",
            "title": filename,
            "subtitle": f"Anexado em \"{meeting['title']}\" ({len(extracted)} caracteres lidos)",
            "cta_label": "Abrir reunião",
            "cta_action": "open_meeting",
            "cta_target": meeting["id"],
        }
        append_home_message("user", f"Enviei o documento: {filename}", vault_id=vault_id)
        append_home_message("aura", f"Li o documento **{filename}** e deixei anexado em \"{meeting['title']}\". Pode me perguntar qualquer coisa sobre ele!", cards=[card], vault_id=vault_id)
        return {"kind": "document", "card": card, "refresh_areas": ["meetings"], "snapshot": get_home_snapshot(vault_id, cfg)}

    raise HTTPException(status_code=400, detail=f"Formato {ext or 'desconhecido'} ainda não suportado.")


@app.post("/api/vision/save-flowchart")
async def api_vision_save_flowchart(req: VisionSaveFlowchartRequest) -> dict[str, Any]:
    """Converte uma foto de quadro branco analisada pela AURA em Reunião + Entregável Fluxograma pronto."""
    m = create_meeting(
        title=req.title.strip() or "Fluxograma do Quadro Branco",
        lens="qualidade_processos",
        vault_id=req.vault_id or DEFAULT_VAULT_ID,
    )
    if req.extracted_text.strip():
        _append_segment(m, text=req.extracted_text.strip(), speaker="Quadro Branco", source="vision")
    m = load_meeting(m["id"]) or m
    m.setdefault("deliverables", {})["flowchart"] = {
        "title": req.title.strip() or "Fluxograma do Quadro Branco",
        "summary": req.summary.strip() or "Extraído automaticamente da foto pela Visão AURA.",
        "mermaid_code": req.mermaid_code.strip(),
        "bottlenecks": [],
        "improvements": [],
    }
    save_meeting(m)
    return {"meeting": m}


# ─── Radar Visual de Pendências (Cobranças de Todas as Reuniões + WhatsApp) ──

@app.get("/api/radar")
async def api_get_radar(vault_id: str = DEFAULT_VAULT_ID) -> dict[str, Any]:
    return get_radar_snapshot(vault_id)


@app.patch("/api/radar/{item_id:path}")
async def api_toggle_radar(item_id: str, req: RadarToggleRequest) -> dict[str, Any]:
    try:
        return toggle_radar_item(item_id, req.done)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ─── Cérebro CPA (Busca Privada em Manuais, POPs & SharePoint com Citação) ───

@app.get("/api/knowledge")
async def api_knowledge_list() -> dict[str, Any]:
    cfg = load_config()
    return await asyncio.to_thread(list_knowledge_docs, cfg.sharepoint_folder, cfg.knowledge_folders)


@app.post("/api/knowledge/folders")
async def api_knowledge_add_folder(req: KnowledgeFolderRequest) -> dict[str, Any]:
    cfg = load_config()
    folder = (req.folder or "").strip()
    if req.pick and not folder:
        try:
            folder = await asyncio.to_thread(pick_windows_folder, folder)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not folder:
            return {"cancelled": True, "knowledge": list_knowledge_docs(cfg.sharepoint_folder, cfg.knowledge_folders)}

    if not folder:
        raise HTTPException(status_code=400, detail="Informe o caminho da pasta de manuais.")
    if not Path(folder).expanduser().exists():
        raise HTTPException(status_code=400, detail=f"Pasta não encontrada ou sem acesso: {folder}")

    existing = list(cfg.knowledge_folders or [])
    if folder not in existing:
        existing.append(folder)
        cfg.knowledge_folders = existing
        save_config(cfg)
    start_background_sync(cfg.sharepoint_folder, cfg.knowledge_folders)
    return {"added": folder, "knowledge": list_knowledge_docs(cfg.sharepoint_folder, cfg.knowledge_folders)}


@app.delete("/api/knowledge/folders")
async def api_knowledge_remove_folder(folder: str) -> dict[str, Any]:
    cfg = load_config()
    cfg.knowledge_folders = [f for f in (cfg.knowledge_folders or []) if f != folder]
    save_config(cfg)
    start_background_sync(cfg.sharepoint_folder, cfg.knowledge_folders)
    return {"removed": folder, "knowledge": list_knowledge_docs(cfg.sharepoint_folder, cfg.knowledge_folders)}


@app.post("/api/knowledge/sync")
async def api_knowledge_sync() -> dict[str, Any]:
    cfg = load_config()
    started = start_background_sync(cfg.sharepoint_folder, cfg.knowledge_folders)
    return {"started": started, "knowledge": list_knowledge_docs(cfg.sharepoint_folder, cfg.knowledge_folders)}


@app.post("/api/knowledge/upload")
async def api_knowledge_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Arquivo vazio.")
    try:
        saved = await asyncio.to_thread(save_knowledge_upload, file.filename or "manual.txt", content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    cfg = load_config()
    info = await asyncio.to_thread(list_knowledge_docs, cfg.sharepoint_folder, cfg.knowledge_folders)
    return {"uploaded": saved.name, "knowledge": info}


@app.delete("/api/knowledge/{filename}")
async def api_knowledge_delete(filename: str) -> dict[str, Any]:
    if not delete_knowledge_upload(filename):
        raise HTTPException(status_code=404, detail="Documento não encontrado no Cérebro CPA.")
    cfg = load_config()
    info = await asyncio.to_thread(list_knowledge_docs, cfg.sharepoint_folder, cfg.knowledge_folders)
    return {"deleted": filename, "knowledge": info}


@app.post("/api/knowledge/ask")
async def api_knowledge_ask(req: KnowledgeAskRequest) -> dict[str, Any]:
    cfg = load_config()
    try:
        return await ask_knowledge_base(req.question, cfg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Erro ao consultar Cérebro CPA: {exc}") from exc


# ─── Documentos Anexados & Entregáveis (Fluxograma, RACI, Follow-up) ─────────

@app.post("/api/meetings/{meeting_id}/attachments")
async def api_add_attachment(meeting_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Arquivo vazio.")
    try:
        extracted = extract_document_text(file.filename or "documento.txt", content)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Não foi possível ler o arquivo: {exc}") from exc
    if not extracted.strip():
        raise HTTPException(status_code=400, detail="Nenhum texto legível encontrado no documento.")
    att = add_meeting_attachment(meeting, file.filename or "documento.txt", extracted)
    return {"attachment": {k: v for k, v in att.items() if k != "text"}}


@app.delete("/api/meetings/{meeting_id}/attachments/{att_id}")
async def api_delete_attachment(meeting_id: str, att_id: str) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    if not delete_meeting_attachment(meeting, att_id):
        raise HTTPException(status_code=404, detail="Anexo não encontrado.")
    return {"deleted": True, "id": att_id}


@app.post("/api/meetings/{meeting_id}/deliverable")
async def api_generate_deliverable(meeting_id: str, req: DeliverableRequest) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    cfg = load_config()
    try:
        result = await generate_deliverable(meeting, req.kind, cfg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Erro ao gerar entregável: {exc}") from exc

    meeting.setdefault("deliverables", {})[req.kind] = result
    save_meeting(meeting)
    vid = meeting.get("vault_id", DEFAULT_VAULT_ID)
    if cfg.sharepoint_folder and cfg.sharepoint_auto_save and not is_vault_encrypted(vid):
        try:
            save_deliverable_to_sharepoint(cfg.sharepoint_folder, meeting, req.kind)
        except Exception:
            pass
    return result


# ─── Agenda (Compromissos, Reuniões Agendadas & Prazos) ──────────────────────

@app.get("/api/agenda")
async def api_list_agenda() -> list[dict[str, Any]]:
    return list_agenda()


@app.post("/api/agenda")
async def api_create_agenda(req: AgendaCreateRequest) -> dict[str, Any]:
    if not req.title.strip():
        raise HTTPException(status_code=400, detail="Informe o título do compromisso.")
    return create_agenda_item(
        title=req.title,
        date=req.date,
        time=req.time,
        kind=req.kind,
        participants=req.participants,
        notes=req.notes,
        lens=req.lens,
        meeting_id=req.meeting_id,
        discreet=req.discreet,
    )


@app.patch("/api/agenda/{item_id}")
async def api_update_agenda(item_id: str, req: AgendaUpdateRequest) -> dict[str, Any]:
    updated = update_agenda_item(item_id, req.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Compromisso não encontrado.")
    return updated


@app.delete("/api/agenda/{item_id}")
async def api_delete_agenda(item_id: str) -> dict[str, Any]:
    if not delete_agenda_item(item_id):
        raise HTTPException(status_code=404, detail="Compromisso não encontrado.")
    return {"deleted": True, "id": item_id}


@app.post("/api/agenda/{item_id}/start-meeting")
async def api_start_meeting_from_agenda(item_id: str) -> dict[str, Any]:
    item = get_agenda_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Compromisso não encontrado.")

    if item.get("meeting_id"):
        existing = load_meeting(item["meeting_id"])
        if existing:
            return {"meeting": existing, "agenda_item": item}

    meeting = create_meeting(
        title=item["title"],
        mode="presencial",
        participants=item.get("participants", ""),
        lens=item.get("lens", "solucoes_digitais"),
    )
    updated_item = update_agenda_item(item_id, {"meeting_id": meeting["id"]})
    return {"meeting": meeting, "agenda_item": updated_item}


# ─── SharePoint / Pasta Sincronizada (Celular → PC & Organização) ────────────

@app.get("/api/sharepoint/status")
async def api_sharepoint_status() -> dict[str, Any]:
    cfg = load_config()
    info = scan_sharepoint(cfg.sharepoint_folder)
    info["auto_save"] = cfg.sharepoint_auto_save
    info["auto_flow"] = cfg.sharepoint_auto_flow
    info["flow_events"] = get_auto_flow_events()
    return info


@app.post("/api/sharepoint/run-flow")
async def api_sharepoint_run_flow() -> dict[str, Any]:
    """Dispara 1 ciclo imediato do Fluxo Automático (usado ao clicar em Atualizar)."""
    processed = await scan_inbox_once(ignore_stability=True)
    cfg = load_config()
    info = scan_sharepoint(cfg.sharepoint_folder)
    info["auto_save"] = cfg.sharepoint_auto_save
    info["auto_flow"] = cfg.sharepoint_auto_flow
    info["flow_events"] = get_auto_flow_events()
    info["processed_now"] = processed
    return info


@app.post("/api/sharepoint/pick-folder")
async def api_sharepoint_pick_folder() -> dict[str, Any]:
    cfg = load_config()
    initial = cfg.sharepoint_folder or str(Path.home() / "OneDrive")
    selected = await asyncio.to_thread(pick_windows_folder, initial)
    if not selected:
        return {"cancelled": True, "folder": cfg.sharepoint_folder}
    cfg.sharepoint_folder = selected
    cfg.export_folder = str(Path(selected) / "02_Atas")
    save_config(cfg)
    ensure_sharepoint_structure(selected)
    info = scan_sharepoint(selected)
    info["auto_save"] = cfg.sharepoint_auto_save
    info["cancelled"] = False
    return info


@app.post("/api/sharepoint/setup")
async def api_sharepoint_setup(req: SharePointSetupRequest) -> dict[str, Any]:
    folder = req.folder.strip()
    if not folder:
        raise HTTPException(status_code=400, detail="Informe a pasta do SharePoint.")
    cfg = load_config()
    cfg.sharepoint_folder = folder
    cfg.sharepoint_auto_save = req.auto_save
    cfg.export_folder = str(Path(folder) / "02_Atas")
    save_config(cfg)
    ensure_sharepoint_structure(folder)
    info = scan_sharepoint(folder)
    info["auto_save"] = cfg.sharepoint_auto_save
    return info


@app.post("/api/sharepoint/open")
async def api_sharepoint_open(req: SharePointOpenRequest) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.sharepoint_folder:
        raise HTTPException(status_code=400, detail="Pasta SharePoint ainda não configurada.")
    target = Path(cfg.sharepoint_folder) / req.subfolder if req.subfolder else Path(cfg.sharepoint_folder)
    try:
        open_in_explorer(str(target))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"opened": str(target)}


@app.post("/api/sharepoint/import")
async def api_sharepoint_import(req: SharePointImportRequest) -> dict[str, Any]:
    """Importa um áudio (transcreve!) ou documento (anexa!) direto da pasta SharePoint."""
    cfg = load_config()
    if not cfg.sharepoint_folder:
        raise HTTPException(status_code=400, detail="Configure a pasta SharePoint primeiro.")

    try:
        file_path = resolve_safe_file(cfg.sharepoint_folder, req.rel_path)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if req.create_new_meeting or not req.meeting_id:
        title = file_path.stem.replace("_", " ").replace("-", " ").strip()
        meeting = create_meeting(title=title, mode="presencial", lens=cfg.default_lens)
    else:
        meeting = load_meeting(req.meeting_id)
        if not meeting:
            raise HTTPException(status_code=404, detail="Reunião não encontrada.")

    ext = file_path.suffix.lower()
    from services.sharepoint_hub import AUDIO_EXTS, DOC_EXTS

    if ext in AUDIO_EXTS:
        content = file_path.read_bytes()
        saved_audio = save_meeting_audio(meeting, content, ext=ext)
        provider = get_provider(cfg, local_only=bool(meeting.get("local_only")))
        raw_text = await provider.transcribe_audio_file(str(saved_audio), mime_type=f"audio/{ext.lstrip('.')}")
        added = [
            _append_segment(meeting, text=text, speaker=speaker, source="sharepoint")
            for speaker, text in _parse_transcript_lines(raw_text)
        ]
        moved_to = None
        if req.move_after and "01_Entrada_Celular" in req.rel_path.replace("\\", "/") or (
            req.move_after and "/" not in req.rel_path.replace("\\", "/")
        ):
            moved_to = str(move_to_processed(cfg.sharepoint_folder, file_path))
        return {
            "imported_type": "audio",
            "meeting": load_meeting(meeting["id"]),
            "added_count": len(added),
            "moved_to": moved_to,
        }

    if ext in DOC_EXTS:
        content = file_path.read_bytes()
        extracted = extract_document_text(file_path.name, content)
        att = add_meeting_attachment(meeting, file_path.name, extracted)
        moved_to = None
        if req.move_after and "01_Entrada_Celular" in req.rel_path.replace("\\", "/"):
            moved_to = str(move_to_processed(cfg.sharepoint_folder, file_path))
        return {
            "imported_type": "document",
            "meeting": load_meeting(meeting["id"]),
            "attachment": {k: v for k, v in att.items() if k != "text"},
            "moved_to": moved_to,
        }

    raise HTTPException(status_code=400, detail=f"Tipo de arquivo não suportado ({ext}).")


@app.post("/api/meetings/{meeting_id}/sharepoint-save-minutes")
async def api_sp_save_minutes(meeting_id: str) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.sharepoint_folder:
        raise HTTPException(status_code=400, detail="Configure a pasta SharePoint primeiro na aba SharePoint.")
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    try:
        path = save_minutes_to_sharepoint(cfg.sharepoint_folder, meeting)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"saved": True, "path": str(path)}


@app.post("/api/meetings/{meeting_id}/sharepoint-save-deliverable")
async def api_sp_save_deliverable(meeting_id: str, req: SharePointSaveDeliverableRequest) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.sharepoint_folder:
        raise HTTPException(status_code=400, detail="Configure a pasta SharePoint primeiro na aba SharePoint.")
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    try:
        paths = save_deliverable_to_sharepoint(cfg.sharepoint_folder, meeting, req.kind, req.svg_content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"saved": True, "paths": [str(p) for p in paths]}


@app.get("/api/sharepoint/preview")
async def api_sp_preview(rel_path: str) -> FileResponse:
    cfg = load_config()
    if not cfg.sharepoint_folder:
        raise HTTPException(status_code=400, detail="SharePoint não configurado.")
    try:
        target = resolve_safe_file(cfg.sharepoint_folder, rel_path)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(target)


@app.post("/api/sharepoint/copy-clipboard")
async def api_sp_copy_clipboard(req: SharePointCopyRequest) -> dict[str, Any]:
    """Copia uma imagem ou arquivo de texto do SharePoint direto para o Ctrl+V do Windows."""
    cfg = load_config()
    if not cfg.sharepoint_folder:
        raise HTTPException(status_code=400, detail="SharePoint não configurado.")
    try:
        target = resolve_safe_file(cfg.sharepoint_folder, req.rel_path)
        ext = target.suffix.lower()
        if ext in IMAGE_EXTS:
            await asyncio.to_thread(copy_image_to_windows_clipboard, target)
            return {"copied": True, "kind": "image", "name": target.name}
        txt = extract_document_text(target.name, target.read_bytes())
        await asyncio.to_thread(copy_text_to_windows_clipboard, txt)
        return {"copied": True, "kind": "text", "name": target.name}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao copiar para o Ctrl+V: {exc}") from exc


# ─── Ponte Rápida Celular ↔ PC (Texto & Imagem direto pro Ctrl + V) ──────────

@app.get("/api/clipboard")
async def api_list_clips() -> list[dict[str, Any]]:
    return list_quick_clips()


@app.post("/api/clipboard/text")
async def api_clip_text(req: QuickClipTextRequest) -> dict[str, Any]:
    try:
        clip = await asyncio.to_thread(add_text_clip, req.text, auto_copy=req.auto_copy)
        return {"clip": clip, "copied_to_pc": bool(clip.get("copied_to_pc"))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/clipboard/image")
async def api_clip_image(file: UploadFile = File(...)) -> dict[str, Any]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Imagem vazia.")
    cfg = load_config()
    try:
        clip = await asyncio.to_thread(
            add_image_clip,
            file.filename or "foto.png",
            content,
            auto_copy=True,
            mirror_sp_root=cfg.sharepoint_folder,
        )
        return {"clip": clip, "copied_to_pc": bool(clip.get("copied_to_pc"))}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Falha ao enviar imagem para Ctrl+V: {exc}") from exc


@app.get("/api/clipboard/{clip_id}/image")
async def api_clip_image_file(clip_id: str) -> FileResponse:
    clip = get_clip_by_id(clip_id)
    if not clip or clip.get("kind") != "image":
        raise HTTPException(status_code=404, detail="Imagem não encontrada.")
    path = CLIPS_DIR / clip["stored_name"]
    if not path.exists():
        raise HTTPException(status_code=404, detail="Arquivo da imagem não encontrado.")
    return FileResponse(path)


@app.post("/api/clipboard/{clip_id}/copy")
async def api_clip_recopy(clip_id: str) -> dict[str, Any]:
    try:
        clip = await asyncio.to_thread(copy_clip_to_clipboard, clip_id)
        return {"copied": True, "clip": clip}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.delete("/api/clipboard/{clip_id}")
async def api_clip_delete(clip_id: str) -> dict[str, Any]:
    if not delete_quick_clip(clip_id):
        raise HTTPException(status_code=404, detail="Item não encontrado.")
    return {"deleted": True, "id": clip_id}


# ─── Fase 6: AURA Meet (Sala Multiplayer + Speaker Lock delta_db 150ms) ──────


class MeetRoomCreateRequest(BaseModel):
    meeting_id: str
    host_name: str = ""


class MeetRoomJoinRequest(BaseModel):
    name: str
    role: str = ""
    device: str = "Celular"


class MeetAudioLevelRequest(BaseModel):
    peer_id: str
    rms_db: float
    now_ms: float | None = None


class MeetSpeakRequest(BaseModel):
    peer_id: str
    text: str
    offset_sec: float | None = None


class ForMeRequest(BaseModel):
    user_name: str = ""
    focus: str = ""


class A2ANegotiateRequest(BaseModel):
    peer_bundles: list[dict[str, Any]] = []
    duration_minutes: int = 60
    days: int = 5
    work_start: str = "09:00"
    work_end: str = "18:00"
    skip_weekends: bool = True


class A2ABookRequest(BaseModel):
    title: str
    date: str
    time: str
    participants: str = ""
    notes: str = ""
    discreet: bool = False


async def _broadcast_meet_event(room: Any, payload: dict[str, Any]) -> None:
    dead = []
    for ws in list(room.sockets):
        try:
            await ws.send_json(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        room.sockets.discard(ws)


@app.post("/api/meet/rooms")
async def api_create_meet_room(req: MeetRoomCreateRequest, request: Request) -> dict[str, Any]:
    meeting = load_meeting(req.meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    prefs = load_preferences()
    host = (req.host_name or prefs.identity.user_name or "Anfitrião").strip()
    room, host_peer = create_meet_room(
        meeting_id=meeting["id"],
        title=meeting.get("title", "Reunião AURA Meet"),
        host_name=host,
    )
    mob_info = await api_mobile_connect(request)
    base_url = mob_info.get("base_url") or mob_info.get("url", "").split("/mobile")[0]
    tok_part = mob_info.get("url", "").split("?t=")[-1] if "?t=" in mob_info.get("url", "") else ""
    join_url = f"{base_url}/mobile?room={room.code}" + (f"&t={tok_part}" if tok_part else "")
    qr_svg = ""
    try:
        qr_svg = make_qr_svg(join_url)
    except Exception:
        qr_svg = ""

    return {
        "room": room.to_public_dict(),
        "host_peer": host_peer,
        "join_url": join_url,
        "qr_svg": qr_svg,
    }


@app.get("/api/meet/rooms")
async def api_list_meet_rooms() -> dict[str, Any]:
    return {"rooms": list_meet_rooms()}


@app.get("/api/meet/rooms/{code}")
async def api_get_meet_room(code: str) -> dict[str, Any]:
    room = get_meet_room(code)
    if not room:
        raise HTTPException(status_code=404, detail="Sala AURA Meet não encontrada.")
    return {"room": room.to_public_dict(), "bundle": room.bundle}


@app.post("/api/meet/rooms/{code}/join")
async def api_join_meet_room(code: str, req: MeetRoomJoinRequest) -> dict[str, Any]:
    room = get_meet_room(code)
    if not room or not room.active:
        raise HTTPException(status_code=404, detail="Sala AURA Meet não encontrada ou já encerrada.")
    peer = room.add_participant(name=req.name, role=req.role, device=req.device, is_host=False)
    state_dict = room.to_public_dict()
    await _broadcast_meet_event(room, {"type": "participant_joined", "peer": peer, "room": state_dict})
    return {"peer": peer, "room": state_dict}


@app.post("/api/meet/rooms/{code}/audio-level")
async def api_meet_audio_level(code: str, req: MeetAudioLevelRequest) -> dict[str, Any]:
    room = get_meet_room(code)
    if not room or not room.active:
        raise HTTPException(status_code=404, detail="Sala AURA Meet não encontrada.")
    peer = room.participants.get(req.peer_id)
    if not peer:
        raise HTTPException(status_code=404, detail="Participante não está nesta sala.")
    peer["db_level"] = round(float(req.rms_db), 1)
    peer["last_seen"] = datetime.now().isoformat(timespec="seconds")
    lock = room.arbitrator.update_level(req.peer_id, req.rms_db, now_ms=req.now_ms)
    holder_id = lock.get("holder_peer_id")
    holder_name = (room.participants.get(holder_id) or {}).get("name") if holder_id else None
    lock_payload = {**lock, "holder_name": holder_name}
    await _broadcast_meet_event(room, {"type": "speaker_lock", "speaker_lock": lock_payload})
    return {"speaker_lock": lock_payload, "has_lock": holder_id == req.peer_id}


@app.post("/api/meet/rooms/{code}/speak")
async def api_meet_speak(code: str, req: MeetSpeakRequest) -> dict[str, Any]:
    room = get_meet_room(code)
    if not room or not room.active:
        raise HTTPException(status_code=404, detail="Sala AURA Meet não encontrada.")
    peer = room.participants.get(req.peer_id)
    if not peer:
        raise HTTPException(status_code=404, detail="Participante não encontrado na sala.")
    if not room.arbitrator.can_peer_speak(req.peer_id):
        return {"accepted": False, "reason": "speaker_lock_held_by_other", "speaker_lock": room.arbitrator.status()}

    meeting = load_meeting(room.meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião da sala não encontrada.")
    seg = _append_segment(
        meeting,
        text=req.text,
        speaker=peer["name"],
        source="aura_meet",
        channel="meet",
        offset_sec=req.offset_sec,
        confidence=1.0,
        match_layer="aura_meet_lock",
    )
    await _broadcast_meet_event(room, {"type": "transcript_segment", "segment": seg})
    return {"accepted": True, "segment": seg}


@app.post("/api/meet/rooms/{code}/close")
async def api_close_meet_room(code: str) -> dict[str, Any]:
    room = get_meet_room(code)
    if not room:
        raise HTTPException(status_code=404, detail="Sala AURA Meet não encontrada.")
    room.active = False
    meeting = load_meeting(room.meeting_id)
    bundle = build_meeting_bundle(meeting, room_code=room.code) if meeting else None
    room.bundle = bundle
    await _broadcast_meet_event(room, {"type": "bundle_ready", "room": room.to_public_dict(), "bundle": bundle})
    return {"closed": True, "room": room.to_public_dict(), "bundle": bundle}


@app.websocket("/ws/meet/{code}")
async def ws_meet_room(websocket: WebSocket, code: str) -> None:
    if is_auth_enabled() and not is_request_authenticated(websocket):
        await websocket.close(code=4401, reason="Unauthorized")
        return
    room = get_meet_room(code)
    if not room:
        await websocket.close(code=4404, reason="Room not found")
        return
    await websocket.accept()
    room.sockets.add(websocket)
    try:
        await websocket.send_json({"type": "room_state", "room": room.to_public_dict()})
        while True:
            msg = await websocket.receive_json()
            kind = msg.get("type")
            if kind == "audio_level" and msg.get("peer_id"):
                pid = str(msg["peer_id"])
                if pid in room.participants:
                    db = float(msg.get("rms_db", -100.0))
                    room.participants[pid]["db_level"] = round(db, 1)
                    lock = room.arbitrator.update_level(pid, db)
                    hid = lock.get("holder_peer_id")
                    hname = (room.participants.get(hid) or {}).get("name") if hid else None
                    await _broadcast_meet_event(room, {"type": "speaker_lock", "speaker_lock": {**lock, "holder_name": hname}})
            elif kind == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        room.sockets.discard(websocket)


# ─── Fase 7: Pacote MeetingBundle + Aba Privada "Para Mim" ───────────────────


@app.get("/api/meetings/{meeting_id}/bundle")
async def api_export_meeting_bundle(meeting_id: str) -> dict[str, Any]:
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    return build_meeting_bundle(meeting)


@app.post("/api/meetings/import-bundle")
async def api_import_meeting_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(bundle, dict) or not (bundle.get("title") or bundle.get("transcript") or bundle.get("final_minutes_markdown")):
        raise HTTPException(status_code=400, detail="Pacote MeetingBundle inválido.")
    meeting = create_meeting(
        title=f"{bundle.get('title', 'Reunião Importada')} (Meet)",
        mode="aura_meet",
        participants=", ".join(bundle.get("participants") or []),
        lens=bundle.get("lens") or "geral",
    )
    meeting["transcript"] = list(bundle.get("transcript") or [])
    if bundle.get("summary") or bundle.get("resolutions") or bundle.get("action_items"):
        meeting["live_analysis"] = {
            "summary": bundle.get("summary") or "",
            "resolutions": bundle.get("resolutions") or [],
            "action_items": bundle.get("action_items") or [],
            "topics": bundle.get("topics") or [],
            "ideas": bundle.get("ideas") or [],
            "updated_at": datetime.now().strftime("%H:%M:%S"),
        }
    if bundle.get("final_minutes_markdown"):
        meeting["final_minutes"] = {
            "markdown": bundle["final_minutes_markdown"],
            "executive_summary": bundle.get("summary") or "",
            "resolutions": bundle.get("resolutions") or [],
            "action_items": bundle.get("action_items") or [],
            "generated_at": bundle.get("exported_at") or datetime.now().isoformat(timespec="seconds"),
        }
    if isinstance(bundle.get("deliverables"), dict):
        meeting["deliverables"] = bundle["deliverables"]
    save_meeting(meeting)
    return {"imported": True, "meeting": meeting}


@app.post("/api/meetings/{meeting_id}/for-me")
async def api_generate_for_me(meeting_id: str, req: ForMeRequest | None = None) -> dict[str, Any]:
    """Gera e salva apenas localmente a visão privada 'Para Mim' (nunca incluída no MeetingBundle)."""
    meeting = load_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunião não encontrada.")
    cfg = load_config()
    body = req or ForMeRequest()
    try:
        briefing = await generate_private_for_me_briefing(
            meeting,
            cfg,
            user_name=body.user_name,
            user_focus=body.focus,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    meeting["private_for_me"] = briefing
    save_meeting(meeting)
    return briefing


# ─── Fase 8: Protocolo A2A de Agendamento Cego (free_busy) ───────────────────


@app.get("/api/a2a/free-busy")
async def api_a2a_export_free_busy(
    days: int = 5,
    start_date: str | None = None,
    work_start: str = "09:00",
    work_end: str = "18:00",
) -> dict[str, Any]:
    """Exporta disponibilidade cega (somente blocos busy — ZERO títulos ou notas da Agenda)."""
    prefs = load_preferences()
    owner = (prefs.identity.user_name or "Minha AURA").strip()
    return export_blind_free_busy(
        list_agenda(),
        owner_label=owner,
        start_date=start_date,
        days=days,
        work_start=work_start,
        work_end=work_end,
    )


@app.post("/api/a2a/negotiate")
async def api_a2a_negotiate(req: A2ANegotiateRequest) -> dict[str, Any]:
    """Cruza sua Agenda local cega com pacotes free_busy de colegas e sugere horários em comum."""
    prefs = load_preferences()
    owner = (prefs.identity.user_name or "Você").strip()
    local_fb = export_blind_free_busy(
        list_agenda(),
        owner_label=owner,
        days=req.days,
        work_start=req.work_start,
        work_end=req.work_end,
    )
    result = negotiate_common_slots(
        local_fb,
        req.peer_bundles,
        duration_minutes=req.duration_minutes,
        work_start=req.work_start,
        work_end=req.work_end,
        skip_weekends=req.skip_weekends,
    )
    return {**result, "local_free_busy": local_fb}


@app.post("/api/a2a/book")
async def api_a2a_book(req: A2ABookRequest) -> dict[str, Any]:
    """Confirma e grava um horário negociado via A2A direto na Agenda local."""
    item = create_agenda_item(
        title=req.title.strip() or "Reunião AURA Meet",
        date=req.date,
        time=req.time,
        kind="reuniao",
        participants=req.participants.strip(),
        notes=req.notes.strip() or "Agendado via A2A Free/Busy Cego",
        discreet=req.discreet,
    )
    return {"booked": True, "item": item}


# ─── Inicialização Dual (HTTP PC + HTTPS Celular LAN) ────────────────────────

def _find_free_port(start_port: int = 8790, max_tries: int = 20, host: str = "127.0.0.1") -> int:
    for candidate in range(start_port, start_port + max_tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, candidate))
                return candidate
            except OSError:
                continue
    return start_port


async def _serve_all() -> None:
    import uvicorn

    server_mode = _is_server_mode()
    if server_mode and (problem := server_password_problem()):
        raise SystemExit(f"\n[ERRO] AURA 2 CORP não iniciou em modo servidor: {problem}\n")

    cfg = load_config()
    requested = int(os.getenv("PORT", "8790"))
    if not server_mode and instance.already_running(requested):
        print("\nA AURA já está aberta neste PC.\n", flush=True)
        if os.getenv("NO_BROWSER", "0") != "1":
            webbrowser.open(f"http://127.0.0.1:{requested}")
        return
    RUNTIME_NETWORK["lan_ip"] = get_lan_ip()

    servers: list[uvicorn.Server] = []
    https_url = None

    if server_mode:
        # Modo Servidor / Docker / Nuvem (Render, Servidor TI CPA com Nginx/Caddy)
        RUNTIME_NETWORK["http_port"] = requested
        RUNTIME_NETWORK["https_port"] = None
        srv_cfg = uvicorn.Config(
            app,
            host="0.0.0.0",
            port=requested,
            proxy_headers=True,
            forwarded_allow_ips="*",
            log_level="info",
        )
        servers.append(uvicorn.Server(srv_cfg))
        print("\n===================================================")
        print(f"  AURA 2 CORP — Modo Servidor: http://0.0.0.0:{requested}")
        print("  Proteção por Login:          ATIVA (AURA_ACCESS_PASSWORD)")
        print("===================================================\n", flush=True)
    else:
        # Modo Piloto Local no PC (HTTP PC + HTTPS LAN para celular)
        http_port = _find_free_port(requested, host="127.0.0.1")
        RUNTIME_NETWORK["http_port"] = http_port
        http_cfg = uvicorn.Config(app, host="127.0.0.1", port=http_port, log_level="warning")
        servers.append(uvicorn.Server(http_cfg))

        if cfg.mobile_https_enabled and os.getenv("DISABLE_HTTPS", "0") != "1":
            certs = ensure_local_https_cert()
            if certs:
                cert_file, key_file = certs
                https_port = _find_free_port(http_port + 1, host="0.0.0.0")
                RUNTIME_NETWORK["https_port"] = https_port
                https_cfg = uvicorn.Config(
                    app,
                    host="0.0.0.0",
                    port=https_port,
                    ssl_certfile=str(cert_file),
                    ssl_keyfile=str(key_file),
                    log_level="warning",
                )
                servers.append(uvicorn.Server(https_cfg))
                https_url = f"https://{RUNTIME_NETWORK['lan_ip']}:{https_port}"

        pc_url = f"http://127.0.0.1:{http_port}"
        APP_URL["value"] = pc_url
        instance.register_servers(servers)
        print("\n===================================================")
        print(f"  AURA Corporativo (PC):      {pc_url}")
        if https_url:
            print(f"  AURA Corporativo (Celular): {https_url}")
        if is_auth_enabled():
            print("  Proteção por Login:         ATIVA")
        print("  (Mantenha esta janela aberta enquanto usar o app)")
        print("===================================================\n", flush=True)

        if os.getenv("NO_BROWSER", "0") != "1":
            def _open_browser() -> None:
                time.sleep(1.4)
                webbrowser.open(pc_url)

            threading.Thread(target=_open_browser, daemon=True).start()

    stop_event = asyncio.Event()
    watcher_task = asyncio.create_task(run_auto_flow_watcher(stop_event))
    notifier_task = asyncio.create_task(run_agenda_notifier_loop(stop_event))
    try:
        await asyncio.gather(*(srv.serve() for srv in servers))
    finally:
        stop_event.set()
        watcher_task.cancel()
        notifier_task.cancel()


if __name__ == "__main__":
    asyncio.run(_serve_all())
