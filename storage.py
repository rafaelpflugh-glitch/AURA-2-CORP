"""Armazenamento local das reuniões (JSON), áudio gravado e exportação (Markdown)."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from config import AUDIO_DIR, DATA_DIR, EXPORTS_DIR, MEETINGS_DIR, ensure_dirs
from services.vaults import (
    DEFAULT_VAULT_ID,
    VaultLockedError,
    decrypt_bytes_for_vault,
    decrypt_json_payload,
    encrypt_bytes_for_vault,
    encrypt_json_payload,
    get_vault,
    is_vault_encrypted,
    is_vault_unlocked,
)

AGENDA_FILE = DATA_DIR / "agenda.json"


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def create_meeting(
    title: str,
    mode: str = "presencial",
    participants: str = "",
    lens: str = "solucoes_digitais",
    local_only: bool = False,
    vault_id: str = DEFAULT_VAULT_ID,
) -> dict[str, Any]:
    ensure_dirs()
    vid = (vault_id or DEFAULT_VAULT_ID).strip() or DEFAULT_VAULT_ID
    vault = get_vault(vid)
    if not vault:
        vid = DEFAULT_VAULT_ID
    elif vault["locked"]:
        raise VaultLockedError(vid)

    meeting_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    meeting = {
        "id": meeting_id,
        "vault_id": vid,
        "title": title.strip() or f"Reunião {datetime.now().strftime('%d/%m/%Y %H:%M')}",
        "mode": mode,
        "participants": participants.strip(),
        "lens": lens or (vault["default_lens"] if vault else "solucoes_digitais"),
        "local_only": bool(local_only),
        "audio_file": None,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "transcript": [],
        "live_analysis": {
            "summary": "",
            "topics": [],
            "resolutions": [],
            "ideas": [],
            "possibilities": [],
            "suggested_questions": [],
            "risks_and_watchouts": [],
            "action_items": [],
            "updated_at": None,
            "redacted_count": 0,
        },
        "final_minutes": None,
        "attachments": [],
        "deliverables": {},
        "chat_history": [],
    }
    save_meeting(meeting)
    return meeting


def _safe_id(meeting_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "", meeting_id)


def _meeting_path(meeting_id: str) -> Path:
    return MEETINGS_DIR / f"{_safe_id(meeting_id)}.json"


def save_meeting(meeting: dict[str, Any]) -> dict[str, Any]:
    ensure_dirs()
    meeting.setdefault("vault_id", DEFAULT_VAULT_ID)
    meeting["updated_at"] = now_iso()
    vid = meeting["vault_id"] or DEFAULT_VAULT_ID
    to_write = encrypt_json_payload(vid, meeting["id"], meeting)
    path = _meeting_path(meeting["id"])
    path.write_text(json.dumps(to_write, indent=2, ensure_ascii=False), encoding="utf-8")
    return meeting


def load_meeting(meeting_id: str) -> dict[str, Any] | None:
    path = _meeting_path(meeting_id)
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    data = decrypt_json_payload(raw)
    # Retrocompatibilidade com reuniões criadas antes das novas propriedades
    data.setdefault("vault_id", DEFAULT_VAULT_ID)
    data.setdefault("lens", "solucoes_digitais")
    data.setdefault("local_only", False)
    data.setdefault("audio_file", None)
    data.setdefault("attachments", [])
    data.setdefault("deliverables", {})
    if isinstance(data.get("live_analysis"), dict):
        data["live_analysis"].setdefault("resolutions", [])
        data["live_analysis"].setdefault("memory_followups", [])
    return data


def count_meetings_by_vault() -> dict[str, int]:
    """Conta quantas reuniões existem em cada cofre (funciona mesmo para cofres trancados)."""
    ensure_dirs()
    counts: dict[str, int] = {}
    for path in MEETINGS_DIR.glob("*.json"):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            vid = raw.get("vault_id") or DEFAULT_VAULT_ID
            counts[vid] = counts.get(vid, 0) + 1
        except Exception:
            continue
    return counts


def list_meetings(vault_id: str | None = None) -> list[dict[str, Any]]:
    ensure_dirs()
    target_vid = (vault_id or "").strip() or None
    if target_vid and not is_vault_unlocked(target_vid):
        raise VaultLockedError(target_vid)

    items = []
    for path in sorted(MEETINGS_DIR.glob("*.json"), reverse=True):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            item_vid = raw.get("vault_id") or DEFAULT_VAULT_ID
            if target_vid and item_vid != target_vid:
                continue
            if raw.get("encrypted") and not is_vault_unlocked(item_vid):
                continue
            data = decrypt_json_payload(raw)
            items.append(
                {
                    "id": data.get("id", path.stem),
                    "vault_id": item_vid,
                    "encrypted": bool(raw.get("encrypted")) or is_vault_encrypted(item_vid),
                    "title": data.get("title", path.stem),
                    "participants": ", ".join(
                        sorted({data.get("participants") or "", *(s.get("speaker") or "" for s in data.get("transcript", []))} - {""})
                    ),
                    "mode": data.get("mode", "presencial"),
                    "lens": data.get("lens", "solucoes_digitais"),
                    "local_only": bool(data.get("local_only", False)),
                    "has_audio": bool(data.get("audio_file")),
                    "created_at": data.get("created_at", ""),
                    "updated_at": data.get("updated_at", ""),
                    "segments_count": len(data.get("transcript", [])),
                    "has_minutes": bool((data.get("final_minutes") or {}).get("markdown")),
                }
            )
        except VaultLockedError:
            continue
        except Exception:
            continue
    return items


def reencrypt_vault_meetings(vault_id: str) -> int:
    """Regrava todas as reuniões e áudios de um cofre usando a criptografia AES-256-GCM ativa."""
    ensure_dirs()
    updated = 0
    for path in MEETINGS_DIR.glob("*.json"):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if (raw.get("vault_id") or DEFAULT_VAULT_ID) != vault_id:
            continue
        meeting = decrypt_json_payload(raw)
        meeting["vault_id"] = vault_id
        save_meeting(meeting)
        audio_name = meeting.get("audio_file")
        if audio_name:
            audio_path = AUDIO_DIR / audio_name
            if audio_path.exists():
                blob = audio_path.read_bytes()
                if not blob.startswith(b"AURAENC1"):
                    audio_path.write_bytes(encrypt_bytes_for_vault(vault_id, blob))
        updated += 1
    return updated


def move_meeting_to_vault(meeting: dict[str, Any], target_vault_id: str) -> dict[str, Any]:
    """Move uma reunião entre cofres destrancados, criptografando ou descriptografando em disco."""
    target_vid = (target_vault_id or DEFAULT_VAULT_ID).strip() or DEFAULT_VAULT_ID
    vault = get_vault(target_vid)
    if not vault:
        raise ValueError("Cofre de destino não encontrado.")
    if vault["locked"]:
        raise VaultLockedError(target_vid)

    old_vid = meeting.get("vault_id") or DEFAULT_VAULT_ID
    if old_vid == target_vid:
        return meeting

    # Converte áudio em disco se existir
    audio_name = meeting.get("audio_file")
    if audio_name:
        audio_path = AUDIO_DIR / audio_name
        if audio_path.exists():
            plain_audio = decrypt_bytes_for_vault(old_vid, audio_path.read_bytes())
            audio_path.write_bytes(encrypt_bytes_for_vault(target_vid, plain_audio))

    meeting["vault_id"] = target_vid
    return save_meeting(meeting)


def get_meeting_disk_preview(meeting_id: str) -> dict[str, Any]:
    """Mostra os primeiros bytes/estrutura do arquivo salvo em disco (útil para auditoria de criptografia)."""
    path = _meeting_path(meeting_id)
    if not path.exists():
        raise FileNotFoundError("Reunião não encontrada em disco.")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("encrypted"):
        ct = str(raw.get("ciphertext") or "")
        return {
            "encrypted": True,
            "alg": raw.get("alg", "AES-256-GCM"),
            "vault_id": raw.get("vault_id", DEFAULT_VAULT_ID),
            "filename": path.name,
            "nonce_preview": raw.get("nonce", ""),
            "ciphertext_preview": (ct[:120] + "…") if len(ct) > 120 else ct,
            "bytes_on_disk": path.stat().st_size,
        }
    return {
        "encrypted": False,
        "alg": None,
        "vault_id": raw.get("vault_id", DEFAULT_VAULT_ID),
        "filename": path.name,
        "bytes_on_disk": path.stat().st_size,
    }


def delete_meeting(meeting_id: str) -> bool:
    meeting = load_meeting(meeting_id)
    if meeting and meeting.get("audio_file"):
        audio_path = AUDIO_DIR / meeting["audio_file"]
        if audio_path.exists():
            try:
                audio_path.unlink()
            except Exception:
                pass
    path = _meeting_path(meeting_id)
    if path.exists():
        path.unlink()
        return True
    return False


def save_meeting_audio(meeting: dict[str, Any], content: bytes, ext: str = ".webm") -> Path:
    ensure_dirs()
    clean_ext = ext if ext.startswith(".") else f".{ext}"
    clean_ext = re.sub(r"[^a-zA-Z0-9.]", "", clean_ext)[:8] or ".webm"
    filename = f"{_safe_id(meeting['id'])}{clean_ext}"
    filepath = AUDIO_DIR / filename
    vid = meeting.get("vault_id") or DEFAULT_VAULT_ID
    filepath.write_bytes(encrypt_bytes_for_vault(vid, content))
    meeting["audio_file"] = filename
    save_meeting(meeting)
    return filepath


def get_meeting_audio_path(meeting: dict[str, Any]) -> Path | None:
    fname = meeting.get("audio_file")
    if not fname:
        return None
    path = AUDIO_DIR / fname
    return path if path.exists() else None


def read_meeting_audio_bytes(meeting: dict[str, Any]) -> bytes | None:
    path = get_meeting_audio_path(meeting)
    if not path:
        return None
    vid = meeting.get("vault_id") or DEFAULT_VAULT_ID
    return decrypt_bytes_for_vault(vid, path.read_bytes())


def rename_speaker_in_meeting(meeting: dict[str, Any], old_name: str, new_name: str) -> int:
    old_clean = old_name.strip()
    new_clean = new_name.strip()
    if not old_clean or not new_clean or old_clean == new_clean:
        return 0

    changed = 0
    for seg in meeting.get("transcript", []):
        if (seg.get("speaker") or "").strip().lower() == old_clean.lower():
            seg["speaker"] = new_clean
            changed += 1

    # Atualiza referências em análises e ata
    for block_key in ("live_analysis", "final_minutes"):
        block = meeting.get(block_key)
        if not isinstance(block, dict):
            continue
        for list_key in ("resolutions", "ideas", "action_items"):
            for item in block.get(list_key) or []:
                if not isinstance(item, dict):
                    continue
                for field in ("owner", "author"):
                    if (item.get(field) or "").strip().lower() == old_clean.lower():
                        item[field] = new_clean
        if block_key == "final_minutes" and isinstance(block.get("markdown"), str):
            block["markdown"] = re.sub(
                rf"\b{re.escape(old_clean)}\b", new_clean, block["markdown"], flags=re.IGNORECASE
            )

    if changed > 0:
        save_meeting(meeting)
    return changed


def delete_transcript_segment(meeting: dict[str, Any], seg_id: str) -> bool:
    transcript = meeting.get("transcript", [])
    before = len(transcript)
    meeting["transcript"] = [s for s in transcript if s.get("id") != seg_id]
    if len(meeting["transcript"]) < before:
        save_meeting(meeting)
        return True
    return False


def format_transcript_text(meeting: dict[str, Any]) -> str:
    lines = []
    for seg in meeting.get("transcript", []):
        t = seg.get("offset_mmss") or seg.get("time", "")
        spk = seg.get("speaker", "Participante")
        txt = seg.get("text", "").strip()
        if txt:
            lines.append(f"[{t}] {spk}: {txt}")
    return "\n".join(lines)


def add_meeting_attachment(meeting: dict[str, Any], filename: str, text: str) -> dict[str, Any]:
    att = {
        "id": f"att_{uuid.uuid4().hex[:8]}",
        "filename": filename.strip() or "documento.txt",
        "chars": len(text),
        "text": text,
        "added_at": now_iso(),
    }
    meeting.setdefault("attachments", []).append(att)
    save_meeting(meeting)
    return att


def delete_meeting_attachment(meeting: dict[str, Any], att_id: str) -> bool:
    atts = meeting.get("attachments", [])
    after = [a for a in atts if a.get("id") != att_id]
    if len(after) < len(atts):
        meeting["attachments"] = after
        save_meeting(meeting)
        return True
    return False


def format_attachments_text(meeting: dict[str, Any]) -> str:
    blocks = []
    for att in meeting.get("attachments") or []:
        txt = (att.get("text") or "").strip()
        if txt:
            blocks.append(f"=== DOCUMENTO ANEXADO: {att.get('filename', 'arquivo')} ===\n{txt}")
    return "\n\n".join(blocks)


def build_cross_meeting_memory(
    current_meeting_id: str,
    *,
    vault_id: str = DEFAULT_VAULT_ID,
    allow_local_only: bool = False,
    max_meetings: int = 6,
) -> str:
    """Resumo enxuto das reuniões anteriores ISOLADO ESTRITAMENTE ao mesmo Cofre."""
    ensure_dirs()
    target_vid = (vault_id or DEFAULT_VAULT_ID).strip() or DEFAULT_VAULT_ID
    if not is_vault_unlocked(target_vid):
        return ""

    entries: list[str] = []

    for path in sorted(MEETINGS_DIR.glob("*.json"), reverse=True):
        if len(entries) >= max_meetings:
            break
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if (raw.get("vault_id") or DEFAULT_VAULT_ID) != target_vid:
                continue
            data = decrypt_json_payload(raw)
        except Exception:
            continue

        if data.get("id") == current_meeting_id:
            continue
        if data.get("local_only") and not allow_local_only:
            continue

        minutes = data.get("final_minutes") or {}
        live = data.get("live_analysis") or {}
        summary = (minutes.get("executive_summary") or live.get("summary") or "").strip()
        resolutions = minutes.get("resolutions") or live.get("resolutions") or []
        actions = minutes.get("action_items") or live.get("action_items") or []

        if not summary and not resolutions and not actions:
            continue

        date_str = (data.get("created_at") or "")[:10]
        block_lines = [f"- Reunião \"{data.get('title', 'Sem título')}\" ({date_str}):"]
        if summary:
            block_lines.append(f"  Resumo: {summary[:280]}")
        pending_res = [r for r in resolutions if r.get("status") != "aprovada"]
        for r in pending_res[:4]:
            block_lines.append(
                f"  Pendência/Resolução [{r.get('status', 'pendente')}]: {r.get('title', '')} (Dono: {r.get('owner') or 'A definir'})"
            )
        for a in actions[:5]:
            block_lines.append(
                f"  Encaminhamento: {a.get('task', '')} (Responsável: {a.get('owner') or 'A definir'}, Prazo: {a.get('deadline') or 'A definir'})"
            )
        entries.append("\n".join(block_lines))

    return "\n".join(entries)


def export_minutes_markdown(meeting: dict[str, Any], export_folder: str | None = None) -> Path:
    target_dir = Path(export_folder) if export_folder else EXPORTS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    safe_title = re.sub(r"[^a-zA-Z0-9À-ÿ _-]", "", meeting.get("title", "reuniao")).strip()
    safe_title = re.sub(r"\s+", "_", safe_title)[:60] or "reuniao"
    date_prefix = datetime.now().strftime("%Y-%m-%d_%H%M")
    filename = f"ATA_{date_prefix}_{safe_title}.md"
    filepath = target_dir / filename

    minutes = meeting.get("final_minutes") or {}
    md_content = minutes.get("markdown", "").strip()

    if not md_content:
        md_content = f"# Ata — {meeting.get('title', 'Reunião')}\n\n"
        md_content += f"- **Data:** {meeting.get('created_at', '')}\n"
        if meeting.get("participants"):
            md_content += f"- **Participantes:** {meeting['participants']}\n"
        md_content += "\n## Transcrição\n\n" + (format_transcript_text(meeting) or "_Sem transcrição._")

    filepath.write_text(md_content, encoding="utf-8")
    return filepath


# ─── Agenda (Compromissos, Reuniões Agendadas & Prazos) ──────────────────────

def _load_agenda_raw() -> list[dict[str, Any]]:
    ensure_dirs()
    if not AGENDA_FILE.exists():
        return []
    try:
        data = json.loads(AGENDA_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_agenda_raw(items: list[dict[str, Any]]) -> None:
    ensure_dirs()
    AGENDA_FILE.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")


def list_agenda() -> list[dict[str, Any]]:
    items = _load_agenda_raw()
    return sorted(items, key=lambda x: (bool(x.get("done")), x.get("date") or "9999-99-99", x.get("time") or "23:59"))


def create_agenda_item(
    title: str,
    date: str,
    time: str = "",
    kind: str = "reuniao",  # reuniao | prazo | lembrete
    participants: str = "",
    notes: str = "",
    lens: str = "solucoes_digitais",
    meeting_id: str | None = None,
    discreet: bool = False,
    task_ref: str = "",
) -> dict[str, Any]:
    items = _load_agenda_raw()
    item = {
        "id": f"ag_{uuid.uuid4().hex[:8]}",
        "title": title.strip() or "Compromisso",
        "date": date.strip() or datetime.now().strftime("%Y-%m-%d"),
        "time": time.strip(),
        "kind": kind if kind in {"reuniao", "prazo", "lembrete"} else "reuniao",
        "participants": participants.strip(),
        "notes": notes.strip(),
        "lens": lens or "solucoes_digitais",
        "meeting_id": meeting_id,
        "discreet": bool(discreet),
        "done": False,
        "created_at": now_iso(),
    }
    if task_ref:
        item["task_ref"] = task_ref  # liga o item à tarefa da reunião para o Radar não contar em dobro
    items.append(item)
    _save_agenda_raw(items)
    return item


def get_agenda_item(item_id: str) -> dict[str, Any] | None:
    for item in _load_agenda_raw():
        if item.get("id") == item_id:
            return item
    return None


def update_agenda_item(item_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    items = _load_agenda_raw()
    for item in items:
        if item.get("id") == item_id:
            for key in ("title", "date", "time", "kind", "participants", "notes", "lens", "meeting_id", "discreet", "done"):
                if key in updates and updates[key] is not None:
                    item[key] = updates[key]
            _save_agenda_raw(items)
            return item
    return None


def delete_agenda_item(item_id: str) -> bool:
    items = _load_agenda_raw()
    after = [i for i in items if i.get("id") != item_id]
    if len(after) < len(items):
        _save_agenda_raw(after)
        return True
    return False
