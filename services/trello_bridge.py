"""Integração opcional AURA 2 CORP ↔ Trello (API oficial REST v1 via httpx)."""

from __future__ import annotations

from typing import Any

import httpx

TRELLO_API_BASE = "https://api.trello.com/1"
_TIMEOUT = 15.0


def _auth_params(api_key: str, token: str) -> dict[str, str]:
    k = (api_key or "").strip()
    t = (token or "").strip()
    if not k or not t:
        raise ValueError(
            "Trello não configurado. Abra Minha AURA → Integração Trello e informe sua API Key e Token."
        )
    return {"key": k, "token": t}


def _raise_for_trello(resp: httpx.Response) -> None:
    if resp.status_code == 401:
        raise PermissionError("API Key ou Token do Trello inválido ou expirado.")
    if resp.status_code >= 400:
        detail = (resp.text or "").strip()[:200]
        raise RuntimeError(f"Erro Trello ({resp.status_code}): {detail}")


async def test_trello_connection(api_key: str, token: str) -> dict[str, Any]:
    """Valida credenciais e retorna usuário + quadros abertos."""
    params = _auth_params(api_key, token)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        me_resp = await client.get(
            f"{TRELLO_API_BASE}/members/me",
            params={**params, "fields": "fullName,username"},
        )
        _raise_for_trello(me_resp)
        me = me_resp.json()

        boards_resp = await client.get(
            f"{TRELLO_API_BASE}/members/me/boards",
            params={**params, "filter": "open", "fields": "id,name,shortUrl"},
        )
        _raise_for_trello(boards_resp)
        boards = [
            {"id": b["id"], "name": b.get("name", ""), "url": b.get("shortUrl", "")}
            for b in (boards_resp.json() or [])
        ]

    return {
        "ok": True,
        "member": me.get("fullName") or me.get("username") or "Trello",
        "username": me.get("username") or "",
        "boards": boards,
    }


async def list_board_lists(api_key: str, token: str, board_id: str) -> list[dict[str, Any]]:
    params = _auth_params(api_key, token)
    if not board_id.strip():
        raise ValueError("Selecione um quadro do Trello primeiro.")
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.get(
            f"{TRELLO_API_BASE}/boards/{board_id.strip()}/lists",
            params={**params, "filter": "open", "fields": "id,name"},
        )
        _raise_for_trello(resp)
        return [{"id": l["id"], "name": l.get("name", "")} for l in (resp.json() or [])]


async def search_cards(
    api_key: str,
    token: str,
    *,
    query: str = "",
    board_id: str = "",
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Lista ou filtra cartões abertos do quadro configurado (ou busca global no Trello)."""
    params = _auth_params(api_key, token)
    q = (query or "").strip().lower()
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        if board_id.strip():
            lists_map = {
                l["id"]: l["name"]
                for l in await list_board_lists(api_key, token, board_id)
            }
            resp = await client.get(
                f"{TRELLO_API_BASE}/boards/{board_id.strip()}/cards/open",
                params={**params, "fields": "id,name,desc,idList,shortUrl,dateLastActivity"},
            )
            _raise_for_trello(resp)
            cards = resp.json() or []
            if q:
                cards = [
                    c for c in cards
                    if q in (c.get("name") or "").lower()
                    or q in (c.get("desc") or "").lower()
                    or q in lists_map.get(c.get("idList", ""), "").lower()
                ]
            return [
                {
                    "id": c["id"],
                    "name": c.get("name", ""),
                    "desc": (c.get("desc") or "")[:240],
                    "list_id": c.get("idList", ""),
                    "list_name": lists_map.get(c.get("idList", ""), ""),
                    "url": c.get("shortUrl", ""),
                }
                for c in cards[:limit]
            ]

        if not q:
            raise ValueError("Configure um quadro padrão do Trello ou informe um termo de busca.")
        resp = await client.get(
            f"{TRELLO_API_BASE}/search",
            params={
                **params,
                "query": q,
                "modelTypes": "cards",
                "card_fields": "id,name,desc,idList,shortUrl",
                "cards_limit": limit,
            },
        )
        _raise_for_trello(resp)
        cards = (resp.json() or {}).get("cards") or []
        return [
            {
                "id": c["id"],
                "name": c.get("name", ""),
                "desc": (c.get("desc") or "")[:240],
                "list_id": c.get("idList", ""),
                "list_name": "",
                "url": c.get("shortUrl", ""),
            }
            for c in cards[:limit]
        ]


async def create_card(
    api_key: str,
    token: str,
    *,
    list_id: str,
    name: str,
    desc: str = "",
) -> dict[str, Any]:
    params = _auth_params(api_key, token)
    if not list_id.strip():
        raise ValueError("Selecione uma Lista padrão do Trello em Minha AURA → Integração Trello.")
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Informe o título do cartão do Trello.")

    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.post(
            f"{TRELLO_API_BASE}/cards",
            params={
                **params,
                "idList": list_id.strip(),
                "name": clean_name[:200],
                "desc": (desc or "").strip()[:4000],
            },
        )
        _raise_for_trello(resp)
        c = resp.json()
        return {
            "id": c["id"],
            "name": c.get("name", clean_name),
            "url": c.get("shortUrl") or c.get("url") or "",
        }


async def add_comment(api_key: str, token: str, card_id: str, text: str) -> dict[str, Any]:
    params = _auth_params(api_key, token)
    clean_txt = (text or "").strip()
    if not clean_txt:
        raise ValueError("Comentário vazio.")
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.post(
            f"{TRELLO_API_BASE}/cards/{card_id.strip()}/actions/comments",
            params={**params, "text": clean_txt[:4000]},
        )
        _raise_for_trello(resp)
        return {"ok": True, "card_id": card_id}


async def attach_file_to_card(
    api_key: str,
    token: str,
    *,
    card_id: str,
    filename: str,
    content: bytes,
    mime_type: str = "application/octet-stream",
) -> dict[str, Any]:
    """Anexa uma imagem, PDF ou documento diretamente a um cartão do Trello."""
    params = _auth_params(api_key, token)
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{TRELLO_API_BASE}/cards/{card_id.strip()}/attachments",
            params=params,
            files={"file": (filename or "anexo.bin", content, mime_type)},
        )
        _raise_for_trello(resp)
        att = resp.json()
        return {
            "ok": True,
            "id": att.get("id", ""),
            "name": att.get("name", filename),
            "url": att.get("url", ""),
        }


async def move_card(api_key: str, token: str, card_id: str, target_list_id: str) -> dict[str, Any]:
    params = _auth_params(api_key, token)
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        resp = await client.put(
            f"{TRELLO_API_BASE}/cards/{card_id.strip()}",
            params={**params, "idList": target_list_id.strip()},
        )
        _raise_for_trello(resp)
        c = resp.json()
        return {"ok": True, "id": c.get("id", card_id), "list_id": c.get("idList", target_list_id)}
