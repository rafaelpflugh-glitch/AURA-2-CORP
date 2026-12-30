"""Memória da AURA: o que o usuário pediu para guardar e a busca no que foi dito e decidido nas reuniões."""

from __future__ import annotations

import json
import math
import re
import unicodedata
import uuid
from collections import Counter
from typing import Any

from config import DATA_DIR
from services.vaults import DEFAULT_VAULT_ID, is_vault_unlocked
from storage import list_meetings, load_meeting, now_iso

MEMORY_FILE = DATA_DIR / "memory.json"
MAX_FACTS = 200

_STOP = set(
    "que com para por uma uns umas dos das nos nas pelo pela isso esse essa este esta aquele aquela ele ela eles elas "
    "voce nos seu sua meu minha foi era sao ser estar esta tem ter fez fazer como quando onde qual quais quem mais menos "
    "muito sobre entre ate sem sob mas nao sim tambem reuniao reunioes combinamos combinado combinou decidimos decidido "
    "decidiu falamos falou disse gente aura ficou lembra lembrar ultima ultimo algo coisa".split()
)


def _stems(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", (text or "").lower())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    # Prefixo de 5 letras aproxima singular/plural e conjugações sem depender de biblioteca
    return [w[:5] for w in re.findall(r"[a-z0-9]{3,}", plain) if w not in _STOP]


# ─── Fatos guardados a pedido ────────────────────────────────────────────────

def list_facts() -> list[dict[str, Any]]:
    try:
        data = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _save(facts: list[dict[str, Any]]) -> None:
    MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = MEMORY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(facts, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(MEMORY_FILE)


def add_fact(text: str, source: str = "conversa") -> dict[str, Any]:
    text = " ".join((text or "").split())[:400]
    if not text:
        raise ValueError("Diga o que devo guardar.")
    facts = list_facts()
    same = next((f for f in facts if f["text"].casefold() == text.casefold()), None)
    if same:
        return same
    if len(facts) >= MAX_FACTS:
        raise ValueError("A memória está cheia. Apague o que não serve mais.")
    fact = {"id": f"mem_{uuid.uuid4().hex[:8]}", "text": text, "source": source, "created_at": now_iso()}
    _save([*facts, fact])
    return fact


def delete_fact(fact_id: str) -> bool:
    facts = list_facts()
    left = [f for f in facts if f["id"] != fact_id]
    if len(left) == len(facts):
        return False
    _save(left)
    return True


# ─── Busca nas reuniões ──────────────────────────────────────────────────────

def _passages(m: dict[str, Any]) -> list[tuple[str, float]]:
    """Trechos de uma reunião com peso: o que foi decidido vale mais do que o que foi só falado."""
    block = m.get("final_minutes") or {}
    live = m.get("live_analysis") or {}
    out: list[tuple[str, float]] = []
    for r in block.get("resolutions") or live.get("resolutions") or []:
        detail = r.get("detail") or r.get("description") or ""
        out.append((f"Decisão ({r.get('status') or 'pendente'}): {r.get('title', '')}. {detail}".strip(), 1.5))
    for a in block.get("action_items") or live.get("action_items") or []:
        out.append((f"Tarefa: {a.get('task', '')} | Responsável: {a.get('owner') or 'a definir'} | Prazo: {a.get('deadline') or 'sem prazo'}", 1.4))
    summary = block.get("executive_summary") or live.get("summary") or ""
    if summary:
        out.append((f"Resumo: {summary}", 1.1))
    # Falas em janelas: a resposta costuma vir na frase seguinte à da palavra procurada
    lines = [f"{s.get('speaker') or 'Alguém'}: {s.get('text', '')}" for s in m.get("transcript") or [] if s.get("text")]
    for i in range(0, len(lines), 3):
        out.append((" / ".join(lines[i:i + 5]), 1.0))
    return out


def search_meetings(query: str, vault_id: str = DEFAULT_VAULT_ID, *, limit: int = 6, exclude_local: bool = True) -> list[dict[str, Any]]:
    """Trechos mais ligados à pergunta. Reunião 100% local fica de fora do que vai para a nuvem."""
    terms = set(_stems(query))
    if not terms or not is_vault_unlocked(vault_id):
        return []
    rows: list[dict[str, Any]] = []
    seen_in: Counter[str] = Counter()
    for meta in list_meetings(vault_id=vault_id):
        if exclude_local and meta.get("local_only"):
            continue
        meeting = load_meeting(meta["id"]) or {}
        head = set(_stems(f"{meta.get('title', '')} {meta.get('participants', '')}")) & terms
        for text, weight in _passages(meeting):
            body = set(_stems(text)) & terms
            seen_in.update(body)
            if body or head:
                rows.append({"meta": meta, "text": text, "weight": weight, "body": body, "head": head})
    total = max(len(rows), 1)

    def rarity(term: str) -> float:
        return math.log(1 + total / (1 + seen_in[term]))

    for r in rows:
        r["score"] = r["weight"] * (sum(rarity(t) for t in r["body"]) + 0.5 * sum(rarity(t) for t in r["head"] - r["body"]))
    # Empate: fica o mais recente (list_meetings já vem do mais novo para o mais antigo e a ordenação é estável)
    rows.sort(key=lambda r: r["score"], reverse=True)

    out, per_meeting = [], Counter()
    for r in rows:
        mid = r["meta"]["id"]
        if r["score"] <= 0 or per_meeting[mid] >= 3:
            continue
        per_meeting[mid] += 1
        out.append({"meeting_id": mid, "title": r["meta"]["title"], "date": (r["meta"].get("created_at") or "")[:10], "text": r["text"][:700]})
        if len(out) >= limit:
            break
    return out
