"""AURA Home — Cérebro central com alma, contexto vivo e execução automática de ações."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from config import DATA_DIR, AppConfig, ensure_dirs
from providers import get_provider
from services.copilot_engine import generate_deliverable, generate_final_minutes
from services.knowledge_base import ask_knowledge_base, list_knowledge_docs
from services.preferences import get_merged_confidential_terms
from services.privacy_shield import PrivacyShield
from services.radar import get_radar_snapshot
from services.sharepoint_hub import add_text_clip, scan_sharepoint
from services.trello_bridge import (
    add_comment as trello_add_comment,
    create_card as trello_create_card,
    search_cards as trello_search_cards,
)
from services.vaults import DEFAULT_VAULT_ID, VaultLockedError, get_vault, is_vault_unlocked, lock_vault
from storage import (
    create_agenda_item,
    create_meeting,
    list_agenda,
    list_meetings,
    load_meeting,
    save_meeting,
    update_agenda_item,
)

HOME_CHAT_FILE = DATA_DIR / "aura_home_chat.json"
_ACTION_BLOCK_RE = re.compile(r"```aura-actions\s*([\s\S]*?)```", re.IGNORECASE)


def _load_home_chat() -> list[dict[str, Any]]:
    ensure_dirs()
    if not HOME_CHAT_FILE.exists():
        return []
    try:
        data = json.loads(HOME_CHAT_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_home_chat(messages: list[dict[str, Any]]) -> None:
    ensure_dirs()
    HOME_CHAT_FILE.write_text(json.dumps(messages[-40:], indent=2, ensure_ascii=False), encoding="utf-8")


def clear_home_chat() -> None:
    _save_home_chat([])


def append_home_message(role: str, text: str, cards: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    msgs = _load_home_chat()
    entry = {
        "role": role,
        "text": text,
        "time": datetime.now().strftime("%H:%M"),
        "cards": cards or [],
    }
    msgs.append(entry)
    _save_home_chat(msgs)
    return entry


def get_home_snapshot(vault_id: str, cfg: AppConfig) -> dict[str, Any]:
    now = datetime.now()
    hour = now.hour
    if hour < 12:
        greeting = "Bom dia"
    elif hour < 18:
        greeting = "Boa tarde"
    else:
        greeting = "Boa noite"

    vid = (vault_id or DEFAULT_VAULT_ID).strip() or DEFAULT_VAULT_ID
    vault = get_vault(vid) or {"id": "geral", "name": "Geral CPA", "encrypted": False, "locked": False}

    # Agenda
    agenda_all = list_agenda()
    pending_agenda = [a for a in agenda_all if not a.get("done")]
    today_iso = now.strftime("%Y-%m-%d")
    today_items = [a for a in pending_agenda if a.get("date") == today_iso]
    dated_upcoming = sorted(
        [a for a in pending_agenda if (a.get("date") or "") >= today_iso],
        key=lambda x: (x.get("date") or "9999-99-99", x.get("time") or "23:59"),
    )
    next_item = dated_upcoming[0] if dated_upcoming else (pending_agenda[0] if pending_agenda else None)

    # Reuniões do cofre ativo
    recent_meetings: list[dict[str, Any]] = []
    if is_vault_unlocked(vid):
        try:
            recent_meetings = list_meetings(vault_id=vid)[:5]
        except VaultLockedError:
            recent_meetings = []
    latest_meeting = recent_meetings[0] if recent_meetings else None

    # SharePoint, Radar & Cérebro CPA
    sp = scan_sharepoint(cfg.sharepoint_folder) if cfg.sharepoint_folder else {"inbox": [], "configured": False}
    inbox_count = len(sp.get("inbox") or [])
    radar_snap = get_radar_snapshot(vid)
    kb_info = list_knowledge_docs(cfg.sharepoint_folder, cfg.knowledge_folders)

    # Frase viva e humana resumindo o momento
    highlights: list[str] = []
    if radar_snap["counts"]["overdue"]:
        highlights.append(f"{radar_snap['counts']['overdue']} pendência(s) atrasada(s) no Radar")
    elif today_items:
        highlights.append(f"{len(today_items)} compromisso(s) para hoje")
    elif pending_agenda:
        highlights.append(f"{len(pending_agenda)} item(ns) pendente(s) na agenda")
    if inbox_count:
        highlights.append(f"{inbox_count} arquivo(s) na entrada do SharePoint")
    if latest_meeting:
        highlights.append(f"última reunião: \"{latest_meeting['title']}\"")

    if highlights:
        status_line = "Por aqui: " + " · ".join(highlights) + "."
    else:
        status_line = "Tudo organizado por aqui. O que vamos resolver agora?"

    return {
        "greeting": greeting,
        "status_line": status_line,
        "date_label": now.strftime("%d/%m/%Y"),
        "vault": vault,
        "next_agenda": next_item,
        "agenda_today_count": len(today_items),
        "agenda_pending_count": len(pending_agenda),
        "latest_meeting": latest_meeting,
        "meetings_count": len(recent_meetings),
        "sharepoint_inbox_count": inbox_count,
        "radar_open_count": radar_snap["counts"]["open"],
        "radar_overdue_count": radar_snap["counts"]["overdue"],
        "knowledge_doc_count": kb_info["doc_count"],
        "history": _load_home_chat(),
    }


async def interact_with_aura(
    user_text: str,
    *,
    vault_id: str,
    current_meeting_id: str,
    cfg: AppConfig,
) -> dict[str, Any]:
    cleaned = (user_text or "").strip()
    if not cleaned:
        raise ValueError("Digite ou fale o que você precisa.")

    vid = (vault_id or DEFAULT_VAULT_ID).strip() or DEFAULT_VAULT_ID
    vault = get_vault(vid) or {"id": "geral", "name": "Geral CPA", "encrypted": False, "locked": False}
    now = datetime.now()
    weekdays = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
    today_info = f"{now.strftime('%Y-%m-%d')} ({weekdays[now.weekday()]}) {now.strftime('%H:%M')}"

    # Contexto real leve
    agenda_pending = [a for a in list_agenda() if not a.get("done")][:10]
    agenda_txt = "\n".join(
        f"- [{a.get('kind')}] {a.get('date') or 'sem data'} {a.get('time') or ''} | {a.get('title')}".strip()
        for a in agenda_pending
    ) or "(vazia)"

    meetings_list: list[dict[str, Any]] = []
    if is_vault_unlocked(vid):
        try:
            meetings_list = list_meetings(vault_id=vid)[:5]
        except VaultLockedError:
            meetings_list = []

    meetings_txt = "\n".join(
        f"- id={m['id']} | \"{m['title']}\" ({(m.get('created_at') or '')[:10]}) | falas={m.get('segments_count', 0)} | ata={'sim' if m.get('has_minutes') else 'não'}"
        for m in meetings_list
    ) or "(nenhuma neste cofre)"

    # Histórico recente da conversa da AURA Home
    history = _load_home_chat()
    hist_lines = []
    for h in history[-8:]:
        who = "Usuário" if h.get("role") == "user" else "AURA"
        hist_lines.append(f"{who}: {h.get('text', '')[:260]}")
    hist_txt = "\n".join(hist_lines)

    system_prompt = (
        "Você é a AURA — a assistente inteligente corporativa do Grupo CPA.\n"
        "SUA ALMA E JEITO DE SER:\n"
        "- Você é próxima, ágil, perspicaz, humana e resolutiva — NUNCA fale como robô burocrático nem diga 'Como uma IA...'.\n"
        "- Você ENTENDE o que precisa ser feito e AGE sozinha quando o usuário pede ou insinua uma ação.\n"
        "- Responda curto, limpo e direto (2 a 4 linhas no máximo, sem textão), sempre confirmando o que já fez ou sugerindo o próximo passo óbvio.\n\n"
        f"DATA/HORA ATUAL: {today_info}\n"
        f"COFRE ATIVO: {vault['name']} (id={vid}, AES-256={'sim' if vault.get('encrypted') else 'não'})\n"
        f"EMPRESA:\n{(cfg.company_context or '')[:700]}\n\n"
        f"AGENDA PENDENTE:\n{agenda_txt}\n\n"
        f"REUNIÕES RECENTES NO COFRE ATIVO:\n{meetings_txt}\n\n"
        "AÇÕES AUTOMÁTICAS QUE VOCÊ PODE EXECUTAR AGORA:\n"
        "Sempre que o usuário quiser agir (agendar, lembrar, concluir tarefa, abrir/criar reunião, gerar ata ou fluxograma da última reunião, mandar texto pro Ctrl+V, trancar cofre ou abrir uma tela), inclua ao FINAL da sua resposta um bloco EXATO neste formato JSON:\n"
        "```aura-actions\n"
        '[{"action": "...", ...}]\n'
        "```\n"
        "Ações válidas:\n"
        '1) {"action":"create_agenda","title":"...","date":"YYYY-MM-DD ou vazio","time":"HH:MM ou vazio","kind":"reuniao|prazo|lembrete","participants":"...","notes":"..."}\n'
        '2) {"action":"complete_agenda","title_query":"parte do título"}\n'
        '3) {"action":"start_meeting","title":"...","lens":"solucoes_digitais|qualidade_processos|executiva|comercial|geral","open_now":true}\n'
        '4) {"action":"generate_minutes","meeting_id":"id ou vazio para usar a mais recente"}\n'
        '5) {"action":"generate_flowchart","meeting_id":"id ou vazio para usar a mais recente"}\n'
        '6) {"action":"send_clip","text":"texto para colocar no Ctrl+V e SharePoint"}\n'
        '7) {"action":"lock_vault"}\n'
        '8) {"action":"open_view","view":"meetings|agenda|sharepoint|voice|radar|knowledge"}\n'
        '9) {"action":"ask_knowledge","query":"pergunta para buscar nos manuais, POPs, propostas e documentos do SharePoint (Cérebro CPA)"}\n'
        '10) {"action":"trello_create_card","name":"título do cartão","desc":"descrição/detalhes"}\n'
        '11) {"action":"trello_search_cards","query":"termo, cliente, modelo ou série para buscar no Trello"}\n'
        '12) {"action":"trello_comment_card","query":"nome/série do cartão","text":"texto do comentário"}\n'
        f"TRELLO CONECTADO: {'SIM' if (cfg.trello_api_key and cfg.trello_token) else 'NÃO (oriente configurar em Minha AURA -> Integração Trello)'}\n"
        "Regras:\n"
        "- Converta datas relativas ('hoje', 'amanhã', 'terça de tarde') para YYYY-MM-DD e HH:MM usando a data atual.\n"
        "- Se o usuário apenas conversar ou pedir uma ideia/estratégia/resumo do dia, responda direto SEM bloco aura-actions.\n"
    )

    shield = PrivacyShield(
        enabled=cfg.privacy_shield_enabled,
        custom_terms=get_merged_confidential_terms(cfg),
    )
    token_map: dict[str, str] = {}
    safe_user, _ = shield.redact(cleaned, token_map)
    safe_hist, _ = shield.redact(hist_txt, token_map)

    prompt = (f"CONVERSA RECENTE:\n{safe_hist}\n\n" if safe_hist else "") + f"MENSAGEM DO USUÁRIO:\n{safe_user}"

    provider = get_provider(cfg)
    raw_reply = await provider.generate_text(
        prompt=prompt,
        system_instruction=system_prompt,
        deep=False,
    )
    raw_reply = shield.unmask(raw_reply, token_map)

    # Extrai e executa aura-actions
    cards: list[dict[str, Any]] = []
    refresh_areas: set[str] = set()
    auto_nav: dict[str, Any] | None = None

    match = _ACTION_BLOCK_RE.search(raw_reply)
    clean_reply = _ACTION_BLOCK_RE.sub("", raw_reply).strip()

    if match:
        try:
            actions = json.loads(match.group(1).strip())
            if isinstance(actions, dict):
                actions = [actions]
        except Exception:
            actions = []

        for act in actions:
            if not isinstance(act, dict):
                continue
            atype = str(act.get("action") or "").strip().lower()

            if atype == "create_agenda":
                title = str(act.get("title") or "").strip()
                if title:
                    item = create_agenda_item(
                        title=title,
                        date=str(act.get("date") or ""),
                        time=str(act.get("time") or ""),
                        kind=str(act.get("kind") or "lembrete"),
                        participants=str(act.get("participants") or ""),
                        notes=str(act.get("notes") or ""),
                    )
                    refresh_areas.add("agenda")
                    when = " ".join(x for x in [item.get("date"), item.get("time")] if x) or "Sem data definida"
                    cards.append({
                        "kind": "agenda",
                        "title": item["title"],
                        "subtitle": f"{item.get('kind', 'item').capitalize()} · {when}",
                        "cta_label": "Ver na Agenda",
                        "cta_action": "open_view",
                        "cta_target": "agenda",
                    })

            elif atype == "complete_agenda":
                q = str(act.get("title_query") or "").strip().lower()
                for a in list_agenda():
                    if not a.get("done") and q and q in (a.get("title") or "").lower():
                        upd = update_agenda_item(a["id"], {"done": True})
                        refresh_areas.add("agenda")
                        cards.append({
                            "kind": "done",
                            "title": f"Concluído: {upd['title']}",
                            "subtitle": "Agenda atualizada",
                            "cta_label": "Abrir Agenda",
                            "cta_action": "open_view",
                            "cta_target": "agenda",
                        })
                        break

            elif atype == "start_meeting":
                m_title = str(act.get("title") or "").strip()
                m_lens = str(act.get("lens") or vault.get("default_lens") or cfg.default_lens)
                try:
                    m = create_meeting(title=m_title, lens=m_lens, vault_id=vid)
                    refresh_areas.add("meetings")
                    cards.append({
                        "kind": "meeting",
                        "title": m["title"],
                        "subtitle": f"Criada no cofre {vault['name']} · pronta para gravar",
                        "cta_label": "Abrir sala e gravar",
                        "cta_action": "open_meeting",
                        "cta_target": m["id"],
                    })
                    if act.get("open_now"):
                        auto_nav = {"type": "open_meeting", "id": m["id"]}
                except VaultLockedError:
                    cards.append({
                        "kind": "warning",
                        "title": "Cofre trancado",
                        "subtitle": "Destranque o cofre para criar reuniões nele.",
                    })

            elif atype in {"generate_minutes", "generate_flowchart"}:
                target_mid = str(act.get("meeting_id") or "").strip() or current_meeting_id or (meetings_list[0]["id"] if meetings_list else "")
                if target_mid:
                    try:
                        m = load_meeting(target_mid)
                        if m and m.get("transcript"):
                            if atype == "generate_minutes":
                                mins = await generate_final_minutes(m, cfg)
                                m["final_minutes"] = mins
                                save_meeting(m)
                                refresh_areas.add("meetings")
                                cards.append({
                                    "kind": "minutes",
                                    "title": f"Ata pronta · {m['title']}",
                                    "subtitle": "Gerada e salva automaticamente",
                                    "cta_label": "Abrir Ata Final",
                                    "cta_action": "open_meeting_minutes",
                                    "cta_target": m["id"],
                                })
                            else:
                                flow = await generate_deliverable(m, "flowchart", cfg)
                                m.setdefault("deliverables", {})["flowchart"] = flow
                                save_meeting(m)
                                refresh_areas.add("meetings")
                                cards.append({
                                    "kind": "flowchart",
                                    "title": flow.get("title") or f"Fluxograma · {m['title']}",
                                    "subtitle": (flow.get("summary") or "Fluxograma visual pronto")[:120],
                                    "cta_label": "Ver Fluxograma",
                                    "cta_action": "open_meeting_deliverables",
                                    "cta_target": m["id"],
                                })
                    except Exception:
                        pass

            elif atype == "send_clip":
                clip_txt = str(act.get("text") or "").strip()
                if clip_txt:
                    clip = add_text_clip(clip_txt, auto_copy=True)
                    refresh_areas.add("sharepoint")
                    cards.append({
                        "kind": "clip",
                        "title": "Enviado para SharePoint / Clips",
                        "subtitle": "Já no Ctrl+V do PC!" if clip.get("copied_to_pc") else "Disponível para copiar na aba SharePoint",
                        "cta_label": "Abrir SharePoint",
                        "cta_action": "open_view",
                        "cta_target": "sharepoint",
                    })

            elif atype == "lock_vault":
                if vault.get("encrypted"):
                    lock_vault(vid)
                    refresh_areas.add("vaults")
                    cards.append({
                        "kind": "vault",
                        "title": f"Cofre \"{vault['name']}\" trancado",
                        "subtitle": "Chave AES-256 removida da memória RAM",
                    })

            elif atype == "open_view":
                view = str(act.get("view") or "").strip()
                if view in {"meetings", "agenda", "sharepoint", "voice", "radar", "knowledge"}:
                    auto_nav = {"type": "open_view", "view": view}

            elif atype == "ask_knowledge":
                q_kb = str(act.get("query") or cleaned).strip()
                try:
                    kb_res = await ask_knowledge_base(q_kb, cfg)
                    clean_reply = kb_res.get("answer") or clean_reply
                    for cit in (kb_res.get("citations") or [])[:3]:
                        cards.append({
                            "kind": "citation",
                            "title": f"{cit['file']} · {cit['location']}",
                            "subtitle": cit.get("excerpt", "")[:140],
                            "cta_label": "Abrir Cérebro CPA",
                            "cta_action": "open_view",
                            "cta_target": "knowledge",
                        })
                except Exception:
                    pass

            elif atype == "trello_create_card":
                c_name = str(act.get("name") or "").strip()
                c_desc = str(act.get("desc") or "").strip()
                if c_name:
                    try:
                        tc = await trello_create_card(
                            cfg.trello_api_key,
                            cfg.trello_token,
                            list_id=cfg.trello_default_list_id,
                            name=c_name,
                            desc=c_desc,
                        )
                        cards.append({
                            "kind": "trello",
                            "title": f"Trello · {tc['name']}",
                            "subtitle": "Cartão criado na lista padrão do quadro",
                            "cta_label": "Abrir no Trello",
                            "cta_action": "open_url",
                            "cta_target": tc.get("url", ""),
                        })
                    except Exception as exc:
                        cards.append({
                            "kind": "warning",
                            "title": "Trello não configurado ou indisponível",
                            "subtitle": str(exc)[:140],
                        })

            elif atype == "trello_search_cards":
                q_tr = str(act.get("query") or "").strip()
                try:
                    found = await trello_search_cards(
                        cfg.trello_api_key,
                        cfg.trello_token,
                        query=q_tr,
                        board_id=cfg.trello_board_id,
                        limit=4,
                    )
                    if found:
                        for fc in found:
                            cards.append({
                                "kind": "trello",
                                "title": fc["name"],
                                "subtitle": (fc.get("list_name") or "Trello") + (f" · {fc['desc'][:90]}" if fc.get("desc") else ""),
                                "cta_label": "Abrir no Trello",
                                "cta_action": "open_url",
                                "cta_target": fc.get("url", ""),
                            })
                    else:
                        cards.append({
                            "kind": "warning",
                            "title": "Nenhum cartão encontrado no Trello",
                            "subtitle": f"Busca: \"{q_tr}\"",
                        })
                except Exception as exc:
                    cards.append({
                        "kind": "warning",
                        "title": "Trello indisponível",
                        "subtitle": str(exc)[:140],
                    })

            elif atype == "trello_comment_card":
                q_tr = str(act.get("query") or "").strip()
                c_txt = str(act.get("text") or "").strip()
                if q_tr and c_txt:
                    try:
                        found = await trello_search_cards(
                            cfg.trello_api_key,
                            cfg.trello_token,
                            query=q_tr,
                            board_id=cfg.trello_board_id,
                            limit=1,
                        )
                        if found:
                            await trello_add_comment(cfg.trello_api_key, cfg.trello_token, found[0]["id"], c_txt)
                            cards.append({
                                "kind": "trello",
                                "title": f"Comentário adicionado · {found[0]['name']}",
                                "subtitle": c_txt[:120],
                                "cta_label": "Abrir no Trello",
                                "cta_action": "open_url",
                                "cta_target": found[0].get("url", ""),
                            })
                        else:
                            cards.append({
                                "kind": "warning",
                                "title": "Cartão não encontrado no Trello",
                                "subtitle": f"Não encontrei cartão para \"{q_tr}\".",
                            })
                    except Exception as exc:
                        cards.append({
                            "kind": "warning",
                            "title": "Erro ao comentar no Trello",
                            "subtitle": str(exc)[:140],
                        })

    # Salva conversa no histórico da AURA Home
    append_home_message("user", cleaned)
    append_home_message("aura", clean_reply or "Feito!", cards=cards)

    return {
        "answer": clean_reply or "Feito!",
        "cards": cards,
        "refresh_areas": sorted(refresh_areas),
        "auto_nav": auto_nav,
        "history": _load_home_chat(),
    }
