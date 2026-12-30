"""Garante uma AURA só por PC: abrir de novo mostra a que já está rodando, ou troca se o programa foi atualizado."""

from __future__ import annotations

import time
from typing import Any

import httpx

from config import BASE_DIR

_servers: list[Any] = []


def _current_stamp() -> str:
    files = [BASE_DIR / "app.py", BASE_DIR / "config.py", BASE_DIR / "storage.py"]
    files += [*(BASE_DIR / "services").glob("*.py"), *(BASE_DIR / "providers").glob("*.py")]
    return str(int(max(f.stat().st_mtime for f in files if f.is_file())))


CODE_STAMP = _current_stamp()  # versão do código que ESTE processo carregou


def register_servers(servers: list[Any]) -> None:
    _servers[:] = servers


def request_stop() -> bool:
    for srv in _servers:
        srv.should_exit = True
    return bool(_servers)


def _health(port: int) -> dict[str, Any] | None:
    try:
        with httpx.Client(trust_env=False, timeout=1.5) as client:
            data = client.get(f"http://127.0.0.1:{port}/api/health").json()
    except (httpx.HTTPError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("server_mode") is False else None


def already_running(port: int) -> bool:
    """True se outra AURA atualizada já atende nesta porta. Uma versão antiga é encerrada para dar lugar a esta."""
    running = _health(port)
    if not running:
        return False
    if running.get("code_stamp") == CODE_STAMP:
        return True
    try:
        with httpx.Client(trust_env=False, timeout=3) as client:
            stopped = client.post(f"http://127.0.0.1:{port}/api/app/quit", headers={"X-Aura-Local": "1"}).status_code == 200
    except httpx.HTTPError:
        stopped = False
    if not stopped:
        return False  # versão antiga demais para obedecer: segue como antes, na próxima porta livre
    for _ in range(40):
        if not _health(port):
            return False
        time.sleep(0.25)
    return True
