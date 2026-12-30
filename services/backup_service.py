"""Backup e restauração portável (.zip) sem nunca exportar chaves de API ou segredos de sessão."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from config import AUDIO_DIR, DATA_DIR, MEETINGS_DIR, ensure_dirs
from services.knowledge_base import KNOWLEDGE_DIR
from services.pops import POPS_DIR
from services.vaults import lock_all_vaults

# Arquivos seguros para backup (NUNCA inclui config.json, .session_secret ou certs/)
_SINGLE_FILES = [
    "vaults.json",
    "agenda.json",
    "radar_done.json",
    "aura_home_chat.json",
    "memory.json",
]

_DIR_PREFIXES = [
    ("meetings", MEETINGS_DIR),
    ("audio", AUDIO_DIR),
    ("knowledge", KNOWLEDGE_DIR),
    ("pops", POPS_DIR),
]


def export_safe_backup_zip() -> tuple[bytes, str]:
    """Gera um .zip portável mantendo reuniões criptografadas AES-256 cifradas e excluindo chaves de API."""
    ensure_dirs()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname in _SINGLE_FILES:
            p = DATA_DIR / fname
            if p.is_file():
                zf.write(p, arcname=fname)

        for prefix, folder in _DIR_PREFIXES:
            if not folder.exists():
                continue
            for p in folder.rglob("*"):
                if p.is_file() and not p.name.startswith("."):
                    rel = p.relative_to(folder).as_posix()
                    zf.write(p, arcname=f"{prefix}/{rel}")

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    return buf.getvalue(), f"AURA2CORP_Backup_{stamp}.zip"


def import_safe_backup_zip(raw_zip: bytes) -> dict[str, Any]:
    """Restaura um backup .zip validando todos os caminhos contra path traversal e ignorando arquivos sensíveis."""
    ensure_dirs()
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    allowed_roots = {"meetings", "audio", "knowledge", "pops"}
    restored = 0

    with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            clean_name = info.filename.replace("\\", "/").lstrip("/")
            if ".." in clean_name or clean_name.startswith("/"):
                continue

            parts = clean_name.split("/")
            if len(parts) == 1 and parts[0] in _SINGLE_FILES:
                dest = (DATA_DIR / parts[0]).resolve()
            elif len(parts) >= 2 and parts[0] in allowed_roots:
                dest = (DATA_DIR / clean_name).resolve()
            else:
                continue

            if not str(dest).startswith(str(DATA_DIR.resolve())):
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(info))
            restored += 1

    # Tranca cofres após restauração para garantir integridade da chave em RAM
    lock_all_vaults()
    return {"restored_files": restored}
