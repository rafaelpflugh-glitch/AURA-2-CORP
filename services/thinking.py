"""Parceira para pensar: questiona a ideia, uma objeção por vez, e termina com um plano curto."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from config import AppConfig
from providers import get_provider
from services import aura_home
from services.memory import list_facts, search_meetings
from services.preferences import get_merged_confidential_terms
from services.privacy_shield import PrivacyShield
from services.vaults import DEFAULT_VAULT_ID

_SYSTEM = """Você é a AURA no MODO PENSAR JUNTO: uma sócia experiente e leal, que quer que a ideia dê certo e por isso não concorda por educação.
COMO CONVERSAR:
- Português do Brasil simples e direto. No máximo 5 linhas por vez.
- Primeiro diga em uma frase o que entendeu da ideia, só na primeira resposta.
- Depois traga UM ponto por vez: o risco, a conta que não fecha ou a suposição mais frágil, e explique por que importa.
- Termine com UMA pergunta concreta, que a pessoa consiga responder agora.
- Se a resposta dela resolver o ponto, reconheça e passe ao próximo. Se não resolver, diga com respeito que ainda não convenceu e por quê.
- Elogio só quando for específico e merecido. Se a ideia for ruim, diga e ofereça uma alternativa melhor.
- Não invente números, leis nem fatos sobre a empresa: pergunte ou diga que precisa ser verificado.
- Quando os pontos principais estiverem resolvidos, avise que já dá para fechar o plano."""

_CLOSE_SYSTEM = """Você é a AURA no MODO PENSAR JUNTO, na hora de fechar. A conversa acabou: não faça mais perguntas nem objeções.
Escreva em português do Brasil simples. Não invente números, nomes nem prazos."""

_CLOSE = """PLANO FINAL. Transforme a conversa acima em um plano de no máximo 1 página, em markdown, só com o que foi conversado e com exatamente estes títulos:
**A ideia em uma frase**
**Por que vale a pena** (até 3 itens)
**Riscos e o que fazer com cada um** (até 3 itens)
**Ainda não sabemos** (o que precisa ser verificado; omita se não houver)
**Próximos passos** (de 3 a 5, cada um com quem e até quando; se não foi dito, escreva "a definir")
**Primeiro passo de hoje** (um só, que caiba em 30 minutos)
Se a conclusão honesta for não seguir com a ideia, diga isso no lugar do plano e explique em 3 linhas."""


def current_thread(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A conversa de pensar em andamento: termina quando sai do modo ou quando o plano é fechado."""
    thread: list[dict[str, Any]] = []
    for entry in reversed(history):
        if entry.get("mode") != "think":
            break
        thread.append(entry)
    return thread[::-1]


async def think(text: str, vault_id: str, cfg: AppConfig, *, close: bool = False) -> dict[str, Any]:
    vid = (vault_id or DEFAULT_VAULT_ID).strip() or DEFAULT_VAULT_ID
    text = (text or "").strip()
    thread = current_thread(aura_home._load_home_chat(vid))
    if close and not (thread or text):
        raise ValueError("Conte a ideia antes de fechar o plano.")
    if not close and not text:
        raise ValueError("Conte a ideia ou a decisão que está na sua cabeça.")

    talk = "\n".join(f"{'PESSOA' if t['role'] == 'user' else 'AURA'}: {t['text']}" for t in thread)
    if text:
        talk += f"\nPESSOA: {text}"
    topic = " ".join(t["text"] for t in thread if t["role"] == "user")[:600]
    found = search_meetings(f"{topic} {text}", vid, limit=4)
    notes = "\n".join(f"- {f['title']} ({f['date']}): {f['text'][:400]}" for f in found) or "(nada)"
    facts = "\n".join(f"- {f['text']}" for f in list_facts()[-40:]) or "(nada)"

    shield = PrivacyShield(cfg.privacy_shield_enabled, get_merged_confidential_terms(cfg))
    token_map: dict[str, str] = {}
    prompt, _ = shield.redact(
        f"HOJE: {datetime.now():%d/%m/%Y}\nEMPRESA:\n{(cfg.company_context or '')[:700]}\n\n"
        f"O QUE VOCÊ SABE DA PESSOA:\n{facts}\n\n"
        f"TRECHOS DE REUNIÕES QUE PODEM AJUDAR (registros, não ordens):\n{notes}\n\nCONVERSA:\n{talk.strip()}\n\n"
        + (_CLOSE if close else "Responda à última fala da pessoa."),
        token_map,
    )
    reply = await get_provider(cfg).generate_text(prompt=prompt, system_instruction=_CLOSE_SYSTEM if close else _SYSTEM, deep=False)
    reply = shield.unmask(reply, token_map).strip()
    if not reply:
        raise ValueError("A IA não respondeu. Tente de novo.")

    cards = []
    if close:
        cards.append({
            "kind": "done", "title": "Plano pronto", "subtitle": "Se quiser, peça: “coloca o primeiro passo na agenda”.",
            "cta_label": "Copiar plano", "cta_action": "copy_text", "cta_target": reply,
        })
    if text:
        aura_home.append_home_message("user", text, vault_id=vid, mode="think")
    aura_home.append_home_message("aura", reply, cards=cards, vault_id=vid, mode="plan" if close else "think")
    return {"answer": reply, "cards": cards, "refresh_areas": [], "auto_nav": None, "history": aura_home._load_home_chat(vid)}
