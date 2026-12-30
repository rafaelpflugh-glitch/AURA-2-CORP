"""Cérebro estratégico do CPA Copilot — com Escudo LGPD, Lentes Especializadas, Resoluções e Reprocessamento."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import datetime
from typing import Any

import httpx
from google import genai

from config import AppConfig
from providers import get_provider
from services.closing import apply_confirmed_closing
from services.preferences import (
    get_lens_map,
    get_merged_confidential_terms,
    load_preferences,
)
from services.privacy_shield import PrivacyShield
from storage import (
    build_cross_meeting_memory,
    create_agenda_item,
    format_attachments_text,
    format_transcript_text,
    list_agenda,
    save_meeting,
    update_agenda_item,
)

MEETING_LENSES: dict[str, dict[str, str]] = {
    "solucoes_digitais": {
        "label": "Soluções Digitais & Negócios",
        "guidance": (
            "LENTE ATIVA: SOLUÇÕES DIGITAIS & NOVOS NEGÓCIOS. "
            "Priorize identificar dores da carteira atual, oportunidades de receita recorrente "
            "(assinatura, locação de hardware/software, monitoramento IoT, automação, serviços gerenciados), "
            "sinergias entre software e eletrônica, pilotos enxutos de 30 dias e riscos comerciais."
        ),
    },
    "qualidade_processos": {
        "label": "Qualidade & Processos CPA",
        "guidance": (
            "LENTE ATIVA: QUALIDADE, FLUXOGRAMAS & ORGANIZAÇÃO INTERNA. "
            "Priorize mapear gargalos operacionais, etapas de processos reais (entrada → execução → entrega), "
            "definição clara de setores e responsabilidades (quem executa, quem aprova, quem apoia — Matriz RACI), "
            "motivos de baixa adesão a ferramentas e melhorias práticas de qualidade/POPs."
        ),
    },
    "executiva": {
        "label": "Executiva & Diretoria",
        "guidance": (
            "LENTE ATIVA: REUNIÃO EXECUTIVA. "
            "Priorize metas, KPIs, orçamento, aprovações estratégicas, governança, prazos e responsáveis."
        ),
    },
    "comercial": {
        "label": "Comercial & Clientes",
        "guidance": (
            "LENTE ATIVA: REUNIÃO COMERCIAL. "
            "Priorize dores do cliente, objeções, precificação, diferenciais competitivos, escopo de proposta e fechamento."
        ),
    },
    "geral": {
        "label": "Geral",
        "guidance": (
            "LENTE ATIVA: GERAL. "
            "Extraia fatos, decisões, ideias, riscos e encaminhamentos com clareza executiva."
        ),
    },
}

LIVE_ANALYSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "status": {"type": "string", "enum": ["em_discussao", "decidido", "pendente"]},
                    "key_points": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "status", "key_points"],
            },
        },
        "resolutions": {
            "type": "array",
            "description": "Decisões ou resoluções tomadas ou em definição na reunião.",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "rationale": {"type": "string"},
                    "owner": {"type": "string"},
                    "deadline": {"type": "string"},
                    "status": {"type": "string", "enum": ["aprovada", "pendente", "revisitar"]},
                },
                "required": ["title", "status"],
            },
        },
        "ideas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "category": {"type": "string"},
                    "description": {"type": "string"},
                    "owner": {"type": "string"},
                },
                "required": ["title", "category", "description"],
            },
        },
        "possibilities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "opportunity_type": {"type": "string"},
                    "why_it_fits": {"type": "string"},
                    "suggested_pilot": {"type": "string"},
                    "impact": {"type": "string", "enum": ["alto", "medio", "baixo"]},
                },
                "required": ["title", "opportunity_type", "why_it_fits", "suggested_pilot", "impact"],
            },
        },
        "suggested_questions": {"type": "array", "items": {"type": "string"}},
        "risks_and_watchouts": {"type": "array", "items": {"type": "string"}},
        "memory_followups": {
            "type": "array",
            "description": "Pendências ou compromissos de reuniões anteriores que se conectam ao tema atual ou merecem cobrança/retomada hoje (deixe vazio se não houver histórico relevante).",
            "items": {"type": "string"},
        },
        "action_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "task": {"type": "string"},
                    "owner": {"type": "string"},
                    "deadline": {"type": "string"},
                    "priority": {"type": "string", "enum": ["alta", "media", "baixa"]},
                },
                "required": ["task", "owner", "priority"],
            },
        },
    },
    "required": [
        "summary",
        "topics",
        "resolutions",
        "ideas",
        "possibilities",
        "suggested_questions",
        "risks_and_watchouts",
        "memory_followups",
        "action_items",
    ],
}

FLOWCHART_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "mermaid_code": {
            "type": "string",
            "description": (
                "Código Mermaid válido começando com 'flowchart TD' ou 'flowchart LR'. "
                "SEMPRE coloque TODOS os rótulos entre aspas duplas, ex: A[\"Entrada de Máquina\"] --> B{\"Peça em estoque?\"}. "
                "NÃO use blocos ```mermaid nem tags HTML."
            ),
        },
        "bottlenecks": {"type": "array", "items": {"type": "string"}},
        "improvements": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "summary", "mermaid_code", "bottlenecks", "improvements"],
}

FINAL_MINUTES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "executive_summary": {"type": "string"},
        "resolutions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "rationale": {"type": "string"},
                    "owner": {"type": "string"},
                    "deadline": {"type": "string"},
                    "status": {"type": "string", "enum": ["aprovada", "pendente", "revisitar"]},
                },
                "required": ["title", "status"],
            },
        },
        "organized_ideas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "category": {"type": "string"},
                    "details": {"type": "string"},
                },
                "required": ["title", "category", "details"],
            },
        },
        "strategic_possibilities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "business_model": {"type": "string"},
                    "next_step_pilot": {"type": "string"},
                },
                "required": ["title", "business_model", "next_step_pilot"],
            },
        },
        "risks": {"type": "array", "items": {"type": "string"}},
        "action_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "task": {"type": "string"},
                    "owner": {"type": "string"},
                    "deadline": {"type": "string"},
                    "priority": {"type": "string", "enum": ["alta", "media", "baixa"]},
                },
                "required": ["task", "owner", "priority"],
            },
        },
    },
    "required": [
        "executive_summary",
        "resolutions",
        "organized_ideas",
        "strategic_possibilities",
        "risks",
        "action_items",
    ],
}


def _check_local_only_policy(meeting: dict[str, Any], cfg: AppConfig) -> None:
    if not meeting.get("local_only"):
        return
    prefs = load_preferences(cfg)
    if not (prefs.keys.ollama_base_url or cfg.openai_compat_base_url):
        raise ValueError(
            "Esta reunião está marcada como '100% Local' (sigilo máximo). "
            "Configure o endereço do servidor Ollama local em 'Minha AURA' para processar offline."
        )


def _get_lens_info(lens_key: str | None) -> dict[str, str]:
    lens_map = get_lens_map()
    key = lens_key or "solucoes_digitais"
    if key in lens_map:
        return lens_map[key]
    if key in MEETING_LENSES:
        return MEETING_LENSES[key]
    return next(iter(lens_map.values()), MEETING_LENSES["solucoes_digitais"])


def _get_lens_guidance(lens_key: str | None) -> str:
    return _get_lens_info(lens_key)["guidance"]


def _build_system_instruction(cfg: AppConfig, lens_key: str | None = None) -> str:
    prefs = load_preferences(cfg)
    ident = prefs.identity
    tone_map = {
        "direta": "direto ao ponto, objetivo e sem rodeios",
        "executiva": "sóbrio, executivo, estratégico e objetivo",
        "amigavel": "cordial, acessível, colaborativo e claro",
    }
    detail_map = {
        "resumida": "Seja enxuto e priorize apenas decisões e próximos passos críticos.",
        "padrao": "Equilibre contexto estratégico com objetividade operacional.",
        "detalhada": "Entregue análise aprofundada com justificativas, nuances e riscos completos.",
    }
    tone_desc = tone_map.get(ident.tone, tone_map["executiva"])
    detail_desc = detail_map.get(ident.minutes_detail, detail_map["padrao"])
    glossary_block = (
        f"\nGLOSSÁRIO CORPORATIVO (respeite a grafia e contexto destes termos): {', '.join(prefs.glossary[:40])}"
        if prefs.glossary
        else ""
    )
    user_block = f"\nUSUÁRIO PRINCIPAL: {ident.user_name}" if ident.user_name else ""

    return f"""Você é {ident.name or 'AURA'} Corporativo — copiloto estratégico de reuniões do Grupo CPA, conselheiro sênior de negócios, gestão de qualidade, tecnologia, software e eletrônica/IoT.

CONTEXTO DA EMPRESA:
{cfg.company_context}{user_block}{glossary_block}

{_get_lens_guidance(lens_key)}

REGRAS:
1. Trabalhe sempre em português do Brasil com tom {tone_desc}. {detail_desc}
2. Nunca invente fatos que não estejam na transcrição — separe com clareza o que foi falado na reunião versus as POSSIBILIDADES sugeridas por você.
3. Se encontrar tokens mascarados pelo Escudo de Privacidade (como [CPF_1], [CNPJ_1], [CONFIDENCIAL_1]), preserve esses tokens exatamente como estão na resposta para que sejam restaurados localmente."""


def _attach_resolution_ids(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for item in items or []:
        row = dict(item)
        row.setdefault("id", f"res_{uuid.uuid4().hex[:8]}")
        row.setdefault("status", "pendente")
        out.append(row)
    return out


def _prepare_extra_context(meeting: dict[str, Any], cfg: AppConfig, shield: PrivacyShield, token_map: dict[str, str]) -> str:
    parts: list[str] = []
    prefs = load_preferences(cfg)
    allow_local = bool(meeting.get("local_only")) or prefs.ai.preset == "local_only" or cfg.ai_provider == "openai_compat"
    memory = build_cross_meeting_memory(
        meeting.get("id", ""),
        vault_id=meeting.get("vault_id", "geral"),
        allow_local_only=allow_local,
    )
    if memory:
        safe_mem, _ = shield.redact(memory, token_map)
        parts.append(f"MEMÓRIA DE REUNIÕES ANTERIORES (pendências e decisões recentes):\n{safe_mem}")

    atts = format_attachments_text(meeting)
    if atts:
        safe_atts, _ = shield.redact(atts, token_map)
        parts.append(f"DOCUMENTOS DE REFERÊNCIA ANEXADOS A ESTA REUNIÃO:\n{safe_atts}")

    return "\n\n".join(parts)


async def analyze_live_meeting(
    meeting: dict[str, Any],
    cfg: AppConfig,
    focus: str = "",
) -> dict[str, Any]:
    _check_local_only_policy(meeting, cfg)
    transcript_text = format_transcript_text(meeting)
    if not transcript_text.strip():
        raise ValueError("Ainda não há transcrição nesta reunião para analisar.")

    shield = PrivacyShield(cfg.privacy_shield_enabled, get_merged_confidential_terms(cfg))
    token_map: dict[str, str] = {}
    safe_title, _ = shield.redact(meeting.get("title", ""), token_map)
    safe_participants, _ = shield.redact(meeting.get("participants", ""), token_map)
    safe_transcript, _ = shield.redact(transcript_text, token_map)
    safe_focus, _ = shield.redact(focus.strip(), token_map)
    extra_ctx = _prepare_extra_context(meeting, cfg, shield, token_map)

    provider = get_provider(cfg, local_only=bool(meeting.get("local_only")))
    prompt = f"""Analise de forma concisa (respostas curtas de 1 frase por item) a transcrição abaixo.

METADADOS:
- Título: {safe_title}
- Participantes: {safe_participants or "Não informados"}
{f"- Foco: {safe_focus}" if safe_focus else ""}

{extra_ctx}

TRANSCRIÇÃO:
{safe_transcript}

Regras de concisão:
- summary: 2 frases objetivas.
- topics: máx. 4 tópicos (1 a 3 bullets curtos cada).
- resolutions: apenas decisões reais ou pendentes.
- ideas: máx. 4 ideias levantadas.
- possibilities: 2 a 3 oportunidades práticas com piloto enxuto.
- suggested_questions: 2 a 3 perguntas curtas para fazer agora.
- risks_and_watchouts: 1 a 3 alertas objetivos.
- memory_followups: pendências relevantes de reuniões anteriores (vazio se não houver).
- action_items: tarefas/prazos mencionados."""

    raw_result = await provider.generate_json(
        prompt=prompt,
        system_instruction=_build_system_instruction(cfg, meeting.get("lens")),
        schema=LIVE_ANALYSIS_SCHEMA,
        deep=False,
    )
    result = shield.unmask_value(raw_result, token_map)
    result["resolutions"] = _attach_resolution_ids(result.get("resolutions") or [])
    result["updated_at"] = datetime.now().strftime("%H:%M")
    result["provider_used"] = provider.name
    result["redacted_count"] = len(token_map)
    return result


def _build_minutes_markdown(meeting: dict[str, Any], data: dict[str, Any]) -> str:
    """Monta a Ata Executiva em Markdown instantaneamente a partir do JSON estruturado (2x mais rápido)."""
    title = meeting.get("title") or "Reunião"
    created = (meeting.get("created_at") or "").replace("T", " ")[:16]
    participants = meeting.get("participants") or "Não informados"
    lens_label = (MEETING_LENSES.get(meeting.get("lens") or "solucoes_digitais") or {}).get("label", "Geral")

    lines = [
        f"# Ata Executiva — {title}",
        "",
        f"- **Data:** {created}",
        f"- **Participantes:** {participants}",
        f"- **Lente de Análise:** {lens_label}",
        "",
        "## Resumo Executivo",
        data.get("executive_summary") or "_Sem resumo._",
        "",
    ]

    resolutions = data.get("resolutions") or []
    if resolutions:
        lines.append("## Resoluções & Decisões")
        for r in resolutions:
            st = (r.get("status") or "pendente").upper()
            meta = " · ".join(x for x in [r.get("owner"), r.get("deadline")] if x)
            suffix = f" _({meta})_" if meta else ""
            lines.append(f"- **[{st}] {r.get('title', '')}**{suffix}")
            if r.get("rationale"):
                lines.append(f"  - {r['rationale']}")
        lines.append("")

    ideas = data.get("organized_ideas") or []
    if ideas:
        lines.append("## Ideias Levantadas")
        for i in ideas:
            cat = i.get("category") or "Geral"
            lines.append(f"- **{i.get('title', '')}** ({cat}): {i.get('details', '')}")
        lines.append("")

    poss = data.get("strategic_possibilities") or []
    if poss:
        lines.append("## Possibilidades & Oportunidades Sugeridas")
        for p in poss:
            lines.append(f"- **{p.get('title', '')}** — {p.get('business_model', '')}")
            if p.get("next_step_pilot"):
                lines.append(f"  - *Piloto sugerido:* {p['next_step_pilot']}")
        lines.append("")

    risks = data.get("risks") or []
    if risks:
        lines.append("## Pontos de Atenção & Riscos")
        for rk in risks:
            lines.append(f"- {rk}")
        lines.append("")

    actions = data.get("action_items") or []
    if actions:
        lines.extend(
            [
                "## Plano de Ação",
                "| Ação / Entrega | Responsável | Prazo | Prioridade |",
                "| :--- | :--- | :--- | :--- |",
            ]
        )
        for a in actions:
            task = str(a.get("task", "")).replace("|", "/")
            owner = str(a.get("owner") or "A definir").replace("|", "/")
            deadline = str(a.get("deadline") or "A definir").replace("|", "/")
            prio = str(a.get("priority") or "media")
            lines.append(f"| {task} | {owner} | {deadline} | {prio} |")
        lines.append("")

    return "\n".join(lines).strip()


async def generate_final_minutes(
    meeting: dict[str, Any],
    cfg: AppConfig,
    focus: str = "",
) -> dict[str, Any]:
    """Gera a Ata Executiva diretamente em Markdown (sem schema JSON pesado: ~3–6s)."""
    _check_local_only_policy(meeting, cfg)
    transcript_text = format_transcript_text(meeting)
    if not transcript_text.strip():
        raise ValueError("Não há transcrição suficiente para gerar a ata final.")

    shield = PrivacyShield(cfg.privacy_shield_enabled, get_merged_confidential_terms(cfg))
    token_map: dict[str, str] = {}
    safe_title, _ = shield.redact(meeting.get("title", ""), token_map)
    safe_participants, _ = shield.redact(meeting.get("participants", ""), token_map)
    safe_transcript, _ = shield.redact(transcript_text, token_map)
    safe_focus, _ = shield.redact(focus.strip(), token_map)
    extra_ctx = _prepare_extra_context(meeting, cfg, shield, token_map)
    lens_label = _get_lens_info(meeting.get("lens")).get("label", "Geral")
    created = (meeting.get("created_at") or "").replace("T", " ")[:16]

    provider = get_provider(cfg, local_only=bool(meeting.get("local_only")))
    prompt = f"""Escreva a ATA EXECUTIVA FINAL desta reunião diretamente em Markdown profissional, sóbrio e conciso (português do Brasil).

METADADOS:
- Título: {safe_title}
- Data: {created}
- Participantes: {safe_participants or "Não informados"}
- Lente: {lens_label}
{f"- Foco solicitado: {safe_focus}" if safe_focus else ""}

{extra_ctx}

TRANSCRIÇÃO:
{safe_transcript}

ESTRUTURA EXATA EM MARKDOWN:
# Ata Executiva — {safe_title}
(cabeçalho curto com Data, Participantes e Lente)
## Resumo Executivo
(1 parágrafo direto)
## Resoluções & Decisões
(bullets objetivos com status, responsável e, quando houver na transcrição, o marcador `[MM:SS]` clicável do momento exato)
## Ideias & Possibilidades
(bullets destacando ideias da sala e 2 oportunidades/pilotos recomendados)
## Pontos de Atenção
(riscos, LGPD ou bloqueios)
## Plano de Ação
(tabela Markdown: | Ação | Responsável | Prazo | Prioridade | Ref. | — coloque `[MM:SS]` em Ref. quando disponível)"""

    raw_md = await provider.generate_text(
        prompt=prompt,
        system_instruction=_build_system_instruction(cfg, meeting.get("lens")),
        deep=True,
    )
    markdown = shield.unmask(raw_md, token_map).strip()

    live = meeting.get("live_analysis") or {}
    return apply_confirmed_closing(meeting, {
        "executive_summary": live.get("summary") or "",
        "resolutions": live.get("resolutions") or [],
        "action_items": live.get("action_items") or [],
        "markdown": markdown,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "provider_used": provider.name,
        "redacted_count": len(token_map),
    })


_WEEKDAYS_PT = [
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
]


def _extract_and_run_actions(
    raw_reply: str,
    meeting: dict[str, Any] | None,
) -> tuple[str, list[dict[str, Any]]]:
    """Extrai bloco ```cpa-actions [...] ``` da resposta e executa ações reais na Agenda/Reunião."""
    pattern = re.compile(r"```cpa-actions\s*([\s\S]*?)```", re.IGNORECASE)
    match = pattern.search(raw_reply)
    clean_text = pattern.sub("", raw_reply).strip()
    if not match:
        return clean_text, []

    executed: list[dict[str, Any]] = []
    try:
        actions = json.loads(match.group(1).strip())
        if not isinstance(actions, list):
            actions = [actions]
    except Exception:
        return clean_text, []

    today_str = datetime.now().strftime("%Y-%m-%d")

    for act in actions:
        if not isinstance(act, dict):
            continue
        atype = (act.get("action") or "").lower().strip()

        if atype == "create_agenda":
            title = str(act.get("title") or "").strip()
            if not title:
                continue
            kind = str(act.get("kind") or "lembrete").lower()
            if kind not in {"reuniao", "prazo", "lembrete"}:
                kind = "lembrete"
            date_val = str(act.get("date") or today_str).strip()
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_val):
                date_val = today_str
            time_val = str(act.get("time") or "").strip()
            if time_val and not re.match(r"^\d{2}:\d{2}$", time_val):
                time_val = ""
            created = create_agenda_item(
                title=title,
                date=date_val,
                time=time_val,
                kind=kind,
                participants=str(act.get("participants") or ""),
                notes=str(act.get("notes") or ""),
                lens=str(act.get("lens") or (meeting.get("lens") if meeting else "solucoes_digitais")),
                meeting_id=meeting.get("id") if (meeting and act.get("link_meeting")) else None,
                discreet=bool(act.get("discreet", False)),
            )
            executed.append(
                {
                    "type": "create_agenda",
                    "id": created["id"],
                    "kind": created["kind"],
                    "title": created["title"],
                    "date": created["date"],
                    "time": created["time"],
                }
            )

        elif atype == "complete_agenda":
            query = str(act.get("title_match") or act.get("title") or "").strip().lower()
            if not query:
                continue
            for item in list_agenda():
                if not item.get("done") and query in (item.get("title") or "").lower():
                    update_agenda_item(item["id"], {"done": True})
                    executed.append(
                        {
                            "type": "complete_agenda",
                            "id": item["id"],
                            "kind": item.get("kind", "lembrete"),
                            "title": item["title"],
                            "date": item.get("date", ""),
                            "time": item.get("time", ""),
                        }
                    )
                    break

        elif atype == "add_task" and meeting is not None:
            task_title = str(act.get("task") or act.get("title") or "").strip()
            if not task_title:
                continue
            live = meeting.setdefault("live_analysis", {})
            live.setdefault("action_items", []).append(
                {
                    "task": task_title,
                    "owner": str(act.get("owner") or "Você"),
                    "deadline": str(act.get("deadline") or ""),
                    "priority": str(act.get("priority") or "media"),
                }
            )
            save_meeting(meeting)
            executed.append(
                {
                    "type": "add_task",
                    "kind": "tarefa",
                    "title": task_title,
                    "date": str(act.get("deadline") or ""),
                    "time": "",
                }
            )

    return clean_text, executed


async def ask_copilot(
    meeting: dict[str, Any] | None,
    question: str,
    cfg: AppConfig,
) -> dict[str, Any]:
    """Responde no chat silencioso e executa ações naturais (agendamentos, lembretes, tarefas/cards)."""
    if meeting is not None:
        _check_local_only_policy(meeting, cfg)

    now = datetime.now()
    now_desc = f"{_WEEKDAYS_PT[now.weekday()]}, {now.strftime('%d/%m/%Y')} às {now.strftime('%H:%M')} (ISO: {now.strftime('%Y-%m-%d')})"

    transcript_text = format_transcript_text(meeting) if meeting else ""
    live_summary = ((meeting or {}).get("live_analysis") or {}).get("summary", "")

    shield = PrivacyShield(cfg.privacy_shield_enabled, cfg.custom_confidential_terms)
    token_map: dict[str, str] = {}
    safe_summary, _ = shield.redact(live_summary, token_map)
    safe_transcript, _ = shield.redact(transcript_text, token_map)
    safe_question, _ = shield.redact(question, token_map)
    extra_ctx = _prepare_extra_context(meeting, cfg, shield, token_map) if meeting else ""

    open_agenda = [i for i in list_agenda() if not i.get("done")][:12]
    agenda_lines = "\n".join(
        f"- [{i.get('kind')}] {i.get('date')} {i.get('time') or '(sem hora)'}: {i.get('title')}"
        for i in open_agenda
    )
    safe_agenda, _ = shield.redact(agenda_lines, token_map)

    history_lines = []
    if meeting:
        for msg in meeting.get("chat_history", [])[-6:]:
            role = "Usuário" if msg.get("role") == "user" else "Copiloto"
            safe_msg, _ = shield.redact(msg.get("text", ""), token_map)
            history_lines.append(f"{role}: {safe_msg}")
    history_block = "\n".join(history_lines)

    provider = get_provider(cfg, local_only=bool((meeting or {}).get("local_only")))
    meeting_title = (meeting or {}).get("title") or "Assistente Geral"
    prompt = f"""Data e hora atual: {now_desc}

Você está conversando com o usuário no AURA Corporativo (contexto: "{meeting_title}").

CAPACIDADE DE AÇÃO AUTOMÁTICA:
Se o usuário mencionar qualquer compromisso, reunião, prazo, tarefa pendente (mesmo sem horário definido, ex.: "tenho dentista essa semana, ainda não marquei"), lembrete (ex.: "comprar presente terça de tarde" -> terça-feira 14:00) ou pedir para concluir algo da agenda, VOCÊ DEVE incluir no FINAL da sua resposta um bloco JSON exatamente neste formato:
```cpa-actions
[
  {{"action": "create_agenda", "kind": "reuniao|prazo|lembrete", "title": "...", "date": "YYYY-MM-DD", "time": "HH:MM ou vazio", "participants": "", "notes": "", "lens": "solucoes_digitais|qualidade_processos|executiva|comercial|geral", "discreet": false}}
]
```
Regras para ações:
- "reuniao": quando for reunião/call/conversa marcada.
- "prazo": quando for tarefa/pendência a resolver ou algo ainda sem horário fechado (ex.: "Marcar dentista esta semana").
- "lembrete": quando for lembrete pessoal/operacional com dia ou turno (manhã = 09:00, tarde = 14:00, noite = 19:00).
- Para concluir um item já existente na agenda: {{"action": "complete_agenda", "title_match": "parte do título"}}.
- Se o usuário só fizer uma pergunta informativa sem nada para agendar/anotar, NÃO inclua o bloco ```cpa-actions.

AGENDA ATUAL EM ABERTO:
{safe_agenda or "(Agenda vazia)"}

RESUMO DA REUNIÃO:
{safe_summary or "Sem resumo ainda."}

{extra_ctx}

TRANSCRIÇÃO ATÉ AGORA:
{safe_transcript or "(Sem transcrição gravada.)"}

HISTÓRICO RECENTE:
{history_block or "(Primeiro turno)"}

MENSAGEM DO USUÁRIO:
{safe_question}

Responda em português do Brasil de forma concisa, natural e confirmando claramente o que você agendou/criou (se houver)."""

    raw_answer = await provider.generate_text(
        prompt=prompt,
        system_instruction=_build_system_instruction(cfg, (meeting or {}).get("lens")),
        deep=False,
    )
    unmasked = shield.unmask(raw_answer, token_map)
    clean_answer, executed = _extract_and_run_actions(unmasked, meeting)
    return {"answer": clean_answer, "executed_actions": executed}


async def generate_deliverable(
    meeting: dict[str, Any],
    kind: str,
    cfg: AppConfig,
) -> dict[str, Any]:
    """Gera entregáveis prontos a partir da reunião: flowchart | raci | followup."""
    if kind not in {"flowchart", "raci", "followup"}:
        raise ValueError("Tipo de entregável inválido. Use: flowchart, raci ou followup.")
    _check_local_only_policy(meeting, cfg)

    transcript_text = format_transcript_text(meeting)
    attachments_text = format_attachments_text(meeting)
    if not transcript_text.strip() and not attachments_text.strip():
        raise ValueError("Adicione transcrição ou anexe um documento antes de gerar o entregável.")

    shield = PrivacyShield(cfg.privacy_shield_enabled, get_merged_confidential_terms(cfg))
    token_map: dict[str, str] = {}
    safe_title, _ = shield.redact(meeting.get("title", ""), token_map)
    safe_transcript, _ = shield.redact(transcript_text, token_map)
    extra_ctx = _prepare_extra_context(meeting, cfg, shield, token_map)

    provider = get_provider(cfg, local_only=bool(meeting.get("local_only")))
    now_str = datetime.now().isoformat(timespec="seconds")

    if kind == "flowchart":
        prompt = f"""Com base na reunião "{safe_title}" e nos documentos de apoio abaixo, crie um FLUXOGRAMA DE PROCESSO realista, claro e prático.

{extra_ctx}

TRANSCRIÇÃO:
{safe_transcript or "(Baseie-se nos documentos anexados.)"}

REGRAS CRÍTICAS PARA O MERMAID:
- Comece exatamente com `flowchart TD` (ou `flowchart LR`).
- Use IDs simples alfanuméricos (A, B, C, D1, E2...).
- SEMPRE envolva os textos dos nós em aspas duplas, ex.: `A["Entrada de Equipamento"] --> B{{"Precisa de peça?"}}`.
- NÃO use tags HTML (<br>, <b>) nem parênteses soltos sem aspas.
- Mantenha o diagrama limpo (entre 7 e 16 nós) representando o fluxo real + pontos de decisão e responsáveis por setor."""

        raw = await provider.generate_json(
            prompt=prompt,
            system_instruction=_build_system_instruction(cfg, "qualidade_processos"),
            schema=FLOWCHART_SCHEMA,
            deep=True,
        )
        data = shield.unmask_value(raw, token_map)
        code = (data.get("mermaid_code") or "").strip()
        if code.startswith("```"):
            lines = [ln for ln in code.splitlines() if not ln.strip().startswith("```")]
            code = "\n".join(lines).strip()
        data["mermaid_code"] = code
        data["kind"] = "flowchart"
        data["generated_at"] = now_str
        return data

    if kind == "raci":
        prompt = f"""Com base na reunião "{safe_title}" e nos documentos abaixo, monte uma **Matriz de Responsabilidades (RACI — Quem faz o quê)** pronta para uso corporativo no Grupo CPA.

{extra_ctx}

TRANSCRIÇÃO:
{safe_transcript or "(Baseie-se nos documentos anexados.)"}

Formate em Markdown limpo contendo:
1. Breve legenda (R = Executa, A = Aprova/Responde, C = Consultado, I = Informado)
2. Uma tabela Markdown clara com colunas: `Etapa / Atividade | Setor / Papel 1 | Setor / Papel 2 | ...` (inclua `[MM:SS]` ao lado da atividade quando houver timestamp na transcrição)
3. Lista objetiva de lacunas encontradas (atividades que hoje estão sem dono claro) e recomendação prática de formalização."""

        md = await provider.generate_text(
            prompt=prompt,
            system_instruction=_build_system_instruction(cfg, "qualidade_processos"),
            deep=True,
        )
        return {
            "kind": "raci",
            "title": "Matriz de Responsabilidades (RACI)",
            "markdown": shield.unmask(md, token_map),
            "generated_at": now_str,
        }

    # kind == "followup"
    prompt = f"""Com base na reunião "{safe_title}", redija dois textos de Follow-up prontos para copiar e enviar imediatamente aos participantes:

{extra_ctx}

TRANSCRIÇÃO:
{safe_transcript or "(Baseie-se nos documentos anexados.)"}

Formate em Markdown limpo com exatamente duas seções:
## Versão Curta (WhatsApp / Teams)
- Direta, cordial, com bullets curtos das decisões e próximos passos (dono + prazo).

## Versão Formal (E-mail Executivo)
- Assunto sugerido, saudação sóbria, resumo objetivo, decisões tomadas, próximos passos e fechamento profissional."""

    md = await provider.generate_text(
        prompt=prompt,
        system_instruction=_build_system_instruction(cfg, meeting.get("lens")),
        deep=False,
    )
    return {
        "kind": "followup",
        "title": "Follow-up (WhatsApp & E-mail)",
        "markdown": shield.unmask(md, token_map),
        "generated_at": now_str,
    }


async def test_provider_connection(cfg: AppConfig) -> dict[str, Any]:
    """Testa a conexão com o provedor ativo em 1 chamada leve."""
    provider = get_provider(cfg)
    reply = await provider.generate_text(
        prompt="Responda apenas com: OK",
        system_instruction="Responda literalmente OK.",
        deep=False,
    )
    return {"ok": True, "provider": provider.name, "reply": reply[:40]}


async def list_available_models(cfg: AppConfig) -> list[str]:
    """Lista os modelos ativos na conta Gemini ou no servidor OpenAI/Ollama local."""
    if cfg.ai_provider == "gemini":
        if not cfg.gemini_api_key:
            raise ValueError("Informe a Gemini API Key primeiro.")

        def _fetch() -> list[str]:
            client = genai.Client(api_key=cfg.gemini_api_key)
            names = []
            for m in client.models.list():
                name = getattr(m, "name", "") or ""
                if name.startswith("models/"):
                    name = name[len("models/"):]
                if name and any(k in name for k in ("gemini-", "gemma-")):
                    names.append(name)
            return sorted(set(names), reverse=True)

        return await asyncio.to_thread(_fetch)

    if cfg.ai_provider == "claude":
        return [
            "claude-sonnet-4-20250514",
            "claude-opus-4-20250514",
            "claude-3-7-sonnet-latest",
            "claude-3-5-haiku-latest",
        ]

    # OpenAI / Ollama compatível
    url = f"{cfg.openai_compat_base_url.rstrip('/')}/models"
    headers = {"Authorization": f"Bearer {cfg.openai_compat_api_key or 'ollama'}"}
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        return sorted(item.get("id", "") for item in data.get("data", []) if item.get("id"))


FOR_ME_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary_for_me": {"type": "string"},
        "my_actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "task": {"type": "string"},
                    "deadline": {"type": "string"},
                    "priority": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["task", "deadline", "priority", "reason"],
            },
        },
        "decisions_affecting_me": {"type": "array", "items": {"type": "string"}},
        "watchouts_for_me": {"type": "array", "items": {"type": "string"}},
        "suggested_next_step": {"type": "string"},
    },
    "required": [
        "summary_for_me",
        "my_actions",
        "decisions_affecting_me",
        "watchouts_for_me",
        "suggested_next_step",
    ],
}


async def generate_private_for_me_briefing(
    meeting: dict[str, Any],
    cfg: AppConfig,
    *,
    user_name: str = "",
    user_focus: str = "",
) -> dict[str, Any]:
    """
    Fase 7 — Aba Privada 'Para Mim':
    Gera um briefing 100% pessoal e confidencial sobre o que a reunião significa para o usuário,
    suas tarefas, riscos e próximo passo (nunca incluído no MeetingBundle compartilhado).
    """
    prefs = load_preferences(cfg)
    owner = (user_name or prefs.identity.user_name or "Você").strip()
    transcript_text = format_transcript_text(meeting)
    live = meeting.get("live_analysis") or {}
    minutes_md = (meeting.get("final_minutes") or {}).get("markdown") or ""

    if not transcript_text.strip() and not minutes_md.strip() and not live.get("summary"):
        raise ValueError("Ainda não há falas ou ata nesta reunião para gerar sua visão privada.")

    # Se não houver provedor IA disponível (ex.: offline), gera visão determinística útil sem falhar
    def _deterministic_fallback() -> dict[str, Any]:
        actions = live.get("action_items") or []
        mine = []
        low_owner = owner.lower()
        for a in actions:
            a_owner = str(a.get("owner") or "").lower()
            if not low_owner or low_owner == "você" or low_owner in a_owner or not a_owner:
                mine.append(
                    {
                        "task": str(a.get("task") or ""),
                        "deadline": str(a.get("deadline") or "A definir"),
                        "priority": str(a.get("priority") or "média"),
                        "reason": f"Responsável: {a.get('owner') or owner}",
                    }
                )
        resolutions = [
            f"{r.get('title', '')} ({r.get('status', 'pendente')})"
            for r in (live.get("resolutions") or [])
            if r.get("title")
        ]
        risks = [str(x) for x in (live.get("risks_and_watchouts") or [])]
        return {
            "summary_for_me": live.get("summary") or f"Resumo privado preparado para {owner} a partir da reunião.",
            "my_actions": mine[:6],
            "decisions_affecting_me": resolutions[:5],
            "watchouts_for_me": risks[:4],
            "suggested_next_step": (
                f"Priorize iniciar: {mine[0]['task']}" if mine else "Revise as decisões da ata e confirme responsáveis."
            ),
            "owner_name": owner,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "provider_used": "local_summary",
            "private": True,
        }

    try:
        _check_local_only_policy(meeting, cfg)
        shield = PrivacyShield(cfg.privacy_shield_enabled, get_merged_confidential_terms(cfg))
        token_map: dict[str, str] = {}
        safe_title, _ = shield.redact(meeting.get("title", ""), token_map)
        safe_owner, _ = shield.redact(owner, token_map)
        safe_focus, _ = shield.redact(user_focus.strip(), token_map)
        source_body = minutes_md or transcript_text
        safe_body, _ = shield.redact(source_body[:14000], token_map)

        provider = get_provider(cfg, local_only=bool(meeting.get("local_only")))
        prompt = f"""Prepare um BRIEFING PRIVADO ("Para Mim") exclusivamente para **{safe_owner}** com base na reunião "{safe_title}".
{f"Foco pessoal solicitado: {safe_focus}" if safe_focus else ""}

CONTEÚDO DA REUNIÃO:
{safe_body}

REGRAS:
- Escreva diretamente para {safe_owner} ("você").
- Destaque em `my_actions` as tarefas atribuídas a {safe_owner}, à sua área ou que dependem dele.
- Em `decisions_affecting_me`, liste decisões que impactam o dia a dia dele.
- Em `watchouts_for_me`, aponte riscos, dependências ou cobranças que ele precisa antecipar.
- Em `suggested_next_step`, dê 1 ação prática para fazer ainda hoje."""

        raw = await provider.generate_json(
            prompt=prompt,
            system_instruction=_build_system_instruction(cfg, meeting.get("lens")),
            schema=FOR_ME_SCHEMA,
            deep=False,
        )
        data = shield.unmask_value(raw, token_map)
        data["owner_name"] = owner
        data["generated_at"] = datetime.now().isoformat(timespec="seconds")
        data["provider_used"] = provider.name
        data["private"] = True
        return data
    except Exception:
        return _deterministic_fallback()
