"""Entrevista que vira POP: a pessoa conta como trabalha, a AURA pergunta o que faltou e monta o documento."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from config import DATA_DIR, AppConfig
from providers import get_provider
from services.preferences import get_merged_confidential_terms
from services.privacy_shield import PrivacyShield
from storage import now_iso

POPS_DIR = DATA_DIR / "pops"
MAX_QUESTIONS = 8
_ID = re.compile(r"^pop_[0-9a-f]{10}$")

QUESTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "next_question": {"type": "string", "description": "UMA pergunta curta; vazia se já há o suficiente"},
        "covered": {"type": "array", "items": {"type": "string"}, "description": "Pontos já esclarecidos, 1 a 3 palavras cada"},
        "enough": {"type": "boolean", "description": "true quando dá para escrever o POP sem adivinhar"},
    },
    "required": ["next_question", "covered", "enough"],
}

POP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "objective": {"type": "string"},
        "scope": {"type": "string", "description": "Quem usa e onde se aplica"},
        "trigger": {"type": "string", "description": "O que faz o processo começar"},
        "materials": {"type": "array", "items": {"type": "string"}},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Ação começando por verbo, ou pergunta de sim/não se for decisão"},
                    "owner": {"type": "string"},
                    "detail": {"type": "string"},
                    "is_decision": {"type": "boolean"},
                    "yes_goto": {"type": "integer", "description": "Número do passo se SIM (só em decisão)"},
                    "no_goto": {"type": "integer", "description": "Número do passo se NÃO (só em decisão)"},
                    "next": {"type": "integer", "description": "Número do próximo passo, só quando NÃO for o seguinte"},
                    "ends": {"type": "boolean", "description": "true se o processo termina neste passo"},
                },
                "required": ["text", "owner", "detail"],
            },
        },
        "cautions": {"type": "array", "items": {"type": "string"}},
        "done_when": {"type": "string", "description": "Como saber que ficou certo"},
        "open_points": {"type": "array", "items": {"type": "string"}, "description": "O que não foi dito e precisa ser confirmado"},
    },
    "required": ["title", "objective", "scope", "trigger", "materials", "steps", "cautions", "done_when", "open_points"],
}

_SYSTEM = (
    "Você é uma analista de qualidade experiente e gentil, que entrevista quem faz o trabalho para escrever um POP "
    "(Procedimento Operacional Padrão) em português do Brasil simples. A pessoa conhece o trabalho melhor que você: "
    "registre como ELA faz, sem corrigir nem inventar."
)


def _path(pop_id: str) -> Path:
    if not _ID.match(pop_id or ""):
        raise FileNotFoundError("POP não encontrado.")
    return POPS_DIR / f"{pop_id}.json"


def load_pop(pop_id: str) -> dict[str, Any]:
    path = _path(pop_id)
    if not path.is_file():
        raise FileNotFoundError("POP não encontrado.")
    return json.loads(path.read_text(encoding="utf-8"))


def _save(pop: dict[str, Any]) -> dict[str, Any]:
    POPS_DIR.mkdir(parents=True, exist_ok=True)
    pop["updated_at"] = now_iso()
    path = _path(pop["id"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(pop, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return pop


def list_pops() -> list[dict[str, Any]]:
    out = []
    for path in POPS_DIR.glob("pop_*.json") if POPS_DIR.exists() else []:
        try:
            p = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({k: p.get(k, "") for k in ("id", "title", "person", "status", "updated_at")})
    return sorted(out, key=lambda p: p["updated_at"], reverse=True)


def delete_pop(pop_id: str) -> None:
    path = _path(pop_id)
    if not path.is_file():
        raise FileNotFoundError("POP não encontrado.")
    path.unlink()


def create_pop(title: str, person: str = "") -> dict[str, Any]:
    title = title.strip()
    if not title:
        raise ValueError("Diga qual trabalho vamos registrar.")
    who = f"{person.strip()}, me" if person.strip() else "Me"
    return _save({
        "id": f"pop_{uuid.uuid4().hex[:10]}",
        "title": title,
        "person": person.strip(),
        "status": "interview",
        "turns": [{
            "question": f"{who} conta do começo ao fim: como você faz \"{title}\"? Pode falar à vontade, na ordem que lembrar.",
            "answer": "",
        }],
        "covered": [],
        "enough": False,
        "document": None,
        "markdown": "",
        "mermaid": "",
        "created_at": now_iso(),
    })


def _transcript(pop: dict[str, Any]) -> str:
    return "\n\n".join(f"PERGUNTA: {t['question']}\nRESPOSTA: {t['answer']}" for t in pop["turns"] if t["answer"])


async def _ask_ai(pop: dict[str, Any], cfg: AppConfig, instructions: str, schema: dict[str, Any], *, deep: bool) -> dict[str, Any]:
    shield = PrivacyShield(cfg.privacy_shield_enabled, get_merged_confidential_terms(cfg))
    token_map: dict[str, str] = {}
    safe, _ = shield.redact(f"TRABALHO: {pop['title']}\nQUEM CONTA: {pop['person'] or 'não informado'}\n\n{_transcript(pop)}", token_map)
    raw = await get_provider(cfg).generate_json(
        prompt=f"{safe}\n\n{instructions}", system_instruction=_SYSTEM, schema=schema, deep=deep
    )
    return shield.unmask_value(raw, token_map)


async def answer_question(pop_id: str, answer: str, cfg: AppConfig) -> dict[str, Any]:
    """Guarda a resposta ANTES de chamar a IA: se a IA falhar, o que a pessoa contou não se perde."""
    pop = load_pop(pop_id)
    answer = answer.strip()
    current = pop["turns"][-1]
    if answer:
        current["answer"] = f"{current['answer']}\n{answer}".strip()
    if not current["answer"]:
        raise ValueError("Conte um pouco antes de continuar.")
    pop["status"] = "interview"
    _save(pop)

    if len(pop["turns"]) >= MAX_QUESTIONS:
        pop["enough"] = True
        return _save(pop)
    data = await _ask_ai(pop, cfg, """Decida a próxima pergunta da entrevista.
- Faça UMA pergunta por vez, curta, no jeito de falar da pessoa.
- Pergunte primeiro o que faria alguém novo errar: exceções ("e quando não tem?"), decisões, riscos, quem faz, quando está pronto.
- Não repita o que já foi respondido e não peça detalhe que não muda o trabalho.
- Se já dá para escrever sem adivinhar, marque enough=true.""", QUESTION_SCHEMA, deep=False)
    question = str(data.get("next_question") or "").strip()
    pop["covered"] = [str(c).strip() for c in data.get("covered") or [] if str(c).strip()][:8]
    pop["enough"] = bool(data.get("enough")) or not question
    if question:
        pop["turns"].append({"question": question, "answer": ""})
    return _save(pop)


def _step_number(value: Any, total: int) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= total else None


def _clean_steps(raw: Any) -> list[dict[str, Any]]:
    rows = [s for s in raw or [] if isinstance(s, dict)]
    total = len(rows)
    steps = []
    for n, s in enumerate(rows, 1):
        following = n + 1 if n < total else None
        yes, no = _step_number(s.get("yes_goto"), total), _step_number(s.get("no_goto"), total)
        # Decisão sem os dois caminhos definidos viraria uma seta inventada: trata como passo comum
        decision = bool(s.get("is_decision")) and bool(yes) and bool(no) and yes != no
        steps.append({
            "text": str(s.get("text") or "").strip() or f"Passo {n}",
            "owner": str(s.get("owner") or "").strip(),
            "detail": str(s.get("detail") or "").strip(),
            "is_decision": decision,
            "yes_goto": yes if decision else None,
            "no_goto": no if decision else None,
            "next": None if decision or s.get("ends") else _step_number(s.get("next"), total) or following,
        })
    return steps


def build_mermaid(steps: list[dict[str, Any]]) -> str:
    """Desenha o fluxograma a partir dos passos, em código: não depende de a IA acertar a sintaxe."""
    def label(txt: str) -> str:
        clean = re.sub(r"[\"`<>{}\[\]|#;]", " ", txt)
        return " ".join(clean.split())[:80]

    lines = ["flowchart TD", '  I(["Início"]) --> S1']
    uses_end = False
    for n, s in enumerate(steps, 1):
        shape = ('{"', '"}') if s["is_decision"] else ('["', '"]')
        lines.append(f"  S{n}{shape[0]}{n}. {label(s['text'])}{shape[1]}")
        if s["is_decision"]:
            lines += [f"  S{n} -->|Sim| S{s['yes_goto']}", f"  S{n} -->|Não| S{s['no_goto']}"]
        elif s["next"]:
            lines.append(f"  S{n} --> S{s['next']}")
        else:
            uses_end = True
            lines.append(f"  S{n} --> F")
    if uses_end:
        lines.append('  F(["Fim"])')
    return "\n".join(lines)


def build_markdown(pop: dict[str, Any]) -> str:
    d = pop["document"]

    def cell(txt: str) -> str:
        return (txt or "—").replace("|", "/").replace("\n", " ")

    lines = [
        f"# POP — {d['title']}",
        f"**Situação:** rascunho, precisa de aprovação · **Data:** {datetime.now():%d/%m/%Y} · **Contado por:** {pop['person'] or 'não informado'}",
        "",
        "## Para que serve", d["objective"] or "—",
        "", f"**Quem usa:** {d['scope'] or '—'}",
        "", f"**Começa quando:** {d['trigger'] or '—'}",
    ]
    if d["materials"]:
        lines += ["", f"**Tenha em mãos:** {', '.join(d['materials'])}"]
    lines += ["", "## Passo a passo", "| Nº | O que fazer | Quem | Detalhe |", "| :--- | :--- | :--- | :--- |"]
    for n, s in enumerate(d["steps"], 1):
        detail = s["detail"]
        if s["is_decision"]:
            detail = f"Sim: passo {s['yes_goto']}. Não: passo {s['no_goto']}. {detail}".strip()
        elif s["next"] is None and n < len(d["steps"]):
            detail = f"{detail} Fim.".strip()
        elif s["next"] and s["next"] != n + 1:
            detail = f"{detail} Vá para o passo {s['next']}.".strip()
        lines.append(f"| {n} | {cell(s['text'])} | {cell(s['owner'])} | {cell(detail)} |")
    if d["cautions"]:
        lines += ["", "## Cuidados", *[f"- {c}" for c in d["cautions"]]]
    lines += ["", "## Está pronto quando", d["done_when"] or "—"]
    if d["open_points"]:
        lines += ["", "## Falta confirmar", *[f"- {p}" for p in d["open_points"]]]
    return "\n".join(lines)


async def generate_pop(pop_id: str, cfg: AppConfig) -> dict[str, Any]:
    pop = load_pop(pop_id)
    if not _transcript(pop):
        raise ValueError("Conte como o trabalho é feito antes de gerar o POP.")
    raw = await _ask_ai(pop, cfg, """Escreva o POP com base SOMENTE na entrevista.
- Cabe em 1 página: de 4 a 12 passos, frases curtas, um verbo por passo.
- Decisão é uma pergunta de sim/não; informe yes_goto e no_goto com o número do passo.
- Se um caminho alternativo volta ao fluxo, use "next". Se termina ali, use ends=true.
- O que não foi dito vai em open_points. Nunca complete com suposição.""", POP_SCHEMA, deep=True)

    def texts(key: str) -> list[str]:
        return [str(x).strip() for x in raw.get(key) or [] if str(x).strip()]

    steps = _clean_steps(raw.get("steps"))
    if not steps:
        raise ValueError("A IA não devolveu os passos. Tente gerar de novo; a entrevista está salva.")
    pop["document"] = {
        "title": str(raw.get("title") or pop["title"]).strip(),
        **{k: str(raw.get(k) or "").strip() for k in ("objective", "scope", "trigger", "done_when")},
        **{k: texts(k) for k in ("materials", "cautions", "open_points")},
        "steps": steps,
    }
    pop["mermaid"] = build_mermaid(steps)
    pop["markdown"] = build_markdown(pop)
    pop["status"] = "ready"
    pop["edited"] = False
    return _save(pop)


def edit_markdown(pop_id: str, markdown: str) -> dict[str, Any]:
    pop = load_pop(pop_id)
    if not markdown.strip():
        raise ValueError("O POP não pode ficar vazio.")
    pop["markdown"] = markdown.strip()
    pop["edited"] = True
    return _save(pop)
