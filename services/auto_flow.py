"""Motor de Fluxo Automático (Zero-Touch) para 01_Entrada_Celular.

Observa silenciosamente a pasta de entrada sincronizada (SharePoint / OneDrive / Servidor)
e roteia cada arquivo automaticamente sem gestão manual de pastas:
- Imagem (.png/.jpg/.webp) -> joga direto pro Ctrl+V do PC + arquiva em _Processados/Imagens/AAAA-MM
- Texto curto (.txt < 2000 chars) -> joga direto pro Ctrl+V do PC + arquiva em _Processados/Textos/AAAA-MM
- Documento (.pdf/.xlsx/.csv/.md/.txt longo) -> move para 04_Documentos_Pauta
- Áudio (.m4a/.mp3/.wav/.ogg/.webm) -> cria reunião, transcreve, gera Ata em 02_Atas/AAAA-MM e arquiva em _Processados/Audios/AAAA-MM
"""

from __future__ import annotations

import asyncio
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from config import load_config
from providers.gemini_provider import GeminiProvider
from services.copilot_engine import analyze_live_meeting, generate_final_minutes
from services.sharepoint_hub import (
    AUDIO_EXTS,
    DOC_EXTS,
    IMAGE_EXTS,
    SUBFOLDERS,
    add_image_clip,
    add_text_clip,
    save_minutes_to_sharepoint,
)
from storage import create_meeting, load_meeting, save_meeting, save_meeting_audio

# Log em memória dos últimos eventos automáticos (exibido discretamente na aba SharePoint)
AUTO_FLOW_EVENTS: list[dict[str, Any]] = []
_IN_PROGRESS: set[str] = set()
_SIZE_SEEN: dict[str, tuple[int, float]] = {}


def _record_event(filename: str, kind: str, summary: str, ok: bool = True) -> None:
    AUTO_FLOW_EVENTS.insert(
        0,
        {
            "id": uuid.uuid4().hex[:8],
            "time": datetime.now().strftime("%H:%M:%S"),
            "filename": filename,
            "kind": kind,
            "summary": summary,
            "ok": ok,
        },
    )
    del AUTO_FLOW_EVENTS[25:]


def get_auto_flow_events() -> list[dict[str, Any]]:
    return list(AUTO_FLOW_EVENTS)


def _archive_file(root: Path, src: Path, category: str) -> Path:
    month = datetime.now().strftime("%Y-%m")
    dest_dir = root / SUBFOLDERS["processed"] / category / month
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    if dest.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = dest_dir / f"{src.stem}_{stamp}{src.suffix}"
    shutil.move(str(src), str(dest))
    return dest


def _parse_lines(raw_text: str) -> list[tuple[str, str]]:
    parsed: list[tuple[str, str]] = []
    for line in (ln.strip() for ln in raw_text.splitlines() if ln.strip()):
        m = re.match(r"^\[?([A-Za-zÀ-ÿ0-9 _.-]{2,30})\]?\s*:\s*(.+)$", line)
        if m:
            parsed.append((m.group(1), m.group(2)))
        else:
            parsed.append(("Sala", line))
    return parsed


def _is_file_stable(p: Path) -> bool:
    """Garante que o OneDrive/SharePoint terminou de gravar o arquivo antes de processá-lo."""
    try:
        st = p.stat()
    except OSError:
        return False
    if st.st_size <= 0:
        return False
    key = str(p.resolve())
    prev = _SIZE_SEEN.get(key)
    now = datetime.now().timestamp()
    if prev is None:
        _SIZE_SEEN[key] = (st.st_size, now)
        return False
    if prev[0] != st.st_size:
        _SIZE_SEEN[key] = (st.st_size, now)
        return False
    # Estável por pelo menos 2 segundos com o mesmo tamanho
    return (now - prev[1]) >= 2.0


async def process_single_inbox_file(root: Path, file_path: Path) -> bool:
    """Processa 1 arquivo da 01_Entrada_Celular segundo seu fluxo automático."""
    key = str(file_path.resolve())
    if key in _IN_PROGRESS or not file_path.is_file():
        return False
    if file_path.name.startswith(".") or file_path.name.upper().startswith("LEIA-ME"):
        return False

    ext = file_path.suffix.lower()
    if ext not in (IMAGE_EXTS | DOC_EXTS | AUDIO_EXTS):
        return False

    _IN_PROGRESS.add(key)
    cfg = load_config()
    try:
        # 1. IMAGEM -> direto pro Ctrl+V do PC + arquiva em _Processados/Imagens/AAAA-MM
        if ext in IMAGE_EXTS:
            content = file_path.read_bytes()
            await asyncio.to_thread(
                add_image_clip,
                file_path.name,
                content,
                auto_copy=True,
                mirror_sp_root="",  # já veio da entrada!
            )
            dest = _archive_file(root, file_path, "Imagens")
            _record_event(file_path.name, "image", f"Enviada pro Ctrl+V e arquivada em {dest.parent.name}")
            return True

        # 2. TEXTO CURTO (.txt) -> direto pro Ctrl+V do PC; DOCUMENTO -> 04_Documentos_Pauta
        if ext in DOC_EXTS:
            raw_bytes = file_path.read_bytes()
            if ext == ".txt" and len(raw_bytes) <= 4000:
                text = raw_bytes.decode("utf-8", errors="ignore").strip()
                if text and len(text) <= 2000:
                    await asyncio.to_thread(add_text_clip, text, auto_copy=True)
                    dest = _archive_file(root, file_path, "Textos")
                    _record_event(file_path.name, "text", f"Texto enviado pro Ctrl+V e arquivado em {dest.parent.name}")
                    return True

            docs_dir = root / SUBFOLDERS["docs"]
            docs_dir.mkdir(parents=True, exist_ok=True)
            dest = docs_dir / file_path.name
            if dest.exists():
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                dest = docs_dir / f"{file_path.stem}_{stamp}{file_path.suffix}"
            shutil.move(str(file_path), str(dest))
            _record_event(file_path.name, "document", "Organizado automaticamente em 04_Documentos_Pauta")
            return True

        # 3. ÁUDIO -> cria reunião, transcreve, gera Ata em 02_Atas/AAAA-MM e arquiva áudio
        if ext in AUDIO_EXTS:
            if not cfg.gemini_api_key:
                _record_event(file_path.name, "audio", "Aguardando Gemini API Key para transcrever automaticamente", ok=False)
                return False

            title = file_path.stem.replace("_", " ").replace("-", " ").strip() or "Reunião (Celular)"
            meeting = create_meeting(title=title, mode="presencial", lens=cfg.default_lens)
            saved_audio = save_meeting_audio(meeting, file_path.read_bytes(), ext=ext)

            gemini = GeminiProvider(
                api_key=cfg.gemini_api_key,
                live_model=cfg.gemini_live_model,
                deep_model=cfg.gemini_deep_model,
                transcribe_model=cfg.gemini_transcribe_model,
            )
            raw_text = await gemini.transcribe_audio_file(str(saved_audio), mime_type=f"audio/{ext.lstrip('.')}")
            now_hms = datetime.now().strftime("%H:%M:%S")
            for speaker, text in _parse_lines(raw_text):
                meeting["transcript"].append(
                    {"id": uuid.uuid4().hex[:8], "time": now_hms, "speaker": speaker, "text": text, "source": "auto_flow"}
                )
            save_meeting(meeting)

            # Gera análise + Ata e salva automaticamente em 02_Atas/AAAA-MM
            try:
                meeting["live_analysis"] = await analyze_live_meeting(meeting, cfg)
                meeting["final_minutes"] = await generate_final_minutes(meeting, cfg)
                save_meeting(meeting)
                if cfg.sharepoint_auto_save:
                    save_minutes_to_sharepoint(str(root), meeting)
            except Exception:
                pass

            _archive_file(root, file_path, "Audios")
            _record_event(file_path.name, "audio", f"Reunião '{meeting['title']}' transcrita e Ata salva em 02_Atas")
            return True

    except Exception as exc:
        _record_event(file_path.name, "error", f"Erro no fluxo automático: {exc}", ok=False)
    finally:
        _IN_PROGRESS.discard(key)
        _SIZE_SEEN.pop(key, None)
    return False


async def scan_inbox_once(*, ignore_stability: bool = False) -> int:
    """Executa 1 varredura completa da pasta 01_Entrada_Celular."""
    cfg = load_config()
    if not cfg.sharepoint_folder or not cfg.sharepoint_auto_flow:
        return 0
    root = Path(cfg.sharepoint_folder).expanduser()
    inbox = root / SUBFOLDERS["inbox"]
    if not inbox.exists():
        return 0

    processed = 0
    for item in sorted(inbox.iterdir()):
        if not item.is_file():
            continue
        if item.name.startswith(".") or item.name.upper().startswith("LEIA-ME"):
            continue
        if ignore_stability or _is_file_stable(item):
            if await process_single_inbox_file(root, item):
                processed += 1
    return processed


async def run_auto_flow_watcher(stop_event: asyncio.Event) -> None:
    """Loop contínuo leve em segundo plano (verifica a cada 4 segundos)."""
    while not stop_event.is_set():
        try:
            await scan_inbox_once(ignore_stability=False)
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=4.0)
        except asyncio.TimeoutError:
            continue
