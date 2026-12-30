"""Centralização de Preferências ("Minha AURA") persistida em data/preferences.json."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from config import DATA_DIR, AppConfig, ensure_dirs, load_config, mask_secret, save_config

PREFERENCES_FILE = DATA_DIR / "preferences.json"

KEY_FIELDS = (
    "groq_api_key",
    "gemini_api_key",
    "claude_api_key",
    "openai_api_key",
    "openrouter_api_key",
    "deepgram_api_key",
    "elevenlabs_api_key",
)


class LensItem(BaseModel):
    id: str
    label: str
    description: str = ""
    guidance: str
    is_default: bool = False


class IdentityPreferences(BaseModel):
    name: str = Field(default="AURA")
    user_name: str = Field(default="")
    tone: str = Field(default="executiva")  # direta | executiva | amigavel
    minutes_detail: str = Field(default="padrao")  # resumida | padrao | detalhada


class AISlotsPreferences(BaseModel):
    preset: str = Field(default="free_optimized")  # free_optimized | max_precision | balanced | local_only | custom

    # Slot 1 — Escuta / Transcrição (STT)
    stt_provider: str = Field(default="groq_whisper")  # groq_whisper | gemini_live | openai_whisper | deepgram | local_whisper
    stt_model: str = Field(default="whisper-large-v3-turbo")

    # Slot 2 — Cérebro Rápido (Agenda Alt+A, comandos rápidos, triagem)
    fast_llm: str = Field(default="groq")  # groq | gemini_flash_lite | openai | claude | openrouter | ollama
    fast_model: str = Field(default="openai/gpt-oss-120b")

    # Slot 3 — Cérebro Pesado (Ata Executiva, Mermaid, RACI, reflexões, anexos)
    deep_llm: str = Field(default="gemini_hydrogen")  # gemini_hydrogen | gemini_neon_high | claude | openai | openrouter | ollama
    deep_model: str = Field(default="gemini-4-hydrogen")
    deep_reasoning: str = Field(default="high")  # low | medium | high

    # Slot 4 — Voz Falada (TTS)
    tts_provider: str = Field(default="edge_tts")  # edge_tts | local_tts | openai_tts | elevenlabs
    tts_voice: str = Field(default="pt-BR-ThalitaMultilingualNeural")
    tts_speed: float = Field(default=1.0)


class RoutinePreferences(BaseModel):
    enabled: bool = Field(default=True)
    morning_time: str = Field(default="08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    evening_time: str = Field(default="17:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class ProviderKeysPreferences(BaseModel):
    groq_api_key: str = Field(default="")
    gemini_api_key: str = Field(default="")
    claude_api_key: str = Field(default="")
    openai_api_key: str = Field(default="")
    openrouter_api_key: str = Field(default="")
    deepgram_api_key: str = Field(default="")
    elevenlabs_api_key: str = Field(default="")
    ollama_base_url: str = Field(default="http://localhost:11434/v1")
    ollama_model: str = Field(default="qwen2.5:14b")
    openai_base_url: str = Field(default="https://api.openai.com/v1")


DEFAULT_LENSES: list[dict[str, Any]] = [
    {
        "id": "solucoes_digitais",
        "label": "Soluções Digitais & Negócios",
        "description": "Novos produtos digitais, receita recorrente, IoT e pilotos enxutos de 30 dias.",
        "guidance": (
            "LENTE ATIVA: SOLUÇÕES DIGITAIS & NOVOS NEGÓCIOS. "
            "Priorize identificar dores da carteira atual, oportunidades de receita recorrente "
            "(assinatura, locação de hardware/software, monitoramento IoT, automação, serviços gerenciados), "
            "sinergias entre software e eletrônica, pilotos enxutos de 30 dias e riscos comerciais."
        ),
        "is_default": True,
    },
    {
        "id": "qualidade_processos",
        "label": "Qualidade & Processos CPA",
        "description": "Fluxogramas reais, gargalos operacionais, Matriz RACI e POPs.",
        "guidance": (
            "LENTE ATIVA: QUALIDADE, FLUXOGRAMAS & ORGANIZAÇÃO INTERNA. "
            "Priorize mapear gargalos operacionais, etapas de processos reais (entrada → execução → entrega), "
            "definição clara de setores e responsabilidades (quem executa, quem aprova, quem apoia — Matriz RACI), "
            "motivos de baixa adesão a ferramentas e melhorias práticas de qualidade/POPs."
        ),
        "is_default": True,
    },
    {
        "id": "executiva",
        "label": "Executiva & Diretoria",
        "description": "Metas, KPIs, orçamento, aprovações estratégicas e governança.",
        "guidance": (
            "LENTE ATIVA: REUNIÃO EXECUTIVA. "
            "Priorize metas, KPIs, orçamento, aprovações estratégicas, governança, prazos e responsáveis."
        ),
        "is_default": True,
    },
    {
        "id": "comercial",
        "label": "Comercial & Clientes",
        "description": "Dores do cliente, objeções, precificação, escopo e fechamento.",
        "guidance": (
            "LENTE ATIVA: REUNIÃO COMERCIAL. "
            "Priorize dores do cliente, objeções, precificação, diferenciais competitivos, escopo de proposta e fechamento."
        ),
        "is_default": True,
    },
    {
        "id": "geral",
        "label": "Geral",
        "description": "Resumo objetivo com decisões, ideias, riscos e encaminhamentos.",
        "guidance": (
            "LENTE ATIVA: GERAL. "
            "Extraia fatos, decisões, ideias, riscos e encaminhamentos com clareza executiva."
        ),
        "is_default": True,
    },
]

AI_PRESETS: dict[str, dict[str, Any]] = {
    "free_optimized": {
        "id": "free_optimized",
        "label": "Grátis Otimizado",
        "badge": "Padrão · R$ 0",
        "description": "Groq Whisper na escuta, Groq/Flash-Lite nos comandos rápidos, Gemini 4 Hydrogen (fallback 3.8 Flash) na ata final e Edge TTS na voz.",
        "is_free_external": True,
        "slots": {
            "stt_provider": "groq_whisper",
            "stt_model": "whisper-large-v3-turbo",
            "fast_llm": "groq",
            "fast_model": "openai/gpt-oss-120b",
            "deep_llm": "gemini_hydrogen",
            "deep_model": "gemini-4-hydrogen",
            "deep_reasoning": "medium",
            "tts_provider": "edge_tts",
        },
    },
    "max_precision": {
        "id": "max_precision",
        "label": "Máxima Precisão (Pago)",
        "badge": "Topo de Linha",
        "description": "Gemini 4 Neon com raciocínio alto (ou Claude/GPT/OpenRouter) para atas cirúrgicas, Mermaid e RACI, mantendo escuta e voz rápidas.",
        "is_free_external": False,
        "slots": {
            "stt_provider": "groq_whisper",
            "stt_model": "whisper-large-v3-turbo",
            "fast_llm": "gemini_flash_lite",
            "fast_model": "gemini-3.5-flash-lite",
            "deep_llm": "gemini_neon_high",
            "deep_model": "gemini-4-neon",
            "deep_reasoning": "high",
            "tts_provider": "edge_tts",
        },
    },
    "balanced": {
        "id": "balanced",
        "label": "Equilibrado",
        "badge": "Custo-Benefício",
        "description": "Escuta (Groq), comandos rápidos e voz gratuitos + modelo pago intermediário (Claude Sonnet / GPT / OpenRouter) apenas na ata final.",
        "is_free_external": True,
        "slots": {
            "stt_provider": "groq_whisper",
            "stt_model": "whisper-large-v3-turbo",
            "fast_llm": "groq",
            "fast_model": "openai/gpt-oss-120b",
            "deep_llm": "claude",
            "deep_model": "claude-sonnet-4-20250514",
            "deep_reasoning": "high",
            "tts_provider": "edge_tts",
        },
    },
    "local_only": {
        "id": "local_only",
        "label": "100% Local (Offline)",
        "badge": "Sigilo Máximo",
        "description": "Força Whisper local + Ollama local + TTS local, bloqueando qualquer chamada externa para nuvem.",
        "is_free_external": False,
        "slots": {
            "stt_provider": "local_whisper",
            "stt_model": "base",
            "fast_llm": "ollama",
            "fast_model": "qwen2.5:14b",
            "deep_llm": "ollama",
            "deep_model": "qwen2.5:14b",
            "deep_reasoning": "medium",
            "tts_provider": "local_tts",
        },
    },
}


class AuraPreferences(BaseModel):
    identity: IdentityPreferences = Field(default_factory=IdentityPreferences)
    routine: RoutinePreferences = Field(default_factory=RoutinePreferences)
    glossary: list[str] = Field(
        default_factory=lambda: ["Grupo CPA", "CPA Business", "CPA Office", "MPS", "POP", "LGPD", "RACI"]
    )
    extra_confidential_terms: list[str] = Field(default_factory=list)
    lenses: list[LensItem] = Field(default_factory=lambda: [LensItem(**x) for x in DEFAULT_LENSES])
    ai: AISlotsPreferences = Field(default_factory=AISlotsPreferences)
    keys: ProviderKeysPreferences = Field(default_factory=ProviderKeysPreferences)


def _slugify_lens_id(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", (raw or "").strip().lower())
    slug = re.sub(r"_+", "_", slug).strip("_")
    return slug or "lente_personalizada"


def _apply_env_and_config_fallbacks(prefs: AuraPreferences, cfg: AppConfig) -> AuraPreferences:
    """Garante compatibilidade transparente com config.json e variáveis de ambiente."""
    if not prefs.keys.gemini_api_key:
        prefs.keys.gemini_api_key = cfg.gemini_api_key or os.getenv("GEMINI_API_KEY", "")
    if not prefs.keys.claude_api_key:
        prefs.keys.claude_api_key = cfg.claude_api_key or os.getenv("ANTHROPIC_API_KEY", "")
    if not prefs.keys.groq_api_key:
        prefs.keys.groq_api_key = os.getenv("GROQ_API_KEY", "")
    if not prefs.keys.openai_api_key:
        prefs.keys.openai_api_key = os.getenv("OPENAI_API_KEY", "")
    if not prefs.keys.openrouter_api_key:
        prefs.keys.openrouter_api_key = os.getenv("OPENROUTER_API_KEY", "")
    if not prefs.keys.deepgram_api_key:
        prefs.keys.deepgram_api_key = os.getenv("DEEPGRAM_API_KEY", "")
    if not prefs.keys.elevenlabs_api_key:
        prefs.keys.elevenlabs_api_key = os.getenv("ELEVENLABS_API_KEY", "")
    if cfg.openai_compat_base_url and prefs.keys.ollama_base_url == "http://localhost:11434/v1":
        if "11434" in cfg.openai_compat_base_url or "localhost" in cfg.openai_compat_base_url:
            prefs.keys.ollama_base_url = cfg.openai_compat_base_url
            prefs.keys.ollama_model = cfg.openai_compat_model or prefs.keys.ollama_model
    if not prefs.lenses:
        prefs.lenses = [LensItem(**x) for x in DEFAULT_LENSES]
    # Migração automática de modelos Groq descontinuados (ex.: llama-3.3-70b-versatile → openai/gpt-oss-120b)
    if prefs.ai.fast_llm == "groq" and prefs.ai.fast_model in ("llama-3.3-70b-versatile", "llama3-70b-8192", ""):
        prefs.ai.fast_model = "openai/gpt-oss-120b"
    return prefs


def load_preferences(cfg: AppConfig | None = None) -> AuraPreferences:
    ensure_dirs()
    active_cfg = cfg or load_config()
    data: dict[str, Any] = {}
    if PREFERENCES_FILE.exists():
        try:
            data = json.loads(PREFERENCES_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    prefs = AuraPreferences(**data)
    prefs = _apply_env_and_config_fallbacks(prefs, active_cfg)
    return prefs


def save_preferences(prefs: AuraPreferences, sync_config: bool = True) -> AuraPreferences:
    ensure_dirs()
    # Deduplica termos e garante IDs válidos nas lentes
    prefs.glossary = [t.strip() for t in prefs.glossary if t and t.strip()]
    prefs.extra_confidential_terms = [
        t.strip() for t in prefs.extra_confidential_terms if t and t.strip()
    ]
    seen_ids: set[str] = set()
    clean_lenses: list[LensItem] = []
    for item in prefs.lenses or []:
        lid = _slugify_lens_id(item.id or item.label)
        if lid in seen_ids:
            continue
        seen_ids.add(lid)
        clean_lenses.append(
            LensItem(
                id=lid,
                label=(item.label or lid).strip(),
                description=(item.description or "").strip(),
                guidance=(item.guidance or "").strip() or f"LENTE ATIVA: {item.label}.",
                is_default=item.is_default,
            )
        )
    if not clean_lenses:
        clean_lenses = [LensItem(**x) for x in DEFAULT_LENSES]
    prefs.lenses = clean_lenses

    PREFERENCES_FILE.write_text(
        json.dumps(prefs.model_dump(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # Mantém config.json sincronizado para recursos legados (ex.: Gemini Live Voice WebSocket)
    if sync_config:
        cfg = load_config()
        if prefs.keys.gemini_api_key:
            cfg.gemini_api_key = prefs.keys.gemini_api_key
        if prefs.keys.claude_api_key:
            cfg.claude_api_key = prefs.keys.claude_api_key
        if prefs.keys.ollama_base_url:
            cfg.openai_compat_base_url = prefs.keys.ollama_base_url
        if prefs.keys.ollama_model:
            cfg.openai_compat_model = prefs.keys.ollama_model
        if prefs.ai.preset == "local_only":
            cfg.ai_provider = "openai_compat"
        elif prefs.ai.deep_llm == "claude":
            cfg.ai_provider = "claude"
            cfg.claude_model = prefs.ai.deep_model or cfg.claude_model
        elif prefs.ai.deep_llm in ("gemini_hydrogen", "gemini_neon_high"):
            cfg.ai_provider = "gemini"
            cfg.gemini_deep_model = prefs.ai.deep_model or cfg.gemini_deep_model
            if prefs.ai.fast_llm == "gemini_flash_lite" and prefs.ai.fast_model:
                cfg.gemini_live_model = prefs.ai.fast_model
        save_config(cfg)

    return prefs


def apply_preset_to_preferences(prefs: AuraPreferences, preset_id: str) -> AuraPreferences:
    preset = AI_PRESETS.get(preset_id)
    if not preset:
        raise ValueError(f"Preset desconhecido: {preset_id}")
    slots = preset["slots"]
    prefs.ai.preset = preset_id
    prefs.ai.stt_provider = slots["stt_provider"]
    prefs.ai.stt_model = slots["stt_model"]
    prefs.ai.fast_llm = slots["fast_llm"]
    prefs.ai.fast_model = slots["fast_model"]
    prefs.ai.deep_llm = slots["deep_llm"]
    prefs.ai.deep_model = slots["deep_model"]
    prefs.ai.deep_reasoning = slots["deep_reasoning"]
    prefs.ai.tts_provider = slots["tts_provider"]
    if preset_id == "local_only" and prefs.keys.ollama_model:
        prefs.ai.fast_model = prefs.keys.ollama_model
        prefs.ai.deep_model = prefs.keys.ollama_model
    return prefs


def reset_preferences(section: str = "all") -> AuraPreferences:
    """Restaura todas as preferências ou apenas uma seção (ex.: lenses, identity, ai) preservando chaves de API."""
    current = load_preferences()
    fresh = AuraPreferences()
    if section == "lenses":
        current.lenses = fresh.lenses
    elif section == "identity":
        current.identity = fresh.identity
    elif section == "ai":
        current.ai = fresh.ai
    elif section == "glossary":
        current.glossary = fresh.glossary
    else:
        # 'all' preserva as chaves de API salvas para não obrigar o usuário a redigitar
        fresh.keys = current.keys
        current = fresh
    return save_preferences(current)


def get_lens_map(prefs: AuraPreferences | None = None) -> dict[str, dict[str, str]]:
    p = prefs or load_preferences()
    return {
        lens.id: {
            "id": lens.id,
            "label": lens.label,
            "description": lens.description,
            "guidance": lens.guidance,
        }
        for lens in p.lenses
    }


def get_merged_confidential_terms(cfg: AppConfig, prefs: AuraPreferences | None = None) -> list[str]:
    p = prefs or load_preferences(cfg)
    merged: list[str] = []
    seen: set[str] = set()
    for term in [*(cfg.custom_confidential_terms or []), *(p.extra_confidential_terms or [])]:
        cleaned = (term or "").strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            merged.append(cleaned)
    return merged


def is_using_free_external_api(prefs: AuraPreferences) -> bool:
    if prefs.ai.preset == "local_only":
        return False
    slots = (prefs.ai.stt_provider, prefs.ai.fast_llm, prefs.ai.deep_llm)
    free_external_markers = {"groq_whisper", "groq", "gemini_live", "gemini_flash_lite", "gemini_hydrogen", "openrouter"}
    return any(s in free_external_markers for s in slots)


def mask_preferences_for_api(prefs: AuraPreferences) -> dict[str, Any]:
    """Retorna preferências completas com chaves mascaradas e flags has_*_key."""
    data = prefs.model_dump()
    raw_keys = prefs.keys.model_dump()
    masked_keys: dict[str, Any] = {
        "ollama_base_url": raw_keys["ollama_base_url"],
        "ollama_model": raw_keys["ollama_model"],
        "openai_base_url": raw_keys["openai_base_url"],
    }
    for field in KEY_FIELDS:
        secret = raw_keys.get(field, "") or ""
        masked_keys[field] = ""
        masked_keys[f"{field}_masked"] = mask_secret(secret)
        masked_keys[f"has_{field}"] = bool(secret)

    data["keys"] = masked_keys
    data["presets"] = list(AI_PRESETS.values())
    data["using_free_external_api"] = is_using_free_external_api(prefs)
    data["free_api_notice"] = (
        "Você está usando APIs externas no nível gratuito (Groq / Google AI Studio / OpenRouter). "
        "Mantenha o Escudo de Privacidade LGPD ativo (ou use a trava '100% Local' em reuniões sigilosas)."
        if data["using_free_external_api"]
        else ""
    )
    return data


def update_preferences_from_dict(payload: dict[str, Any]) -> AuraPreferences:
    """Atualiza parcialmente as preferências preservando chaves existentes quando vierem vazias/mascaradas."""
    prefs = load_preferences()

    if "identity" in payload and isinstance(payload["identity"], dict):
        prefs.identity = IdentityPreferences(**{**prefs.identity.model_dump(), **payload["identity"]})

    if "routine" in payload and isinstance(payload["routine"], dict):
        prefs.routine = RoutinePreferences(**{**prefs.routine.model_dump(), **payload["routine"]})

    if "glossary" in payload and isinstance(payload["glossary"], list):
        prefs.glossary = [str(x).strip() for x in payload["glossary"] if str(x).strip()]

    if "extra_confidential_terms" in payload and isinstance(payload["extra_confidential_terms"], list):
        prefs.extra_confidential_terms = [
            str(x).strip() for x in payload["extra_confidential_terms"] if str(x).strip()
        ]

    if "lenses" in payload and isinstance(payload["lenses"], list):
        prefs.lenses = [LensItem(**item) for item in payload["lenses"] if isinstance(item, dict)]

    if "ai" in payload and isinstance(payload["ai"], dict):
        ai_patch = dict(payload["ai"])
        # Se o usuário trocou o preset explicitamente sem alterar slots manuais, aplica o preset primeiro
        new_preset = ai_patch.get("preset")
        if new_preset and new_preset in AI_PRESETS and len(ai_patch) == 1:
            prefs = apply_preset_to_preferences(prefs, new_preset)
        else:
            prefs.ai = AISlotsPreferences(**{**prefs.ai.model_dump(), **ai_patch})

    if "keys" in payload and isinstance(payload["keys"], dict):
        cur_keys = prefs.keys.model_dump()
        for k, v in payload["keys"].items():
            if k not in cur_keys or v is None:
                continue
            val = str(v).strip()
            if k in KEY_FIELDS:
                if val and "••••" not in val:
                    cur_keys[k] = val
            else:
                if val:
                    cur_keys[k] = val
        prefs.keys = ProviderKeysPreferences(**cur_keys)

    return save_preferences(prefs)
