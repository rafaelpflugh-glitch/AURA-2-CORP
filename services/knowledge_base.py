"""Cérebro CPA — Base de Conhecimento Privada (Manuais de Rede, POPs, Part Numbers & SharePoint com Citação)."""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import threading
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from config import DATA_DIR, AppConfig, ensure_dirs
from providers import get_provider
from services.privacy_shield import PrivacyShield
from services.sharepoint_hub import DOC_EXTS

KNOWLEDGE_DIR = DATA_DIR / "knowledge"
KNOWLEDGE_INDEX_FILE = DATA_DIR / "knowledge_index.json"

_INDEX_LOCK = threading.Lock()
_SYNC_STATE: dict[str, Any] = {
    "syncing": False,
    "phase": "idle",
    "cataloged": 0,
    "deep_indexed": 0,
    "current_file": "",
    "last_sync_at": "",
    "last_error": "",
}

# Pastas típicas de drivers/instaladores/lixo em redes técnicas que não contêm manuais legíveis
_SKIP_DIR_KEYWORDS = (
    "cygwin",
    "node_modules",
    ".git",
    "__pycache__",
    "80 driver",
    "drivers",
    "installer",
    "windows 7",
    "linux_lpi",
    "_processados",
    "$recycle.bin",
)

_STOPWORDS_PT = {
    "a", "o", "e", "de", "da", "do", "das", "dos", "em", "no", "na", "nos", "nas",
    "um", "uma", "uns", "umas", "para", "pra", "por", "com", "sem", "que", "qual",
    "quais", "como", "onde", "quando", "sobre", "entre", "ate", "mais", "menos",
    "muito", "isso", "esse", "essa", "este", "esta", "aqui", "ali", "ser", "esta",
    "tem", "ter", "seu", "sua", "seus", "suas", "nosso", "nossa", "pelo", "pela",
    "fala", "diz", "nos", "voce", "aura", "favor", "pode", "preciso", "manual",
}


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _tokenize(text: str) -> list[str]:
    cleaned = _norm(text)
    tokens = re.findall(r"[a-z0-9][a-z0-9._-]{1,}", cleaned)
    return [t for t in tokens if t not in _STOPWORDS_PT and len(t) >= 2]


def _should_skip_dir(dir_name: str) -> bool:
    low = (dir_name or "").strip().lower()
    if not low or low.startswith("."):
        return True
    return any(k in low for k in _SKIP_DIR_KEYWORDS)


def _extract_sections(path: Path, max_pdf_pages: int = 220) -> list[tuple[str, str]]:
    """Retorna lista de (localizacao, texto) com número da página ou nome da aba."""
    ext = path.suffix.lower()
    raw = path.read_bytes()

    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        out: list[tuple[str, str]] = []
        for idx, page in enumerate(reader.pages[:max_pdf_pages], start=1):
            try:
                txt = (page.extract_text() or "").strip()
            except Exception:
                txt = ""
            if txt:
                out.append((f"Página {idx}", txt))
        return out

    if ext in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        out = []
        try:
            for sheet in wb.sheetnames[:12]:
                ws = wb[sheet]
                rows_txt: list[str] = []
                for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if r_idx >= 500:
                        break
                    vals = [str(v).strip() for v in row if v is not None and str(v).strip()]
                    if vals:
                        rows_txt.append(" | ".join(vals))
                if rows_txt:
                    out.append((f"Aba '{sheet}'", "\n".join(rows_txt)))
        finally:
            wb.close()
        return out

    if ext == ".csv":
        decoded = raw.decode("utf-8", errors="ignore")
        reader = csv.reader(io.StringIO(decoded))
        lines = [" | ".join(c.strip() for c in row if c.strip()) for row in list(reader)[:600]]
        lines = [ln for ln in lines if ln]
        return [("Planilha CSV", "\n".join(lines))] if lines else []

    text = raw.decode("utf-8", errors="ignore").strip()
    return [("Documento", text)] if text else []


def _chunk_text(text: str, max_chars: int = 1300, overlap: int = 180) -> list[str]:
    cleaned = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(cleaned) <= max_chars:
        return [cleaned] if cleaned else []
    chunks: list[str] = []
    start = 0
    while start < len(cleaned):
        end = min(len(cleaned), start + max_chars)
        chunk = cleaned[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(cleaned):
            break
        start = max(start + 1, end - overlap)
    return chunks


def _load_index_cache() -> dict[str, Any]:
    ensure_dirs()
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    if KNOWLEDGE_INDEX_FILE.exists():
        try:
            data = json.loads(KNOWLEDGE_INDEX_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("files"), dict):
                return data
        except Exception:
            pass
    return {"updated_at": "", "doc_count": 0, "chunk_count": 0, "files": {}}


def _save_index_cache(files_map: dict[str, Any]) -> dict[str, Any]:
    ensure_dirs()
    total_chunks = sum(len(f.get("chunks") or []) for f in files_map.values())
    payload = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "doc_count": len(files_map),
        "chunk_count": total_chunks,
        "files": files_map,
    }
    KNOWLEDGE_INDEX_FILE.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return payload


def _walk_folder_docs(root: Path, origin: str, max_mb: int = 60, max_files: int = 1500) -> list[tuple[Path, str, str]]:
    """Percorre uma pasta local ou de rede pulando diretórios de drivers/instaladores."""
    results: list[tuple[Path, str, str]] = []
    if not root.exists():
        return results
    max_bytes = max_mb * 1024 * 1024

    for dirpath, dirnames, filenames in os.walk(str(root)):
        # Filtra subpastas irrelevantes in-place para acelerar muito em unidades de rede (W:\)
        dirnames[:] = [d for d in dirnames if not _should_skip_dir(d)]
        for fn in filenames:
            if len(results) >= max_files:
                return results
            if fn.startswith(".") or fn.startswith("~$") or fn.upper().startswith("LEIA-ME"):
                continue
            ext = Path(fn).suffix.lower()
            if ext not in DOC_EXTS:
                continue
            p = Path(dirpath) / fn
            try:
                if p.stat().st_size > max_bytes:
                    continue
            except OSError:
                continue
            try:
                rel_dir = str(p.parent.relative_to(root)).replace("\\", "/")
                if rel_dir == ".":
                    rel_dir = ""
            except Exception:
                rel_dir = ""
            results.append((p, origin, rel_dir))
    return results


def _deep_index_entry(entry: dict[str, Any]) -> bool:
    """Extrai os trechos de texto de 1 arquivo catalogado e atualiza o entry in-place."""
    path = Path(entry["path"])
    if not path.is_file():
        return False
    try:
        sections = _extract_sections(path)
    except Exception:
        entry["deep_indexed"] = True
        entry["chunks"] = []
        entry["chunk_count"] = 0
        return False

    chunks: list[dict[str, Any]] = []
    for loc, sec_text in sections:
        for part in _chunk_text(sec_text):
            chunks.append({"location": loc, "text": part})

    entry["chunks"] = chunks[:220]
    entry["chunk_count"] = len(entry["chunks"])
    entry["deep_indexed"] = True
    return bool(entry["chunks"])


def sync_local_fast(sharepoint_folder: str = "") -> dict[str, Any]:
    """Sincroniza apenas arquivos locais rápidos (data/knowledge + SharePoint local), preservando o cache de rede."""
    with _INDEX_LOCK:
        cache = _load_index_cache()
        files_map: dict[str, Any] = dict(cache.get("files") or {})

        # Mantém entradas de pastas de rede (origin == 'Rede Manuais') intactas no cache
        local_roots: list[tuple[Path, str]] = [(KNOWLEDGE_DIR, "Cérebro CPA")]
        sp_clean = (sharepoint_folder or "").strip()
        if sp_clean:
            sp_root = Path(sp_clean).expanduser()
            if sp_root.exists():
                local_roots.append((sp_root, "SharePoint"))
                parent = sp_root.parent
                if sp_root.name == "00_AURA_Reunioes" and parent.exists() and "SharePoint" in parent.name:
                    local_roots.append((parent, "CPA SharePoint"))

        seen_local: set[str] = set()
        dirty = False
        for root, label in local_roots:
            for p, origin, rel_dir in _walk_folder_docs(root, label, max_mb=20, max_files=250):
                key = str(p.resolve())
                if key in seen_local:
                    continue
                seen_local.add(key)
                try:
                    st = p.stat()
                except OSError:
                    continue
                mtime = round(st.st_mtime, 2)
                cached = files_map.get(key)
                if cached and cached.get("mtime") == mtime and cached.get("size") == st.st_size and cached.get("deep_indexed"):
                    continue
                entry = {
                    "name": p.name,
                    "folder": rel_dir,
                    "origin": origin,
                    "path": key,
                    "size": st.st_size,
                    "mtime": mtime,
                    "updated": datetime.fromtimestamp(st.st_mtime).strftime("%d/%m/%Y %H:%M"),
                    "deep_indexed": False,
                    "chunk_count": 0,
                    "chunks": [],
                }
                _deep_index_entry(entry)
                files_map[key] = entry
                dirty = True

        # Remove entradas locais que não existem mais
        for key in list(files_map.keys()):
            if files_map[key].get("origin") != "Rede Manuais" and key not in seen_local:
                files_map.pop(key, None)
                dirty = True

        if dirty or not KNOWLEDGE_INDEX_FILE.exists():
            return _save_index_cache(files_map)
        return cache


def start_background_sync(sharepoint_folder: str = "", knowledge_folders: list[str] | None = None) -> bool:
    """Inicia indexação em segundo plano (2 fases: catálogo rápido + leitura profunda incremental com checkpoints)."""
    if _SYNC_STATE.get("syncing"):
        return False

    folders = [f.strip() for f in (knowledge_folders or []) if f and f.strip()]

    def _worker() -> None:
        _SYNC_STATE.update({
            "syncing": True,
            "phase": "cataloging",
            "cataloged": 0,
            "deep_indexed": 0,
            "current_file": "Mapeando pastas de manuais…",
            "last_error": "",
        })
        try:
            sync_local_fast(sharepoint_folder)

            with _INDEX_LOCK:
                cache = _load_index_cache()
                files_map: dict[str, Any] = dict(cache.get("files") or {})

            # Fase 1: Catalogar arquivos das pastas de rede (rápido — permite busca por nome imediatamente!)
            discovered_keys: set[str] = set()
            to_deep_index: list[str] = []

            for folder_str in folders:
                root = Path(folder_str).expanduser()
                if not root.exists():
                    continue
                for p, origin, rel_dir in _walk_folder_docs(root, "Rede Manuais", max_mb=60, max_files=1500):
                    key = str(p.resolve())
                    discovered_keys.add(key)
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    mtime = round(st.st_mtime, 2)
                    cached = files_map.get(key)
                    if cached and cached.get("mtime") == mtime and cached.get("size") == st.st_size:
                        if not cached.get("deep_indexed"):
                            to_deep_index.append(key)
                    else:
                        files_map[key] = {
                            "name": p.name,
                            "folder": rel_dir,
                            "origin": origin,
                            "path": key,
                            "size": st.st_size,
                            "mtime": mtime,
                            "updated": datetime.fromtimestamp(st.st_mtime).strftime("%d/%m/%Y %H:%M"),
                            "deep_indexed": False,
                            "chunk_count": 0,
                            "chunks": [],
                        }
                        to_deep_index.append(key)
                    _SYNC_STATE["cataloged"] = len(discovered_keys)

            # Remove entradas de rede que não pertencem mais às pastas configuradas
            if folders:
                for key in list(files_map.keys()):
                    if files_map[key].get("origin") == "Rede Manuais" and key not in discovered_keys:
                        files_map.pop(key, None)

            with _INDEX_LOCK:
                _save_index_cache(files_map)

            # Fase 2: Leitura profunda incremental em background (salva checkpoint a cada 10 arquivos)
            _SYNC_STATE["phase"] = "extracting"
            done_now = 0
            for key in to_deep_index:
                entry = files_map.get(key)
                if not entry:
                    continue
                _SYNC_STATE["current_file"] = entry.get("name", "")
                _deep_index_entry(entry)
                done_now += 1
                _SYNC_STATE["deep_indexed"] = done_now
                if done_now % 10 == 0:
                    with _INDEX_LOCK:
                        _save_index_cache(files_map)

            with _INDEX_LOCK:
                _save_index_cache(files_map)
            _SYNC_STATE["last_sync_at"] = datetime.now().strftime("%d/%m %H:%M")
        except Exception as exc:
            _SYNC_STATE["last_error"] = str(exc)
        finally:
            _SYNC_STATE["syncing"] = False
            _SYNC_STATE["phase"] = "idle"
            _SYNC_STATE["current_file"] = ""

    threading.Thread(target=_worker, daemon=True).start()
    return True


def sync_knowledge_index(sharepoint_folder: str = "", knowledge_folders: list[str] | None = None) -> dict[str, Any]:
    """Compatibilidade: sincroniza rápido o que é local e dispara pastas de rede em background sem travar."""
    idx = sync_local_fast(sharepoint_folder)
    if knowledge_folders and not _SYNC_STATE.get("syncing"):
        # Se há pasta de rede configurada mas nenhum arquivo dela no índice ainda, inicia em background
        has_net = any(f.get("origin") == "Rede Manuais" for f in (idx.get("files") or {}).values())
        if not has_net:
            start_background_sync(sharepoint_folder, knowledge_folders)
    return idx


def list_knowledge_docs(sharepoint_folder: str = "", knowledge_folders: list[str] | None = None) -> dict[str, Any]:
    """Leitura instantânea (<10ms) do cache de documentos + status da indexação em segundo plano."""
    idx = sync_knowledge_index(sharepoint_folder, knowledge_folders)
    files_vals = list((idx.get("files") or {}).values())
    docs = [
        {
            "name": f["name"],
            "folder": f.get("folder", ""),
            "origin": f["origin"],
            "size_kb": round((f.get("size") or 0) / 1024, 1),
            "chunks": f.get("chunk_count", 0),
            "deep_indexed": bool(f.get("deep_indexed", True)),
            "updated": f.get("updated", ""),
            "can_delete": f.get("origin") == "Cérebro CPA",
        }
        for f in files_vals
    ]
    docs.sort(key=lambda d: (0 if d["can_delete"] else (1 if d["origin"] != "Rede Manuais" else 2), d["name"].lower()))
    return {
        "doc_count": len(docs),
        "deep_count": sum(1 for d in docs if d["deep_indexed"]),
        "chunk_count": idx.get("chunk_count", 0),
        "folders": list(knowledge_folders or []),
        "sync_status": dict(_SYNC_STATE),
        "docs": docs[:120],
    }


def save_knowledge_upload(filename: str, content: bytes) -> Path:
    ensure_dirs()
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    clean_name = re.sub(r"[^a-zA-Z0-9À-ÿ ._()-]", "_", (filename or "documento.txt").strip())
    if Path(clean_name).suffix.lower() not in DOC_EXTS:
        raise ValueError("Formato não suportado para o Cérebro CPA. Use PDF, Excel, CSV, Markdown ou TXT.")
    dest = KNOWLEDGE_DIR / clean_name
    dest.write_bytes(content)
    return dest


def delete_knowledge_upload(filename: str) -> bool:
    target = (KNOWLEDGE_DIR / Path(filename).name).resolve()
    if not str(target).startswith(str(KNOWLEDGE_DIR.resolve())):
        return False
    if target.is_file():
        target.unlink()
        return True
    return False


def search_knowledge_chunks(
    query: str,
    sharepoint_folder: str = "",
    top_k: int = 6,
    knowledge_folders: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Busca rápida por relevância + leitura sob demanda se o manual da rede ainda estiver só catalogado!"""
    idx = sync_knowledge_index(sharepoint_folder, knowledge_folders)
    q_tokens = _tokenize(query)
    if not q_tokens:
        return []

    files_map: dict[str, Any] = dict(idx.get("files") or {})

    # Leitura sob demanda: se algum manual catalogado bate pelo nome/pasta mas ainda não teve texto extraído, lê agora (até 3 arquivos)!
    on_demand_candidates: list[tuple[int, str]] = []
    for key, f in files_map.items():
        if f.get("deep_indexed"):
            continue
        meta_norm = _norm(f"{f.get('folder', '')} {f.get('name', '')}")
        hits_meta = sum(2 if re.search(r"\d", qt) else 1 for qt in q_tokens if qt in meta_norm)
        if hits_meta > 0:
            on_demand_candidates.append((hits_meta, key))

    if on_demand_candidates:
        on_demand_candidates.sort(key=lambda x: x[0], reverse=True)
        extracted_any = False
        for _, key in on_demand_candidates[:3]:
            if _deep_index_entry(files_map[key]):
                extracted_any = True
        if extracted_any:
            with _INDEX_LOCK:
                _save_index_cache(files_map)

    all_chunks: list[dict[str, Any]] = []
    for f in files_map.values():
        fname = f["name"]
        folder = f.get("folder", "")
        display_name = f"{folder}/{fname}" if folder else fname
        fname_norm = _norm(display_name)
        for ch in f.get("chunks") or []:
            all_chunks.append({
                "file": display_name,
                "origin": f["origin"],
                "location": ch["location"],
                "text": ch["text"],
                "fname_norm": fname_norm,
            })

    if not all_chunks:
        return []

    df: dict[str, int] = {}
    chunk_norms: list[str] = []
    for ch in all_chunks:
        t_norm = _norm(ch["text"])
        chunk_norms.append(t_norm)
        present = set(_tokenize(t_norm)) | set(_tokenize(ch["fname_norm"]))
        for qt in set(q_tokens):
            if qt in present:
                df[qt] = df.get(qt, 0) + 1

    n_docs = len(all_chunks)
    scored: list[tuple[float, dict[str, Any]]] = []
    q_phrase = _norm(query).strip()

    for ch, t_norm in zip(all_chunks, chunk_norms):
        score = 0.0
        for qt in q_tokens:
            tf = t_norm.count(qt)
            in_name = 1 if qt in ch["fname_norm"] else 0
            if tf > 0 or in_name:
                idf = math.log((n_docs + 1) / (df.get(qt, 0) + 1)) + 1.0
                code_boost = 2.4 if re.search(r"\d", qt) else 1.0
                score += (math.log1p(tf) + in_name * 2.2) * idf * code_boost
        if len(q_phrase) >= 6 and q_phrase in t_norm:
            score += 6.0
        if score > 0:
            scored.append((score, {
                "file": ch["file"],
                "origin": ch["origin"],
                "location": ch["location"],
                "excerpt": ch["text"][:320] + ("…" if len(ch["text"]) > 320 else ""),
                "text": ch["text"],
                "score": round(score, 2),
            }))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:top_k]]


async def ask_knowledge_base(question: str, cfg: AppConfig) -> dict[str, Any]:
    """Responde perguntas sobre manuais/POPs/propostas citando EXATAMENTE o arquivo e página/aba."""
    cleaned = (question or "").strip()
    if not cleaned:
        raise ValueError("Digite uma pergunta para consultar o Cérebro CPA.")

    hits = search_knowledge_chunks(
        cleaned,
        cfg.sharepoint_folder,
        top_k=6,
        knowledge_folders=cfg.knowledge_folders,
    )
    if not hits:
        docs_info = list_knowledge_docs(cfg.sharepoint_folder, cfg.knowledge_folders)
        sync_note = " (a indexação da pasta de rede ainda está em andamento em segundo plano)" if docs_info["sync_status"].get("syncing") else ""
        return {
            "answer": (
                f"Não encontrei nenhum trecho sobre isso nos {docs_info['doc_count']} documento(s) do Cérebro CPA{sync_note}. "
                "Verifique se o manual está na pasta de rede conectada ou suba o arquivo direto aqui."
            ),
            "citations": [],
            "doc_count": docs_info["doc_count"],
        }

    context_blocks = []
    for i, h in enumerate(hits, start=1):
        context_blocks.append(f"[Fonte {i}: {h['file']} · {h['location']}]\n{h['text']}")
    raw_context = "\n\n---\n\n".join(context_blocks)

    shield = PrivacyShield(
        enabled=cfg.privacy_shield_enabled,
        custom_terms=cfg.custom_confidential_terms,
    )
    token_map: dict[str, str] = {}
    safe_ctx, _ = shield.redact(raw_context, token_map)
    safe_q, _ = shield.redact(cleaned, token_map)

    system_prompt = (
        "Você é o Cérebro CPA — consultor técnico e corporativo do Grupo CPA.\n"
        "REGRAS ESTRITAS DE FIDELIDADE:\n"
        "1. Responda EXCLUSIVAMENTE com base nos trechos de documentos fornecidos abaixo.\n"
        "2. SEMPRE cite a fonte exata entre colchetes ao final de cada informação, ex.: [01_Impressoras/Manual_Ricoh.pdf · Página 142] ou [PartNumbers.xlsx · Aba 'Fusores'].\n"
        "3. Se a informação não estiver nos trechos fornecidos, diga claramente que não consta nos documentos indexados — NUNCA invente códigos, preços ou prazos.\n"
        "4. Seja objetivo, claro e prático em português do Brasil."
    )
    user_prompt = f"TRECHOS DOS DOCUMENTOS DA CPA:\n{safe_ctx}\n\nPERGUNTA:\n{safe_q}"

    provider = get_provider(cfg)
    raw_answer = await provider.generate_text(
        prompt=user_prompt,
        system_instruction=system_prompt,
        deep=False,
    )
    answer = shield.unmask(raw_answer, token_map)

    citations = [
        {
            "file": h["file"],
            "origin": h["origin"],
            "location": h["location"],
            "excerpt": h["excerpt"],
        }
        for h in hits[:4]
    ]
    return {"answer": answer, "citations": citations}
