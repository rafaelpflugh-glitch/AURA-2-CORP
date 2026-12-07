"""Leitura Inteligente de Foto / Câmera (Quadro Branco -> Fluxograma, Erro/Etiqueta -> Diagnóstico Técnico)."""

from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import re
from typing import Any

from google import genai

from config import AppConfig
from services.usage_tracker import extract_interaction_tokens, record_token_usage


def _extract_json_obj(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            return json.loads(m.group(0))
        return {"category": "geral", "title": "Imagem analisada", "summary": raw}


def _guess_mime(filename: str) -> str:
    ext = (filename or "").lower()
    if ext.endswith(".png"):
        return "image/png"
    if ext.endswith(".webp"):
        return "image/webp"
    if ext.endswith(".gif"):
        return "image/gif"
    guessed, _ = mimetypes.guess_type(filename or "")
    return guessed or "image/jpeg"


async def analyze_image_bytes(
    content: bytes,
    filename: str,
    cfg: AppConfig,
    *,
    user_instruction: str = "",
) -> dict[str, Any]:
    """Analisa qualquer foto enviada do celular/PC com Gemini Vision (Interactions API)."""
    if not cfg.gemini_api_key:
        raise ValueError("Configure a Gemini API Key para usar a Leitura Inteligente de Fotos.")

    mime_type = _guess_mime(filename)
    b64_data = base64.b64encode(content).decode("ascii")
    model = cfg.gemini_live_model or "gemini-3.5-flash-lite"

    system_instruction = (
        "Você é a AURA, assistente técnica e executiva do Grupo CPA (outsourcing de impressão, scanners, "
        "automação comercial, eletrônica e soluções digitais).\n"
        "Analise a imagem enviada pelo usuário com precisão cirúrgica em português do Brasil.\n"
        "Classifique automaticamente em uma de 4 categorias:\n"
        "- 'quadro_branco': quadro branco, rascunho em papel, diagrama, organograma, fluxo de processo ou anotações de reunião.\n"
        "- 'equipamento_erro': painel/visor de impressora ou scanner com código de erro, etiqueta de patrimônio/número de série, peça eletrônica, placa ou equipamento na bancada.\n"
        "- 'documento_nota': nota fiscal, orçamento, contrato impresso, planilha fotografada, checklist ou documento.\n"
        "- 'geral': qualquer outra foto.\n\n"
        "Responda EXCLUSIVAMENTE em JSON válido com esta estrutura:\n"
        "{\n"
        '  "category": "quadro_branco | equipamento_erro | documento_nota | geral",\n'
        '  "title": "Título curto e claro (até 60 caracteres)",\n'
        '  "summary": "Explicação prática, humana e direta em 2 a 4 frases",\n'
        '  "extracted_text": "Texto principal transcrito/lido da imagem (ou vazio)",\n'
        '  "fields": [{"label": "Modelo/Série/Erro/Valor...", "value": "..."}],\n'
        '  "diagnosis_steps": ["Passo técnico 1...", "Passo 2..."],\n'
        '  "action_items": [{"task": "...", "owner": "..."}],\n'
        '  "mermaid_code": "APENAS se for quadro_branco/fluxo: código Mermaid flowchart TD válido com rótulos entre aspas duplas; senão vazio",\n'
        '  "ticket_draft": "APENAS se for equipamento_erro: texto curto pronto para colar no chamado/WhatsApp; senão vazio"\n'
        "}\n"
        "Regras de Mermaid: use 'flowchart TD', IDs simples (A, B, C), rótulos entre aspas como A[\"Entrada de Máquina\"], sem tags HTML."
    )

    prompt = (
        f"Pedido do usuário: {user_instruction.strip()}\n" if user_instruction.strip() else ""
    ) + "Leia e analise esta imagem agora, retornando o JSON estruturado."

    def _call() -> dict[str, Any]:
        client = genai.Client(api_key=cfg.gemini_api_key)
        kwargs: dict[str, Any] = {
            "model": model,
            "system_instruction": system_instruction,
            "input": [
                {"type": "image", "data": b64_data, "mime_type": mime_type},
                {"type": "text", "text": prompt},
            ],
            "store": False,
        }
        if "flash-lite" in model.lower() or "gemini-3.6-flash" in model.lower():
            kwargs["generation_config"] = {"thinking_level": "minimal"}
        elif model.lower().startswith("gemini-4-"):
            kwargs["generation_config"] = {"thinking_level": "low"}
        interaction = client.interactions.create(**kwargs)
        out_txt = interaction.output_text or "{}"
        in_tok, out_tok = extract_interaction_tokens(interaction, len(prompt) + 600, len(out_txt))
        record_token_usage(model=model, feature="Visão / Fotos", input_tokens=in_tok, output_tokens=out_tok)
        return _extract_json_obj(out_txt)

    result = await asyncio.to_thread(_call)
    result.setdefault("category", "geral")
    result.setdefault("title", "Análise de Imagem")
    result.setdefault("summary", "")
    result.setdefault("extracted_text", "")
    result.setdefault("fields", [])
    result.setdefault("diagnosis_steps", [])
    result.setdefault("action_items", [])
    result.setdefault("mermaid_code", "")
    result.setdefault("ticket_draft", "")
    return result
