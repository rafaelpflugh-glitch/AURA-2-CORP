"""Escudo de Privacidade LGPD (redação reversível antes de enviar contexto à IA).

Mascara automaticamente chaves de API, CPF, CNPJ, e-mails, cartões, telefones
e termos confidenciais personalizados (ex.: nomes de clientes/contratos) antes
do envio para APIs externas, restaurando localmente na resposta.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

BASE_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("KEY", re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{20,}|sk-[A-Za-z0-9\-_]{16,}|ghp_[A-Za-z0-9]{20,})\b")),
    ("CPF", re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")),
    ("CNPJ", re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b")),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("CARTAO", re.compile(r"\b(?:\d[ -]*?){13,19}\b")),
    ("TEL", re.compile(r"(?:\+\d{1,3}[\s-]?)?(?:\(?\d{2,3}\)?[\s-]?)?\d{4,5}[-\s]\d{4}\b")),
]


@dataclass
class PrivacyShield:
    enabled: bool = True
    custom_terms: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        cleaned = []
        for t in self.custom_terms or []:
            s = str(t).strip()
            if len(s) >= 2:
                cleaned.append(s)
        # Mais longos primeiro para evitar colisões parciais
        self.custom_terms = sorted(set(cleaned), key=len, reverse=True)

    def redact(self, text: str, shared_map: dict[str, str] | None = None) -> tuple[str, dict[str, str]]:
        token_map = shared_map if shared_map is not None else {}
        if not self.enabled or not text:
            return text, token_map

        output = text

        def _replace(match_str: str, label: str) -> str:
            for tok, orig in token_map.items():
                if orig == match_str:
                    return tok
            token = f"[{label}_{len(token_map) + 1}]"
            token_map[token] = match_str
            return token

        # Termos confidenciais personalizados
        for term in self.custom_terms:
            rx = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)
            output = rx.sub(lambda m: _replace(m.group(0), "CONFIDENCIAL"), output)

        # Regras padrão LGPD
        for label, rx in BASE_RULES:
            def _rule_sub(m: re.Match[str], lbl: str = label) -> str:
                val = m.group(0)
                if lbl == "CARTAO":
                    digits = re.sub(r"\D", "", val)
                    if len(digits) < 13 or len(digits) > 19:
                        return val
                return _replace(val, lbl)

            output = rx.sub(_rule_sub, output)

        return output, token_map

    def unmask(self, text: str, token_map: dict[str, str]) -> str:
        if not text or not token_map:
            return text
        result = text
        for token, original in token_map.items():
            result = result.replace(token, original)
        return result

    def unmask_value(self, value: Any, token_map: dict[str, str]) -> Any:
        if not token_map or value is None:
            return value
        if isinstance(value, str):
            return self.unmask(value, token_map)
        if isinstance(value, list):
            return [self.unmask_value(v, token_map) for v in value]
        if isinstance(value, dict):
            return {k: self.unmask_value(v, token_map) for k, v in value.items()}
        return value
