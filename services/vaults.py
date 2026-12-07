"""Cofres Corporativos com isolamento por setor e criptografia real AES-256-GCM."""

from __future__ import annotations

import base64
import json
import os
import re
import uuid
from datetime import datetime
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from config import DATA_DIR, ensure_dirs

VAULTS_FILE = DATA_DIR / "vaults.json"
DEFAULT_VAULT_ID = "geral"
_KDF_ITERATIONS = 200_000
_SENTINEL = b"AURA2CORP_VAULT_V1_OK"

# Chaves derivadas ficam EXCLUSIVAMENTE em memória RAM enquanto o cofre está destrancado.
# Reiniciar o servidor ou clicar em "Trancar" apaga a chave da RAM.
_UNLOCKED_KEYS: dict[str, bytes] = {}


class VaultLockedError(PermissionError):
    """Lançada quando uma operação tenta ler/gravar dados de um cofre criptografado trancado."""

    def __init__(self, vault_id: str, message: str = "Cofre trancado. Informe a senha para desbloquear.") -> None:
        super().__init__(message)
        self.vault_id = vault_id


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _slugify(name: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
    return clean[:32] or f"cofre_{uuid.uuid4().hex[:6]}"


def _derive_key(password: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=_KDF_ITERATIONS,
    )
    return kdf.derive(password.encode("utf-8"))


def _encrypt_raw(key: bytes, plaintext: bytes) -> tuple[str, str]:
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plaintext, None)
    return base64.b64encode(nonce).decode("ascii"), base64.b64encode(ct).decode("ascii")


def _decrypt_raw(key: bytes, nonce_b64: str, ct_b64: str) -> bytes:
    nonce = base64.b64decode(nonce_b64)
    ct = base64.b64decode(ct_b64)
    return AESGCM(key).decrypt(nonce, ct, None)


def _default_vaults() -> list[dict[str, Any]]:
    now = _now_iso()
    return [
        {
            "id": "geral",
            "name": "Geral CPA",
            "description": "Reuniões gerais e pautas abertas da empresa",
            "default_lens": "solucoes_digitais",
            "encrypted": False,
            "salt": "",
            "verifier_nonce": "",
            "verifier_ct": "",
            "system": True,
            "created_at": now,
        },
        {
            "id": "diretoria",
            "name": "Diretoria",
            "description": "Estratégia, metas, orçamento e decisões executivas (ative senha para criptografar)",
            "default_lens": "executiva",
            "encrypted": False,
            "salt": "",
            "verifier_nonce": "",
            "verifier_ct": "",
            "system": False,
            "created_at": now,
        },
        {
            "id": "qualidade",
            "name": "Qualidade & Processos",
            "description": "Fluxogramas, POPs, RACI e organização interna dos setores",
            "default_lens": "qualidade_processos",
            "encrypted": False,
            "salt": "",
            "verifier_nonce": "",
            "verifier_ct": "",
            "system": False,
            "created_at": now,
        },
        {
            "id": "tecnica",
            "name": "Técnica & Bancada",
            "description": "Manutenção, eletrônica, TI, equipamentos e automações",
            "default_lens": "solucoes_digitais",
            "encrypted": False,
            "salt": "",
            "verifier_nonce": "",
            "verifier_ct": "",
            "system": False,
            "created_at": now,
        },
        {
            "id": "comercial",
            "name": "Comercial & Clientes",
            "description": "Propostas, contratos, atendimento e novos negócios",
            "default_lens": "comercial",
            "encrypted": False,
            "salt": "",
            "verifier_nonce": "",
            "verifier_ct": "",
            "system": False,
            "created_at": now,
        },
    ]


def _load_vaults_raw() -> list[dict[str, Any]]:
    ensure_dirs()
    if not VAULTS_FILE.exists():
        vaults = _default_vaults()
        _save_vaults_raw(vaults)
        return vaults
    try:
        data = json.loads(VAULTS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list) and data:
            if not any(v.get("id") == DEFAULT_VAULT_ID for v in data):
                data.insert(0, _default_vaults()[0])
                _save_vaults_raw(data)
            return data
    except Exception:
        pass
    vaults = _default_vaults()
    _save_vaults_raw(vaults)
    return vaults


def _save_vaults_raw(vaults: list[dict[str, Any]]) -> None:
    ensure_dirs()
    VAULTS_FILE.write_text(json.dumps(vaults, indent=2, ensure_ascii=False), encoding="utf-8")


def _public_vault_view(v: dict[str, Any]) -> dict[str, Any]:
    vid = v["id"]
    encrypted = bool(v.get("encrypted"))
    unlocked = (not encrypted) or (vid in _UNLOCKED_KEYS)
    return {
        "id": vid,
        "name": v.get("name", vid),
        "description": v.get("description", ""),
        "default_lens": v.get("default_lens", "solucoes_digitais"),
        "encrypted": encrypted,
        "unlocked": unlocked,
        "locked": encrypted and not unlocked,
        "cipher": "AES-256-GCM" if encrypted else None,
        "system": bool(v.get("system", False)),
        "created_at": v.get("created_at", ""),
    }


def list_vaults() -> list[dict[str, Any]]:
    return [_public_vault_view(v) for v in _load_vaults_raw()]


def get_vault(vault_id: str) -> dict[str, Any] | None:
    vid = (vault_id or DEFAULT_VAULT_ID).strip() or DEFAULT_VAULT_ID
    for v in _load_vaults_raw():
        if v.get("id") == vid:
            return _public_vault_view(v)
    return None


def get_vault_raw(vault_id: str) -> dict[str, Any] | None:
    vid = (vault_id or DEFAULT_VAULT_ID).strip() or DEFAULT_VAULT_ID
    for v in _load_vaults_raw():
        if v.get("id") == vid:
            return v
    return None


def is_vault_encrypted(vault_id: str) -> bool:
    v = get_vault_raw(vault_id)
    return bool(v and v.get("encrypted"))


def is_vault_unlocked(vault_id: str) -> bool:
    v = get_vault_raw(vault_id)
    if not v or not v.get("encrypted"):
        return True
    return v["id"] in _UNLOCKED_KEYS


def get_vault_key(vault_id: str) -> bytes | None:
    """Retorna a chave AES-256 em RAM se o cofre for criptografado; None se aberto; erro se trancado."""
    v = get_vault_raw(vault_id)
    if not v or not v.get("encrypted"):
        return None
    key = _UNLOCKED_KEYS.get(v["id"])
    if key is None:
        raise VaultLockedError(v["id"])
    return key


def create_vault(
    name: str,
    *,
    description: str = "",
    default_lens: str = "solucoes_digitais",
    encrypted: bool = False,
    password: str = "",
) -> dict[str, Any]:
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Informe um nome para o cofre.")

    if encrypted and len(password.strip()) < 4:
        raise ValueError("Cofres criptografados exigem uma senha com pelo menos 4 caracteres.")

    vaults = _load_vaults_raw()
    base_id = _slugify(clean_name)
    vid = base_id
    existing_ids = {v["id"] for v in vaults}
    suffix = 2
    while vid in existing_ids:
        vid = f"{base_id}_{suffix}"
        suffix += 1

    entry: dict[str, Any] = {
        "id": vid,
        "name": clean_name,
        "description": description.strip(),
        "default_lens": default_lens or "solucoes_digitais",
        "encrypted": bool(encrypted),
        "salt": "",
        "verifier_nonce": "",
        "verifier_ct": "",
        "system": False,
        "created_at": _now_iso(),
    }

    if encrypted:
        salt = os.urandom(16)
        key = _derive_key(password.strip(), salt)
        v_nonce, v_ct = _encrypt_raw(key, _SENTINEL)
        entry["salt"] = base64.b64encode(salt).decode("ascii")
        entry["verifier_nonce"] = v_nonce
        entry["verifier_ct"] = v_ct
        # Já deixa destrancado na sessão atual para uso imediato
        _UNLOCKED_KEYS[vid] = key

    vaults.append(entry)
    _save_vaults_raw(vaults)
    return _public_vault_view(entry)


def enable_vault_encryption(vault_id: str, password: str) -> dict[str, Any]:
    """Ativa criptografia AES-256-GCM em um cofre existente aberto e retorna o cofre destrancado."""
    if len(password.strip()) < 4:
        raise ValueError("Defina uma senha com pelo menos 4 caracteres.")
    if vault_id == DEFAULT_VAULT_ID:
        raise ValueError("O cofre 'Geral CPA' permanece aberto como padrão. Crie ou proteja um cofre específico (ex.: Diretoria).")

    vaults = _load_vaults_raw()
    target = None
    for v in vaults:
        if v["id"] == vault_id:
            target = v
            break
    if not target:
        raise FileNotFoundError("Cofre não encontrado.")
    if target.get("encrypted"):
        raise ValueError("Este cofre já está criptografado com AES-256-GCM.")

    salt = os.urandom(16)
    key = _derive_key(password.strip(), salt)
    v_nonce, v_ct = _encrypt_raw(key, _SENTINEL)
    target["encrypted"] = True
    target["salt"] = base64.b64encode(salt).decode("ascii")
    target["verifier_nonce"] = v_nonce
    target["verifier_ct"] = v_ct
    _save_vaults_raw(vaults)
    _UNLOCKED_KEYS[vault_id] = key
    return _public_vault_view(target)


def unlock_vault(vault_id: str, password: str) -> dict[str, Any]:
    v = get_vault_raw(vault_id)
    if not v:
        raise FileNotFoundError("Cofre não encontrado.")
    if not v.get("encrypted"):
        return _public_vault_view(v)

    salt = base64.b64decode(v["salt"])
    key = _derive_key(password.strip(), salt)
    try:
        plain = _decrypt_raw(key, v["verifier_nonce"], v["verifier_ct"])
    except (InvalidTag, ValueError) as exc:
        raise PermissionError("Senha do cofre incorreta.") from exc
    if plain != _SENTINEL:
        raise PermissionError("Senha do cofre incorreta.")

    _UNLOCKED_KEYS[v["id"]] = key
    return _public_vault_view(v)


def lock_vault(vault_id: str) -> dict[str, Any]:
    v = get_vault_raw(vault_id)
    if not v:
        raise FileNotFoundError("Cofre não encontrado.")
    _UNLOCKED_KEYS.pop(v["id"], None)
    return _public_vault_view(v)


def lock_all_vaults() -> None:
    _UNLOCKED_KEYS.clear()


def delete_vault(vault_id: str) -> bool:
    if vault_id == DEFAULT_VAULT_ID:
        raise ValueError("O cofre 'Geral CPA' não pode ser removido.")
    vaults = _load_vaults_raw()
    after = [v for v in vaults if v["id"] != vault_id]
    if len(after) == len(vaults):
        return False
    _UNLOCKED_KEYS.pop(vault_id, None)
    _save_vaults_raw(after)
    return True


# ─── Envelope AES-256-GCM para Reuniões e Áudios em Disco ────────────────────

def encrypt_json_payload(vault_id: str, meeting_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    key = get_vault_key(vault_id)
    if key is None:
        return payload
    raw_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    nonce_b64, ct_b64 = _encrypt_raw(key, raw_bytes)
    return {
        "id": meeting_id,
        "vault_id": vault_id,
        "encrypted": True,
        "alg": "AES-256-GCM",
        "nonce": nonce_b64,
        "ciphertext": ct_b64,
        "updated_at": payload.get("updated_at") or _now_iso(),
    }


def decrypt_json_payload(envelope: dict[str, Any]) -> dict[str, Any]:
    if not envelope.get("encrypted"):
        return envelope
    vault_id = envelope.get("vault_id") or DEFAULT_VAULT_ID
    key = get_vault_key(vault_id)
    if key is None:
        raise VaultLockedError(vault_id)
    try:
        plain = _decrypt_raw(key, envelope["nonce"], envelope["ciphertext"])
        data = json.loads(plain.decode("utf-8"))
        data["vault_id"] = vault_id
        return data
    except (InvalidTag, ValueError, KeyError) as exc:
        raise VaultLockedError(vault_id, "Não foi possível descriptografar os dados deste cofre.") from exc


def encrypt_bytes_for_vault(vault_id: str, raw: bytes) -> bytes:
    key = get_vault_key(vault_id)
    if key is None:
        return raw
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, raw, None)
    return b"AURAENC1" + nonce + ct


def decrypt_bytes_for_vault(vault_id: str, blob: bytes) -> bytes:
    if not blob.startswith(b"AURAENC1"):
        return blob
    key = get_vault_key(vault_id)
    if key is None:
        raise VaultLockedError(vault_id)
    nonce = blob[8:20]
    ct = blob[20:]
    try:
        return AESGCM(key).decrypt(nonce, ct, None)
    except InvalidTag as exc:
        raise VaultLockedError(vault_id, "Falha ao descriptografar áudio do cofre.") from exc
