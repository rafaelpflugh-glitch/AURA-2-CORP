"""Assistente de Voz Bidirecional em Tempo Real via Gemini 3.8 Live (áudio 16kHz in -> 24kHz out + tools)."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from google import genai
from google.genai import types

from config import AppConfig
from services.knowledge_base import search_knowledge_chunks
from services.memory import add_fact, list_facts, search_meetings
from services.radar import get_radar_snapshot
from services.sharepoint_hub import add_text_clip
from services.trello_bridge import create_card as trello_create_card, search_cards as trello_search_cards
from services.usage_tracker import record_audio_usage
from services.vaults import DEFAULT_VAULT_ID, VaultLockedError, get_vault, is_vault_encrypted, is_vault_unlocked
from storage import (
    create_agenda_item,
    list_agenda,
    list_meetings,
    load_meeting,
    save_meeting,
    update_agenda_item,
)

VOICE_LIVE_MODEL = "gemini-3.8-live"
VOICE_NAME = "Aoede"


def _build_voice_tools() -> list[types.Tool]:
    return [
        types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name="create_agenda_item",
                    description="Cria um compromisso, reunião, prazo ou lembrete na Agenda corporativa do usuário.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "title": types.Schema(type=types.Type.STRING, description="Título claro e objetivo do item"),
                            "date": types.Schema(type=types.Type.STRING, description="Data no formato YYYY-MM-DD (vazio se sem data definida)"),
                            "time": types.Schema(type=types.Type.STRING, description="Horário no formato HH:MM (vazio se sem hora definida)"),
                            "kind": types.Schema(type=types.Type.STRING, description="Tipo: reuniao, prazo ou lembrete"),
                            "participants": types.Schema(type=types.Type.STRING, description="Participantes ou setor"),
                            "notes": types.Schema(type=types.Type.STRING, description="Observações adicionais"),
                        },
                        required=["title"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="list_upcoming_agenda",
                    description="Consulta os próximos compromissos, prazos e lembretes pendentes na Agenda.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "limit": types.Schema(type=types.Type.INTEGER, description="Quantidade máxima (padrão 8)"),
                        },
                    ),
                ),
                types.FunctionDeclaration(
                    name="complete_agenda_item",
                    description="Marca um compromisso ou lembrete da Agenda como concluído pelo título aproximado.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "title_query": types.Schema(type=types.Type.STRING, description="Parte do título do item a concluir"),
                        },
                        required=["title_query"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="update_agenda_item",
                    description="Remarca um compromisso que já existe na Agenda (nova data e/ou horário). Nunca crie outro para remarcar.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "title_query": types.Schema(type=types.Type.STRING, description="Parte do título do compromisso"),
                            "date": types.Schema(type=types.Type.STRING, description="Nova data YYYY-MM-DD (vazio mantém)"),
                            "time": types.Schema(type=types.Type.STRING, description="Novo horário HH:MM (vazio mantém)"),
                        },
                        required=["title_query"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="search_meeting_memory",
                    description="Procura o que foi dito, combinado ou decidido nas reuniões. Use sempre que perguntarem sobre reuniões passadas e diga a reunião e a data.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={"query": types.Schema(type=types.Type.STRING, description="Pessoas e assunto procurados")},
                        required=["query"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="remember_fact",
                    description="Guarda na memória permanente algo sem data que o usuário pediu para lembrar.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={"text": types.Schema(type=types.Type.STRING, description="Frase curta e completa")},
                        required=["text"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="get_recent_meetings",
                    description="Lista os títulos e resumos curtos das reuniões recentes no cofre ativo.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "limit": types.Schema(type=types.Type.INTEGER, description="Quantidade máxima (padrão 5)"),
                        },
                    ),
                ),
                types.FunctionDeclaration(
                    name="add_note_to_current_meeting",
                    description="Registra uma anotação, ideia ou decisão falada pelo usuário dentro da reunião aberta atualmente.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "text": types.Schema(type=types.Type.STRING, description="Texto claro da anotação ou ideia"),
                            "speaker": types.Schema(type=types.Type.STRING, description="Autor da nota (padrão: Nota de voz)"),
                        },
                        required=["text"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="send_quick_clip",
                    description="Envia um texto rápido ou recado para a área de transferência / Clips do SharePoint.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "text": types.Schema(type=types.Type.STRING, description="Texto a enviar"),
                        },
                        required=["text"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="search_cpa_knowledge",
                    description="Pesquisa nos manuais técnicos, POPs, propostas, tabelas de Part Numbers e documentos do SharePoint da CPA retornando trechos com o nome exato do arquivo e página/aba.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "query": types.Schema(type=types.Type.STRING, description="Termo, código de peça, modelo ou assunto a buscar nos documentos da CPA"),
                        },
                        required=["query"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="get_radar_pending",
                    description="Lista todas as cobranças e pendências abertas ou atrasadas de todas as reuniões e da Agenda (Radar de Pendências).",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={},
                    ),
                ),
                types.FunctionDeclaration(
                    name="trello_create_card",
                    description="Cria um novo cartão no quadro padrão do Trello configurado pelo usuário.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "name": types.Schema(type=types.Type.STRING, description="Título do cartão"),
                            "desc": types.Schema(type=types.Type.STRING, description="Descrição ou detalhes"),
                        },
                        required=["name"],
                    ),
                ),
                types.FunctionDeclaration(
                    name="trello_search_cards",
                    description="Busca cartões abertos no Trello por nome do cliente, modelo, número de série ou título.",
                    behavior="NON_BLOCKING",
                    parameters=types.Schema(
                        type=types.Type.OBJECT,
                        properties={
                            "query": types.Schema(type=types.Type.STRING, description="Termo de busca no Trello"),
                        },
                        required=["query"],
                    ),
                ),
            ]
        )
    ]


def _build_system_instruction(cfg: AppConfig, vault_id: str, meeting_id: str) -> str:
    now = datetime.now()
    weekdays = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
    today_str = f"{now.strftime('%Y-%m-%d')} ({weekdays[now.weekday()]}), hora atual {now.strftime('%H:%M')}"

    vault_info = get_vault(vault_id) or {"name": "Geral CPA", "locked": False}
    meeting_ctx = ""
    if meeting_id and is_vault_unlocked(vault_id):
        try:
            m = load_meeting(meeting_id)
            # Reunião 100% local não vai para a nuvem nem como contexto
            if m and not m.get("local_only") and (m.get("vault_id") or DEFAULT_VAULT_ID) == vault_id:
                summary = ((m.get("final_minutes") or {}).get("executive_summary") or (m.get("live_analysis") or {}).get("summary") or "").strip()
                meeting_ctx = f"\nReunião aberta no momento: \"{m.get('title')}\" (cofre {vault_info['name']})."
                if summary:
                    meeting_ctx += f"\nResumo atual da reunião: {summary[:400]}"
        except VaultLockedError:
            pass

    pending_agenda = [a for a in list_agenda() if not a.get("done")][:6]
    agenda_ctx = ""
    if pending_agenda:
        lines = [f"- {a.get('date') or 'Sem data'} {a.get('time') or ''} | {a.get('title')}".strip() for a in pending_agenda]
        agenda_ctx = "\nAgenda pendente próxima:\n" + "\n".join(lines)

    facts = list_facts()[-30:]
    if facts:
        agenda_ctx += "\nO que o usuário pediu para você lembrar:\n" + "\n".join(f"- {f['text']}" for f in facts)

    return (
        "Você é a AURA, assistente de voz corporativa inteligente do Grupo CPA.\n"
        f"Data e hora atuais: {today_str}.\n"
        f"Contexto da empresa:\n{(cfg.company_context or '')[:900]}\n"
        f"Cofre ativo: {vault_info['name']}.{meeting_ctx}{agenda_ctx}\n\n"
        "REGRAS DE CONVERSA POR VOZ:\n"
        "1. Fale sempre em português do Brasil natural, fluido, amigável e executivo — como uma parceira de trabalho ágil.\n"
        "2. Seja objetiva e clara: respostas de voz ideais têm 1 a 3 frases diretas, sem listar asteriscos, markdown ou código.\n"
        "3. Nunca interrompa o usuário à toa; quando ele pedir para agendar algo, consultar a agenda, anotar uma ideia na reunião ou enviar um recado, execute a ferramenta correspondente e confirme em seguida por voz.\n"
        "4. Se o usuário falar 'amanhã', 'terça', 'essa semana', converta corretamente usando a data de hoje acima.\n"
        "5. Sobre reuniões passadas, consulte search_meeting_memory e diga de qual reunião e data veio. Se não encontrar, diga isso; nunca invente.\n"
    )


class GeminiLiveVoiceAssistant:
    """Ponte bidirecional WebSocket <-> Gemini 3.8 Live com voz natural e ferramentas corporativas."""

    def __init__(
        self,
        cfg: AppConfig,
        *,
        vault_id: str = DEFAULT_VAULT_ID,
        meeting_id: str = "",
        vad_mode: str = "auto",  # "auto" (1.6s silêncio) | "manual" (tocar para falar, zero corte)
        on_audio: Callable[[bytes], Awaitable[None]],
        on_event: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        self.cfg = cfg
        self.vault_id = (vault_id or DEFAULT_VAULT_ID).strip() or DEFAULT_VAULT_ID
        self.meeting_id = (meeting_id or "").strip()
        self.vad_mode = "manual" if vad_mode == "manual" else "auto"
        self.on_audio = on_audio
        self.on_event = on_event

        self._in_queue: asyncio.Queue[tuple[str, Any] | None] = asyncio.Queue(maxsize=250)
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._bytes_in = 0
        self._bytes_out = 0

    async def start(self) -> None:
        if not self.cfg.gemini_api_key:
            raise ValueError("Gemini API Key não configurada.")
        self._task = asyncio.create_task(self._run_session())

    async def send_audio(self, pcm_bytes: bytes) -> None:
        if self._stop_event.is_set() or not pcm_bytes:
            return
        try:
            self._in_queue.put_nowait(("audio", pcm_bytes))
        except asyncio.QueueFull:
            try:
                _ = self._in_queue.get_nowait()
                self._in_queue.put_nowait(("audio", pcm_bytes))
            except Exception:
                pass

    async def send_text(self, text: str) -> None:
        if self._stop_event.is_set() or not text.strip():
            return
        await self._in_queue.put(("text", text.strip()))

    async def send_activity_start(self) -> None:
        if not self._stop_event.is_set():
            await self._in_queue.put(("activity_start", None))

    async def send_activity_end(self) -> None:
        if not self._stop_event.is_set():
            await self._in_queue.put(("activity_end", None))

    async def stop(self) -> None:
        self._stop_event.set()
        try:
            self._in_queue.put_nowait(None)
        except Exception:
            pass
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=4.0)
            except Exception:
                self._task.cancel()
        # PCM16 16kHz in = 32000 B/s; PCM16 24kHz out = 48000 B/s
        if self._bytes_in > 0 or self._bytes_out > 0:
            record_audio_usage(
                model=VOICE_LIVE_MODEL,
                feature="Voz ao Vivo",
                audio_in_sec=self._bytes_in / 32000.0,
                audio_out_sec=self._bytes_out / 48000.0,
            )
            self._bytes_in = 0
            self._bytes_out = 0

    def _execute_tool(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Executa uma ferramenta corporativa localmente e retorna (tool_result, ui_action_event)."""
        args = args or {}

        if name == "create_agenda_item":
            title = str(args.get("title") or "").strip()
            if not title:
                return {"ok": False, "error": "Título obrigatório"}, None
            item = create_agenda_item(
                title=title,
                date=str(args.get("date") or ""),
                time=str(args.get("time") or ""),
                kind=str(args.get("kind") or "reuniao"),
                participants=str(args.get("participants") or ""),
                notes=str(args.get("notes") or ""),
            )
            label = f"Agendado: {item['title']}"
            if item.get("date"):
                label += f" ({item['date']}{' ' + item['time'] if item.get('time') else ''})"
            return {"ok": True, "item": item}, {"type": "action", "area": "agenda", "label": label}

        if name == "list_upcoming_agenda":
            limit = int(args.get("limit") or 8)
            items = [a for a in list_agenda() if not a.get("done")][:limit]
            summary = [
                {
                    "title": a.get("title"),
                    "date": a.get("date") or "sem data",
                    "time": a.get("time") or "",
                    "kind": a.get("kind"),
                }
                for a in items
            ]
            return {"ok": True, "count": len(summary), "items": summary}, None

        if name == "complete_agenda_item":
            q = str(args.get("title_query") or "").strip().lower()
            for a in list_agenda():
                if not a.get("done") and q and q in (a.get("title") or "").lower():
                    updated = update_agenda_item(a["id"], {"done": True})
                    return {"ok": True, "completed": updated["title"]}, {
                        "type": "action",
                        "area": "agenda",
                        "label": f"Concluído: {updated['title']}",
                    }
            return {"ok": False, "error": "Nenhum item pendente encontrado com esse nome."}, None

        if name == "update_agenda_item":
            q = str(args.get("title_query") or "").strip().lower()
            hits = [a for a in list_agenda() if not a.get("done") and q and q in (a.get("title") or "").lower()]
            if len(hits) != 1:
                options = [f"{a.get('title')} em {a.get('date')} {a.get('time') or ''}".strip() for a in hits[:4]]
                return {"ok": False, "error": "Pergunte qual destes." if hits else "Compromisso não encontrado.", "options": options}, None
            changes = {k: str(args.get(k) or "").strip() for k in ("date", "time")}
            changes = {k: v for k, v in changes.items() if v}
            valid = {"date": r"\d{4}-\d{2}-\d{2}", "time": r"([01]\d|2[0-3]):[0-5]\d"}
            if not changes or any(not re.fullmatch(valid[k], v) for k, v in changes.items()):
                return {"ok": False, "error": "Pergunte a nova data ou horário."}, None
            item = update_agenda_item(hits[0]["id"], changes) or hits[0]
            return {"ok": True, "item": item}, {
                "type": "action", "area": "agenda", "label": f"Remarcado: {item['title']} ({item['date']} {item.get('time') or ''})".replace(" )", ")"),
            }

        if name == "search_meeting_memory":
            if not is_vault_unlocked(self.vault_id):
                return {"ok": False, "error": "Cofre atual está trancado."}, None
            hits = search_meetings(str(args.get("query") or ""), self.vault_id, limit=5)
            return {"ok": True, "found": bool(hits), "results": [{k: h[k] for k in ("title", "date", "text")} for h in hits]}, None

        if name == "remember_fact":
            if is_vault_encrypted(self.vault_id):
                return {"ok": False, "error": "Em cofre criptografado eu não guardo na memória, porque ela não é criptografada."}, None
            try:
                fact = add_fact(str(args.get("text") or ""), "voz")
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}, None
            return {"ok": True}, {"type": "action", "area": "memory", "label": f"Guardado: {fact['text'][:80]}"}

        if name == "get_recent_meetings":
            if not is_vault_unlocked(self.vault_id):
                return {"ok": False, "error": "Cofre atual está trancado."}, None
            limit = int(args.get("limit") or 5)
            meetings = [m for m in list_meetings(vault_id=self.vault_id) if not m.get("local_only")][:limit]
            out = [
                {
                    "title": m.get("title"),
                    "date": (m.get("created_at") or "")[:10],
                    "has_minutes": m.get("has_minutes"),
                }
                for m in meetings
            ]
            return {"ok": True, "vault_id": self.vault_id, "meetings": out}, None

        if name == "add_note_to_current_meeting":
            text = str(args.get("text") or "").strip()
            if not text or not self.meeting_id:
                return {"ok": False, "error": "Nenhuma reunião aberta ou texto vazio."}, None
            try:
                m = load_meeting(self.meeting_id)
                if not m:
                    return {"ok": False, "error": "Reunião não encontrada."}, None
                seg = {
                    "id": datetime.now().strftime("%H%M%S"),
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "speaker": str(args.get("speaker") or "Nota de voz"),
                    "text": text,
                    "source": "voice_assistant",
                }
                m.setdefault("transcript", []).append(seg)
                save_meeting(m)
                return {"ok": True, "saved_to": m.get("title")}, {
                    "type": "action",
                    "area": "meeting",
                    "label": f"Anotado em \"{m.get('title')}\"",
                }
            except VaultLockedError:
                return {"ok": False, "error": "Cofre da reunião está trancado."}, None

        if name == "send_quick_clip":
            text = str(args.get("text") or "").strip()
            if not text:
                return {"ok": False, "error": "Texto vazio."}, None
            clip = add_text_clip(text, auto_copy=True)
            return {"ok": True, "clip_id": clip["id"], "copied_to_pc": clip.get("copied_to_pc", False)}, {
                "type": "action",
                "area": "sharepoint",
                "label": "Recado enviado para SharePoint / Clips",
            }

        if name == "search_cpa_knowledge":
            query = str(args.get("query") or "").strip()
            hits = search_knowledge_chunks(
                query,
                self.cfg.sharepoint_folder,
                top_k=4,
                knowledge_folders=self.cfg.knowledge_folders,
            )
            if not hits:
                return {"ok": True, "found": False, "message": "Nenhum trecho encontrado nos documentos do Cérebro CPA."}, None
            results = [
                {"source": f"{h['file']} ({h['location']})", "excerpt": h["text"][:450]}
                for h in hits
            ]
            return {"ok": True, "found": True, "results": results}, {
                "type": "action",
                "area": "knowledge",
                "label": f"Consultado Cérebro CPA ({hits[0]['file']})",
            }

        if name == "get_radar_pending":
            snap = get_radar_snapshot(self.vault_id)
            local_ids = {m["id"] for m in list_meetings(vault_id=self.vault_id) if m.get("local_only")} if is_vault_unlocked(self.vault_id) else set()
            open_items = [
                {
                    "title": x["title"],
                    "owner": x["owner"],
                    "deadline": x["deadline"],
                    "urgency": x["urgency"],
                    "meeting": x["meeting_title"],
                }
                for x in snap["items"]
                if not x["done"] and x["meeting_id"] not in local_ids
            ][:8]
            return {"ok": True, "counts": snap["counts"], "pending": open_items}, None

        return {"ok": False, "error": f"Ferramenta desconhecida: {name}"}, None

    async def _execute_tool_async(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        if name == "trello_create_card":
            try:
                card = await trello_create_card(
                    self.cfg.trello_api_key,
                    self.cfg.trello_token,
                    list_id=self.cfg.trello_default_list_id,
                    name=str(args.get("name") or ""),
                    desc=str(args.get("desc") or ""),
                )
                return {"ok": True, "card": card}, {
                    "type": "action",
                    "area": "trello",
                    "label": f"Trello criado: {card['name']}",
                }
            except Exception as exc:
                return {"ok": False, "error": str(exc)}, None

        if name == "trello_search_cards":
            try:
                found = await trello_search_cards(
                    self.cfg.trello_api_key,
                    self.cfg.trello_token,
                    query=str(args.get("query") or ""),
                    board_id=self.cfg.trello_board_id,
                    limit=5,
                )
                return {"ok": True, "count": len(found), "cards": found}, None
            except Exception as exc:
                return {"ok": False, "error": str(exc)}, None

        return self._execute_tool(name, args)

    async def _run_session(self) -> None:
        client = genai.Client(api_key=self.cfg.gemini_api_key, http_options={"api_version": "v1beta"})

        if self.vad_mode == "manual":
            vad_cfg = types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(disabled=True)
            )
        else:
            vad_cfg = types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,
                    silence_duration_ms=1600,
                )
            )

        live_cfg = types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            tools=_build_voice_tools(),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE_NAME)
                )
            ),
            realtime_input_config=vad_cfg,
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow()
            ),
            system_instruction=types.Content(
                parts=[types.Part(text=_build_system_instruction(self.cfg, self.vault_id, self.meeting_id))]
            ),
        )

        try:
            await self.on_event({"type": "status", "status": "connecting", "message": "Conectando à AURA ao vivo…"})
            async with client.aio.live.connect(model=VOICE_LIVE_MODEL, config=live_cfg) as session:
                await self.on_event({
                    "type": "status",
                    "status": "connected",
                    "vad_mode": self.vad_mode,
                    "message": "AURA pronta — pode falar!" if self.vad_mode == "auto" else "AURA conectada — toque para falar",
                })

                sender = asyncio.create_task(self._sender_loop(session))
                receiver = asyncio.create_task(self._receiver_loop(session))
                done, pending = await asyncio.wait(
                    {sender, receiver},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                for task in done:
                    exc = task.exception()
                    if exc and not isinstance(exc, asyncio.CancelledError):
                        raise exc
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            if not self._stop_event.is_set():
                await self.on_event({"type": "error", "message": f"Conexão de voz encerrada: {exc}"})

    async def _sender_loop(self, session: Any) -> None:
        while not self._stop_event.is_set():
            item = await self._in_queue.get()
            if item is None:
                break
            kind, payload = item
            if kind == "audio":
                self._bytes_in += len(payload)
                await session.send_realtime_input(
                    audio=types.Blob(data=payload, mime_type="audio/pcm;rate=16000")
                )
            elif kind == "text":
                await session.send_realtime_input(text=payload)
            elif kind == "activity_start":
                await session.send_realtime_input(activity_start=types.ActivityStart())
            elif kind == "activity_end":
                await session.send_realtime_input(activity_end=types.ActivityEnd())

    async def _receiver_loop(self, session: Any) -> None:
        while not self._stop_event.is_set():
            async for msg in session.receive():
                if self._stop_event.is_set():
                    return

                # 1. Execução assíncrona de ferramentas corporativas
                if msg.tool_call and msg.tool_call.function_calls:
                    responses: list[types.FunctionResponse] = []
                    for fc in msg.tool_call.function_calls:
                        result, ui_evt = await self._execute_tool_async(fc.name, dict(fc.args or {}))
                        responses.append(
                            types.FunctionResponse(
                                id=fc.id,
                                name=fc.name,
                                response=result,
                            )
                        )
                        if ui_evt:
                            await self.on_event(ui_evt)
                    if responses:
                        await session.send_tool_response(function_responses=responses)

                # 2. Áudio falado pela AURA + transcrições + interrupções
                sc = msg.server_content
                if not sc:
                    continue

                if sc.interrupted:
                    await self.on_event({"type": "interrupted"})

                if sc.input_transcription and sc.input_transcription.text:
                    await self.on_event({
                        "type": "input_transcript",
                        "text": sc.input_transcription.text,
                    })

                if sc.output_transcription and sc.output_transcription.text:
                    await self.on_event({
                        "type": "output_transcript",
                        "text": sc.output_transcription.text,
                    })

                if sc.model_turn and sc.model_turn.parts:
                    for part in sc.model_turn.parts:
                        if part.inline_data and part.inline_data.data:
                            self._bytes_out += len(part.inline_data.data)
                            await self.on_audio(part.inline_data.data)

                if sc.turn_complete:
                    await self.on_event({"type": "turn_complete"})
