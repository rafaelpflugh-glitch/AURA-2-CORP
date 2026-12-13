"""Gerenciamento de tokens temporários de pareamento por QR Code para a rota dedicada /mobile."""

from __future__ import annotations

import hmac
import secrets
import time
from typing import Any

MOBILE_TOKEN_TTL_SECONDS = 12 * 3600  # 12 horas

_ACTIVE_TOKENS: dict[str, float] = {}
_CURRENT_TOKEN: str = ""


def _prune_expired(now: float | None = None) -> None:
    ts = now if now is not None else time.time()
    expired = [tok for tok, exp in _ACTIVE_TOKENS.items() if exp <= ts]
    for tok in expired:
        _ACTIVE_TOKENS.pop(tok, None)


def get_or_create_mobile_token(ttl_seconds: int = MOBILE_TOKEN_TTL_SECONDS) -> dict[str, Any]:
    """Retorna token de pareamento vigente ou gera um novo token criptográfico."""
    global _CURRENT_TOKEN
    now = time.time()
    _prune_expired(now)

    if _CURRENT_TOKEN and _CURRENT_TOKEN in _ACTIVE_TOKENS and (_ACTIVE_TOKENS[_CURRENT_TOKEN] - now) > 1800:
        exp = _ACTIVE_TOKENS[_CURRENT_TOKEN]
        return {"token": _CURRENT_TOKEN, "expires_at": exp, "ttl_hours": round((exp - now) / 3600.0, 1)}

    tok = secrets.token_urlsafe(18)
    exp = now + max(300, int(ttl_seconds))
    _ACTIVE_TOKENS[tok] = exp
    _CURRENT_TOKEN = tok
    return {"token": tok, "expires_at": exp, "ttl_hours": round(ttl_seconds / 3600.0, 1)}


def rotate_mobile_token(ttl_seconds: int = MOBILE_TOKEN_TTL_SECONDS) -> dict[str, Any]:
    """Revoga tokens anteriores e cria um novo token de QR Code."""
    global _CURRENT_TOKEN
    _ACTIVE_TOKENS.clear()
    _CURRENT_TOKEN = ""
    return get_or_create_mobile_token(ttl_seconds=ttl_seconds)


def verify_mobile_token(candidate: str | None) -> bool:
    """Valida token de QR Code em tempo constante."""
    raw = (candidate or "").strip()
    if not raw:
        return False
    now = time.time()
    _prune_expired(now)
    for tok, exp in list(_ACTIVE_TOKENS.items()):
        if exp > now and hmac.compare_digest(tok, raw):
            return True
    return False
