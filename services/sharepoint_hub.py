"""SharePoint / Pasta Sincronizada — Hub organizado para celular → PC e equipe CPA."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".webm", ".aac", ".flac", ".opus", ".mp4"}
DOC_EXTS = {".pdf", ".xlsx", ".xlsm", ".csv", ".md", ".txt", ".json"}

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
            if kind in {"audio", "document"}:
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


def save_minutes_to_sharepoint(root_path: str, meeting: dict[str, Any]) -> Path:
    ensure_sharepoint_structure(root_path)
    month_folder = datetime.now().strftime("%Y-%m")
    target_dir = Path(root_path).expanduser() / SUBFOLDERS["minutes"] / month_folder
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


def pick_windows_folder(initial_dir: str = "") -> str:
    """Abre o seletor nativo de pastas do Windows para escolher a pasta do SharePoint/OneDrive."""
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
    p = Path(target_path).expanduser()
    if not p.exists():
        raise FileNotFoundError("Pasta ou arquivo não encontrado.")
    os.startfile(str(p))  # type: ignore[attr-defined]
