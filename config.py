"""Gerenciamento de configurações e contexto do CPA Copilot."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
MEETINGS_DIR = DATA_DIR / "meetings"
AUDIO_DIR = DATA_DIR / "audio"
EXPORTS_DIR = DATA_DIR / "exports"
CONFIG_FILE = DATA_DIR / "config.json"

DEFAULT_COMPANY_CONTEXT = """Empresa: Grupo CPA (cpagrupo.com) — Porto Alegre/RS com atuação nacional, 46+ anos de mercado.
Posicionamento: Soluções Digitais e Soluções Inteligentes para empresas.
Divisões: CPA Business (outsourcing corporativo e fluxos de trabalho), CPA Office (infraestrutura de escritórios), CPA Ambiental (sustentabilidade e gestão ecológica).
Portfólio atual: Outsourcing de impressão (MPS), locação de multifuncionais/scanners/automação comercial, bilhetagem e liberação por reconhecimento facial (foco em LGPD), digitalização de acervos legados, suporte técnico on-site e remoto.
Setores fortes na carteira: Saúde (clínicas, hospitais, laboratórios), Jurídico, Indústria, Educação, Varejo e Cooperativas.
Capacidades internas de inovação: Desenvolvimento de software/automações sob medida (Python, bancos de dados técnicos, geradores de etiquetas, integrações) e Eletrônica/IoT (hardware, sensores, telemetria, mini-servidores locais).
Prioridades estratégicas: 1) Organizar processos internos (fluxogramas reais, formalização de setores/funções, cultura de qualidade); 2) Criar novas fontes de receita recorrente em Soluções Inteligentes com pilotos enxutos de baixo risco."""


class AppConfig(BaseModel):
    # Provedor principal de raciocínio/análise: "gemini", "claude", "openai_compat"
    ai_provider: str = Field(default="gemini")

    # Google Gemini
    gemini_api_key: str = Field(default="")
    gemini_live_model: str = Field(default="gemini-3.5-flash-lite")
    gemini_deep_model: str = Field(default="gemini-3.5-flash-lite")
    gemini_transcribe_model: str = Field(default="gemini-3.5-transcribe")
    gemini_live_transcribe_model: str = Field(default="gemini-3.5-transcribe-live")

    # Anthropic Claude (opcional — para chefia/TI plugar se quiser)
    claude_api_key: str = Field(default="")
    claude_model: str = Field(default="claude-sonnet-4-20250514")

    # OpenAI / Ollama / Local compatível
    openai_compat_base_url: str = Field(default="http://localhost:11434/v1")
    openai_compat_api_key: str = Field(default="ollama")
    openai_compat_model: str = Field(default="qwen2.5:14b")

    # Transcrição ao vivo: "slot_stt" (VAD + Overlap 1,5s), "gemini_live" ou "browser"
    live_transcription_mode: str = Field(default="slot_stt")

    # Lente padrão: "solucoes_digitais", "qualidade_processos", "executiva", "comercial", "geral"
    default_lens: str = Field(default="solucoes_digitais")

    # Auto-análise durante a reunião (segundos; 0 desativa)
    auto_analyze_interval_sec: int = Field(default=60)

    # Escudo de Privacidade LGPD
    privacy_shield_enabled: bool = Field(default=True)
    custom_confidential_terms: list[str] = Field(default_factory=list)

    # Servidor HTTPS local paralelo para conectar celular por QR Code
    mobile_https_enabled: bool = Field(default=True)

    # Contexto da empresa
    company_context: str = Field(default=DEFAULT_COMPANY_CONTEXT)

    # Pasta local de exportação e integração SharePoint / OneDrive
    export_folder: str = Field(default=str(EXPORTS_DIR))
    sharepoint_folder: str = Field(default="")
    sharepoint_auto_save: bool = Field(default=True)
    sharepoint_auto_flow: bool = Field(default=True)

    # Pastas extras de Manuais / Rede indexadas pelo Cérebro CPA (ex.: W:\TEC\05_Manuais Tecnicos)
    knowledge_folders: list[str] = Field(default_factory=list)

    # Integração opcional Trello (chave e token locais — nunca sobem pro Git)
    trello_api_key: str = Field(default="")
    trello_token: str = Field(default="")
    trello_board_id: str = Field(default="")
    trello_default_list_id: str = Field(default="")


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MEETINGS_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)


def load_config() -> AppConfig:
    ensure_dirs()
    data: dict[str, Any] = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}

    cfg = AppConfig(**data)

    if not cfg.gemini_api_key:
        cfg.gemini_api_key = os.getenv("GEMINI_API_KEY", "")
    if not cfg.claude_api_key:
        cfg.claude_api_key = os.getenv("ANTHROPIC_API_KEY", "")
    if not cfg.sharepoint_folder:
        cfg.sharepoint_folder = os.getenv("AURA_SHAREPOINT_FOLDER", "")
    if not cfg.trello_api_key:
        cfg.trello_api_key = os.getenv("TRELLO_API_KEY", "")
    if not cfg.trello_token:
        cfg.trello_token = os.getenv("TRELLO_TOKEN", "")

    return cfg


def save_config(cfg: AppConfig) -> AppConfig:
    ensure_dirs()
    CONFIG_FILE.write_text(
        json.dumps(cfg.model_dump(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return cfg


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "••••"
    return f"{value[:4]}••••{value[-4:]}"
