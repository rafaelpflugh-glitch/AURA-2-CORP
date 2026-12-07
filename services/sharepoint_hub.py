"""SharePoint / Pasta Sincronizada — Hub organizado para celular → PC e equipe CPA."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from config import DATA_DIR, ensure_dirs

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".webm", ".aac", ".flac", ".opus", ".mp4"}
DOC_EXTS = {".pdf", ".xlsx", ".xlsm", ".csv", ".md", ".txt", ".json"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

CLIPS_FILE = DATA_DIR / "quick_clips.json"
CLIPS_DIR = DATA_DIR / "clips"

SUBFOLDERS = {
    "inbox": "01_Entrada_Celular",
    "processed": "01_Entrada_Celular/_Processados",
    "minutes": "02_Atas",
    "deliverables": "03_Entregaveis",
    "docs": "04_Documentos_Pauta",
}


def _safe_filename(text: str, max_len: int = 55) -> str:
    clean = re.sub(r"[^a-zA-Z0-9À-ÿ _-]", "", (text or "").strip())
    clean = re.sub(r"\s+", "_", clean)[:max_len]
    return clean or "reuniao"


def _human_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def _file_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in DOC_EXTS:
        return "document"
    return "other"


def ensure_sharepoint_structure(root_path: str) -> dict[str, Any]:
    root = Path(root_path).expanduser()
    root.mkdir(parents=True, exist_ok=True)

    created_dirs = {}
    for key, rel in SUBFOLDERS.items():
        p = root / rel
        p.mkdir(parents=True, exist_ok=True)
        created_dirs[key] = str(p)

    readme = root / "LEIA-ME_AURA.txt"
    if not readme.exists():
        readme.write_text(
            "AURA 2 CORP — Estrutura Organizada (SharePoint / OneDrive)\n"
            "==========================================================\n\n"
            "01_Entrada_Celular  -> Envie audios (.m4a/.mp3/.wav) ou documentos do celular para ca.\n"
            "                       Apos importar no AURA, eles vao automaticamente para _Processados.\n"
            "02_Atas             -> Atas Executivas organizadas automaticamente por Ano-Mes.\n"
            "03_Entregaveis      -> Fluxogramas (.svg/.md), Matriz RACI e Follow-ups salvos.\n"
            "04_Documentos_Pauta -> PDFs, planilhas e propostas prontos para anexar em 1 clique.\n",
            encoding="utf-8",
        )
    return {"root": str(root), "folders": created_dirs}


def scan_sharepoint(root_path: str) -> dict[str, Any]:
    cleaned = (root_path or "").strip()
    if not cleaned:
        return {
            "configured": False,
            "exists": False,
            "root": "",
            "inbox": [],
            "docs_library": [],
            "saved_minutes": [],
            "saved_deliverables": [],
        }

    root = Path(cleaned).expanduser()
    if not root.exists():
        return {
            "configured": True,
            "exists": False,
            "root": str(root),
            "inbox": [],
            "docs_library": [],
            "saved_minutes": [],
            "saved_deliverables": [],
        }

    def _entry(p: Path, rel_base: Path) -> dict[str, Any]:
        st = p.stat()
        return {
            "name": p.name,
            "rel_path": str(p.relative_to(rel_base)).replace("\\", "/"),
            "full_path": str(p),
            "kind": _file_kind(p),
            "ext": p.suffix.lower(),
            "size": _human_size(st.st_size),
            "modified": datetime.fromtimestamp(st.st_mtime).strftime("%d/%m/%Y %H:%M"),
            "_mtime": st.st_mtime,
        }

    # 1. Caixa de entrada (aceita tanto 01_Entrada_Celular quanto arquivos soltos na raiz!)
    inbox: list[dict[str, Any]] = []
    inbox_dir = root / SUBFOLDERS["inbox"]
    scan_dirs = [inbox_dir] if inbox_dir.exists() else []
    scan_dirs.append(root)
    seen_paths: set[str] = set()

    for d in scan_dirs:
        if not d.exists():
            continue
        for p in d.iterdir():
            if not p.is_file():
                continue
            if p.name.startswith(".") or p.name.upper().startswith("LEIA-ME"):
                continue
            key = str(p.resolve())
            if key in seen_paths:
                continue
            kind = _file_kind(p)
            if kind in {"audio", "document", "image"}:
                seen_paths.add(key)
                inbox.append(_entry(p, root))
    inbox.sort(key=lambda x: x["_mtime"], reverse=True)

    # 2. Biblioteca de Documentos (04_Documentos_Pauta)
    docs_library: list[dict[str, Any]] = []
    docs_dir = root / SUBFOLDERS["docs"]
    if docs_dir.exists():
        for p in docs_dir.rglob("*"):
            if p.is_file() and _file_kind(p) == "document":
                docs_library.append(_entry(p, root))
    docs_library.sort(key=lambda x: x["_mtime"], reverse=True)

    # 3. Atas salvas (02_Atas)
    saved_minutes: list[dict[str, Any]] = []
    min_dir = root / SUBFOLDERS["minutes"]
    if min_dir.exists():
        for p in min_dir.rglob("*.md"):
            if p.is_file():
                saved_minutes.append(_entry(p, root))
    saved_minutes.sort(key=lambda x: x["_mtime"], reverse=True)

    # 4. Entregáveis salvos (03_Entregaveis)
    saved_deliverables: list[dict[str, Any]] = []
    deliv_dir = root / SUBFOLDERS["deliverables"]
    if deliv_dir.exists():
        for p in deliv_dir.rglob("*"):
            if p.is_file() and not p.name.startswith("."):
                saved_deliverables.append(_entry(p, root))
    saved_deliverables.sort(key=lambda x: x["_mtime"], reverse=True)

    for lst in (inbox, docs_library, saved_minutes, saved_deliverables):
        for item in lst:
            item.pop("_mtime", None)

    return {
        "configured": True,
        "exists": True,
        "root": str(root),
        "structure_ready": inbox_dir.exists() and min_dir.exists(),
        "inbox": inbox[:40],
        "docs_library": docs_library[:40],
        "saved_minutes": saved_minutes[:40],
        "saved_deliverables": saved_deliverables[:40],
    }


def resolve_safe_file(root_path: str, rel_path: str) -> Path:
    root = Path(root_path).expanduser().resolve()
    target = (root / rel_path).resolve()
    if not str(target).startswith(str(root)):
        raise ValueError("Caminho inválido fora da pasta SharePoint.")
    if not target.is_file():
        raise FileNotFoundError("Arquivo não encontrado na pasta SharePoint.")
    return target


def move_to_processed(root_path: str, file_path: Path) -> Path:
    proc_dir = Path(root_path).expanduser() / SUBFOLDERS["processed"]
    proc_dir.mkdir(parents=True, exist_ok=True)
    dest = proc_dir / file_path.name
    if dest.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = proc_dir / f"{file_path.stem}_{stamp}{file_path.suffix}"
    shutil.move(str(file_path), str(dest))
    return dest


def save_minutes_to_sharepoint(root_path: str, meeting: dict[str, Any], vault_label: str = "") -> Path:
    ensure_sharepoint_structure(root_path)
    month_folder = datetime.now().strftime("%Y-%m")
    base_dir = Path(root_path).expanduser() / SUBFOLDERS["minutes"]
    if vault_label and vault_label.lower() not in {"geral", "geral cpa"}:
        target_dir = base_dir / _safe_filename(vault_label, 32) / month_folder
    else:
        target_dir = base_dir / month_folder
    target_dir.mkdir(parents=True, exist_ok=True)

    date_str = datetime.now().strftime("%Y-%m-%d_%H%M")
    title = _safe_filename(meeting.get("title", "reuniao"))
    filepath = target_dir / f"ATA_{date_str}_{title}.md"

    md = ((meeting.get("final_minutes") or {}).get("markdown") or "").strip()
    if not md:
        raise ValueError("Gere a Ata Final antes de salvar no SharePoint.")
    filepath.write_text(md, encoding="utf-8")
    return filepath


def save_deliverable_to_sharepoint(
    root_path: str,
    meeting: dict[str, Any],
    kind: str,
    svg_content: str = "",
) -> list[Path]:
    ensure_sharepoint_structure(root_path)
    target_dir = Path(root_path).expanduser() / SUBFOLDERS["deliverables"]
    target_dir.mkdir(parents=True, exist_ok=True)

    deliverable = (meeting.get("deliverables") or {}).get(kind)
    if not deliverable:
        raise ValueError("Entregável ainda não foi gerado.")

    date_str = datetime.now().strftime("%Y-%m-%d_%H%M")
    title = _safe_filename(meeting.get("title", "reuniao"))
    kind_tag = {"flowchart": "FLUXOGRAMA", "raci": "MATRIZ_RACI", "followup": "FOLLOWUP"}.get(kind, kind.upper())
    saved: list[Path] = []

    if kind == "flowchart":
        md_lines = [
            f"# {deliverable.get('title') or 'Fluxograma de Processo'}",
            "",
            deliverable.get("summary") or "",
            "",
            "```mermaid",
            deliverable.get("mermaid_code") or "",
            "```",
            "",
        ]
        if deliverable.get("bottlenecks"):
            md_lines.append("## Gargalos Identificados")
            md_lines.extend(f"- {b}" for b in deliverable["bottlenecks"])
            md_lines.append("")
        if deliverable.get("improvements"):
            md_lines.append("## Melhorias Sugeridas")
            md_lines.extend(f"- {i}" for i in deliverable["improvements"])
            md_lines.append("")
        md_path = target_dir / f"{date_str}_{kind_tag}_{title}.md"
        md_path.write_text("\n".join(md_lines), encoding="utf-8")
        saved.append(md_path)

        if svg_content.strip().startswith("<svg"):
            svg_path = target_dir / f"{date_str}_{kind_tag}_{title}.svg"
            svg_path.write_text(svg_content, encoding="utf-8")
            saved.append(svg_path)
    else:
        md_path = target_dir / f"{date_str}_{kind_tag}_{title}.md"
        md_path.write_text(deliverable.get("markdown") or "", encoding="utf-8")
        saved.append(md_path)

    return saved


IS_WINDOWS = os.name == "nt"


def pick_windows_folder(initial_dir: str = "") -> str:
    """Abre o seletor nativo de pastas do Windows para escolher a pasta do SharePoint/OneDrive."""
    if not IS_WINDOWS:
        raise RuntimeError("Seletor de pasta local disponível apenas rodando no PC Windows. Em servidor/nuvem, digite o caminho montado.")
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$f.Description = 'Selecione a pasta sincronizada do SharePoint / OneDrive para o AURA 2 CORP'; "
        "$f.ShowNewFolderButton = $true; "
    )
    if initial_dir and Path(initial_dir).exists():
        safe_init = initial_dir.replace("'", "''")
        script += f"$f.SelectedPath = '{safe_init}'; "
    script += "if ($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $f.SelectedPath }"

    proc = subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-Command", script],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return (proc.stdout or "").strip()


def open_in_explorer(target_path: str) -> None:
    if not IS_WINDOWS:
        raise RuntimeError("Abrir no Windows Explorer está disponível apenas rodando localmente no PC Windows.")
    p = Path(target_path).expanduser()
    if not p.exists():
        raise FileNotFoundError("Pasta ou arquivo não encontrado.")
    os.startfile(str(p))  # type: ignore[attr-defined]


# ─── Ponte Rápida Celular ↔ PC (Texto & Imagem direto pro Ctrl + V) ──────────

def copy_text_to_windows_clipboard(text: str) -> None:
    """Coloca texto UTF-8 diretamente na Área de Transferência (Ctrl+V) do Windows."""
    if not IS_WINDOWS:
        raise RuntimeError("Ctrl+V automático no host requer execução local no PC Windows. Use o botão Copiar no navegador.")
    script = (
        "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; "
        "$t = [Console]::In.ReadToEnd(); "
        "Add-Type -AssemblyName System.Windows.Forms; "
        "[System.Windows.Forms.Clipboard]::SetText($t)"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-Command", script],
        input=text.encode("utf-8"),
        capture_output=True,
        timeout=15,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="ignore") or "Falha ao copiar texto para o Ctrl+V.")


def copy_image_to_windows_clipboard(image_path: Path) -> None:
    """Coloca uma imagem diretamente na Área de Transferência (Ctrl+V) do Windows."""
    if not IS_WINDOWS:
        raise RuntimeError("Ctrl+V automático de imagem no host requer execução local no PC Windows. Abra a imagem e copie pelo navegador.")
    safe_path = str(image_path.resolve()).replace("'", "''")
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "Add-Type -AssemblyName System.Drawing; "
        f"$fs = [System.IO.File]::OpenRead('{safe_path}'); "
        "$img = [System.Drawing.Image]::FromStream($fs); "
        "$bmp = New-Object System.Drawing.Bitmap($img); "
        "$img.Dispose(); $fs.Dispose(); "
        "[System.Windows.Forms.Clipboard]::SetImage($bmp); "
        "$bmp.Dispose()"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-Command", script],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr or "Falha ao copiar imagem para o Ctrl+V.")


def _load_clips() -> list[dict[str, Any]]:
    ensure_dirs()
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    if not CLIPS_FILE.exists():
        return []
    try:
        data = json.loads(CLIPS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_clips(items: list[dict[str, Any]]) -> None:
    ensure_dirs()
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    CLIPS_FILE.write_text(json.dumps(items[:30], indent=2, ensure_ascii=False), encoding="utf-8")


def list_quick_clips() -> list[dict[str, Any]]:
    return _load_clips()


def add_text_clip(text: str, *, auto_copy: bool = True) -> dict[str, Any]:
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("Texto vazio.")
    copied = False
    if auto_copy and IS_WINDOWS:
        copy_text_to_windows_clipboard(cleaned)
        copied = True
    clip = {
        "id": f"clip_{uuid.uuid4().hex[:8]}",
        "kind": "text",
        "text": cleaned,
        "copied_to_pc": copied,
        "created_at": datetime.now().strftime("%d/%m %H:%M"),
    }
    items = _load_clips()
    items.insert(0, clip)
    _save_clips(items)
    return clip


def add_image_clip(filename: str, content: bytes, *, auto_copy: bool = True, mirror_sp_root: str = "") -> dict[str, Any]:
    ensure_dirs()
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(filename or "foto.png").suffix.lower()
    if ext not in IMAGE_EXTS:
        ext = ".png"
    clip_id = f"clip_{uuid.uuid4().hex[:8]}"
    stored_name = f"{clip_id}{ext}"
    stored_path = CLIPS_DIR / stored_name
    stored_path.write_bytes(content)

    # Espelha opcionalmente em 01_Entrada_Celular se SharePoint estiver configurado
    if mirror_sp_root and Path(mirror_sp_root).exists():
        try:
            inbox = Path(mirror_sp_root) / SUBFOLDERS["inbox"]
            inbox.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            (inbox / f"IMG_{stamp}_{_safe_filename(Path(filename).stem, 30)}{ext}").write_bytes(content)
        except Exception:
            pass

    copied = False
    if auto_copy and IS_WINDOWS:
        copy_image_to_windows_clipboard(stored_path)
        copied = True

    clip = {
        "id": clip_id,
        "kind": "image",
        "filename": filename or stored_name,
        "stored_name": stored_name,
        "size": _human_size(len(content)),
        "copied_to_pc": copied,
        "created_at": datetime.now().strftime("%d/%m %H:%M"),
    }
    items = _load_clips()
    items.insert(0, clip)
    _save_clips(items)
    return clip


def get_clip_by_id(clip_id: str) -> dict[str, Any] | None:
    for c in _load_clips():
        if c.get("id") == clip_id:
            return c
    return None


def copy_clip_to_clipboard(clip_id: str) -> dict[str, Any]:
    clip = get_clip_by_id(clip_id)
    if not clip:
        raise FileNotFoundError("Item não encontrado.")
    if clip["kind"] == "text":
        copy_text_to_windows_clipboard(clip["text"])
    else:
        img_path = CLIPS_DIR / clip["stored_name"]
        if not img_path.exists():
            raise FileNotFoundError("Imagem não encontrada.")
        copy_image_to_windows_clipboard(img_path)
    return clip


def delete_quick_clip(clip_id: str) -> bool:
    items = _load_clips()
    removed = [c for c in items if c.get("id") == clip_id]
    if not removed:
        return False
    for c in removed:
        if c.get("kind") == "image" and c.get("stored_name"):
            p = CLIPS_DIR / c["stored_name"]
            if p.exists():
                try:
                    p.unlink()
                except Exception:
                    pass
    _save_clips([c for c in items if c.get("id") != clip_id])
    return True
