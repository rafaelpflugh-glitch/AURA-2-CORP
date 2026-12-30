"""Autenticação opcional por senha de ambiente (cookie HttpOnly assinado com HMAC)."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from collections import defaultdict
from typing import Any

from config import DATA_DIR, ensure_dirs

SESSION_COOKIE_NAME = "aura_session"
SESSION_TTL_SECONDS = 14 * 24 * 3600  # 14 dias
_SECRET_FILE = DATA_DIR / ".session_secret"

# Proteção simples contra força bruta por IP (em memória)
_FAILED_ATTEMPTS: dict[str, list[float]] = defaultdict(list)
_MAX_ATTEMPTS = 8
_WINDOW_SECONDS = 300

# Valor público do .env.example: nunca aceito em modo servidor
_EXAMPLE_PASSWORD = "troque-por-uma-senha-forte"


def get_access_password() -> str:
    """Retorna a senha corporativa configurada via variável de ambiente (vazio = login desativado)."""
    return os.getenv("AURA_ACCESS_PASSWORD", "").strip()


def is_auth_enabled() -> bool:
    return bool(get_access_password())


def server_password_problem() -> str:
    """Explica por que a senha não serve para modo servidor (vazio = tudo certo)."""
    password = get_access_password()
    if not password:
        return "defina a variável AURA_ACCESS_PASSWORD com uma senha forte."
    if password == _EXAMPLE_PASSWORD:
        return "AURA_ACCESS_PASSWORD ainda é a senha de exemplo do .env.example; troque por uma senha forte."
    return ""


def _get_signing_key() -> bytes:
    env_secret = os.getenv("AURA_SESSION_SECRET", "").strip()
    if env_secret:
        base_secret = env_secret.encode("utf-8")
    else:
        ensure_dirs()
        if _SECRET_FILE.exists():
            raw = _SECRET_FILE.read_text(encoding="utf-8").strip()
        else:
            raw = secrets.token_hex(32)
            _SECRET_FILE.write_text(raw, encoding="utf-8")
            try:
                os.chmod(_SECRET_FILE, 0o600)
            except OSError:
                pass
        base_secret = raw.encode("utf-8")

    # Vincula a assinatura à senha atual: trocar AURA_ACCESS_PASSWORD invalida cookies antigos
    pwd_hash = hashlib.sha256(get_access_password().encode("utf-8")).digest()
    return hmac.new(base_secret, pwd_hash, hashlib.sha256).digest()


def verify_password(candidate: str) -> bool:
    expected = get_access_password()
    if not expected:
        return True
    return hmac.compare_digest(candidate.strip().encode("utf-8"), expected.encode("utf-8"))


def create_session_token(ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
    expires = int(time.time()) + ttl_seconds
    payload = f"v1.{expires}"
    sig = hmac.new(_get_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session_token(token: str | None) -> bool:
    if not is_auth_enabled():
        return True
    if not token or token.count(".") != 2:
        return False
    version, exp_str, sig = token.split(".", 2)
    if version != "v1":
        return False
    try:
        expires = int(exp_str)
    except ValueError:
        return False
    if expires < int(time.time()):
        return False
    payload = f"{version}.{exp_str}"
    expected_sig = hmac.new(_get_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected_sig)


def is_request_authenticated(request_or_ws: Any) -> bool:
    if not is_auth_enabled():
        return True
    token = request_or_ws.cookies.get(SESSION_COOKIE_NAME)
    return verify_session_token(token)


def is_https_request(request: Any) -> bool:
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if forwarded_proto == "https":
        return True
    return getattr(request.url, "scheme", "") == "https"


def check_rate_limit(client_ip: str) -> tuple[bool, int]:
    """Retorna (permitido, segundos_restantes) para evitar brute force no login."""
    now = time.time()
    recent = [t for t in _FAILED_ATTEMPTS[client_ip] if now - t < _WINDOW_SECONDS]
    _FAILED_ATTEMPTS[client_ip] = recent
    if len(recent) >= _MAX_ATTEMPTS:
        retry_after = max(1, int(_WINDOW_SECONDS - (now - recent[0])))
        return False, retry_after
    return True, 0


def record_failed_attempt(client_ip: str) -> None:
    _FAILED_ATTEMPTS[client_ip].append(time.time())


def clear_failed_attempts(client_ip: str) -> None:
    _FAILED_ATTEMPTS.pop(client_ip, None)
