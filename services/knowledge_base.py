"""Cérebro CPA — Base de Conhecimento Privada (Manuais, POPs, Part Numbers & SharePoint com Citação)."""

from __future__ import annotations

import csv
import io
import json
import math
import re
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

_STOPWORDS_PT = {
    "a", "o", "e", "de", "da", "do", "das", "dos", "em", "no", "na", "nos", "nas",
    "um", "uma", "uns", "umas", "para", "pra", "por", "com", "sem", "que", "qual",
    "quais", "como", "onde", "quando", "sobre", "entre", "ate", "mais", "menos",
    "muito", "isso", "esse", "essa", "este", "esta", "aqui", "ali", "ser", "esta",
    "tem", "ter", "seu", "sua", "seus", "suas", "nosso", "nossa", "pelo", "pela",
    "fala", "diz", "nos", "voce", "aura", "favor", "pode", "preciso",
}


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _tokenize(text: str) -> list[str]:
    cleaned = _norm(text)
    tokens = re.findall(r"[a-z0-9][a-z0-9._-]{1,}", cleaned)
    return [t for t in tokens if t not in _STOPWORDS_PT and len(t) >= 2]


def _extract_sections(path: Path) -> list[tuple[str, str]]:
    """Retorna lista de (localizacao, texto) com número da página ou nome da aba."""
    ext = path.suffix.lower()
    raw = path.read_bytes()

    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        out: list[tuple[str, str]] = []
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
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


def _chunk_text(text: str, max_chars: int = 1100, overlap: int = 180) -> list[str]:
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


def _discover_document_files(sharepoint_folder: str) -> list[tuple[Path, str]]:
    """Encontra todos os documentos indexáveis em data/knowledge e no SharePoint (e pastas irmãs CPA)."""
    ensure_dirs()
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    found: list[tuple[Path, str]] = []
    seen: set[str] = set()

    def _add(p: Path, origin: str) -> None:
        if not p.is_file() or p.suffix.lower() not in DOC_EXTS:
            return
        if p.name.startswith(".") or p.name.startswith("~$") or p.name.upper().startswith("LEIA-ME"):
            return
        if "_Processados" in p.parts:
            return
        key = str(p.resolve())
        if key in seen:
            return
        try:
            if p.stat().st_size > 15 * 1024 * 1024:  # limita a 15 MB por arquivo
                return
        except OSError:
            return
        seen.add(key)
        found.append((p, origin))

    # 1. Biblioteca dedicada do Cérebro CPA (funciona tanto no PC quanto no Render/Docker!)
    for p in sorted(KNOWLEDGE_DIR.rglob("*")):
        _add(p, "Cérebro CPA")

    # 2. Pasta SharePoint configurada (e se for subpasta 00_AURA_Reunioes dentro de CPA_SharePoint, inclui a raiz CPA!)
    sp_clean = (sharepoint_folder or "").strip()
    if sp_clean:
        sp_root = Path(sp_clean).expanduser()
        roots_to_scan = []
        if sp_root.exists():
            roots_to_scan.append((sp_root, "SharePoint"))
            parent = sp_root.parent
            if sp_root.name == "00_AURA_Reunioes" and parent.exists() and "SharePoint" in parent.name:
                roots_to_scan.append((parent, "CPA SharePoint"))

        for root, label in roots_to_scan:
            for p in sorted(root.rglob("*")):
                _add(p, label)

    return found


def sync_knowledge_index(sharepoint_folder: str = "") -> dict[str, Any]:
    """Atualiza incrementalmente o índice de documentos (só reprocessa arquivos novos/modificados)."""
    ensure_dirs()
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)

    old_index: dict[str, Any] = {"files": {}}
    if KNOWLEDGE_INDEX_FILE.exists():
        try:
            old_index = json.loads(KNOWLEDGE_INDEX_FILE.read_text(encoding="utf-8"))
        except Exception:
            old_index = {"files": {}}

    old_files: dict[str, Any] = old_index.get("files") or {}
    new_files: dict[str, Any] = {}

    discovered = _discover_document_files(sharepoint_folder)
    total_chunks = 0

    for path, origin in discovered:
        key = str(path.resolve())
        st = path.stat()
        mtime = round(st.st_mtime, 2)
        cached = old_files.get(key)
        if cached and cached.get("mtime") == mtime and cached.get("size") == st.st_size:
            new_files[key] = cached
            total_chunks += len(cached.get("chunks") or [])
            continue

        try:
            sections = _extract_sections(path)
        except Exception:
            continue

        chunks: list[dict[str, Any]] = []
        for loc, sec_text in sections:
            for part in _chunk_text(sec_text):
                chunks.append({"location": loc, "text": part})

        if not chunks:
            continue

        new_files[key] = {
            "name": path.name,
            "origin": origin,
            "path": key,
            "size": st.st_size,
            "mtime": mtime,
            "updated": datetime.fromtimestamp(st.st_mtime).strftime("%d/%m/%Y %H:%M"),
            "chunk_count": len(chunks),
            "chunks": chunks[:180],
        }
        total_chunks += len(new_files[key]["chunks"])

    index_payload = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "doc_count": len(new_files),
        "chunk_count": total_chunks,
        "files": new_files,
    }
    KNOWLEDGE_INDEX_FILE.write_text(json.dumps(index_payload, ensure_ascii=False), encoding="utf-8")
    return index_payload


def list_knowledge_docs(sharepoint_folder: str = "") -> dict[str, Any]:
    idx = sync_knowledge_index(sharepoint_folder)
    docs = [
        {
            "name": f["name"],
            "origin": f["origin"],
            "size_kb": round((f.get("size") or 0) / 1024, 1),
            "chunks": f.get("chunk_count", 0),
            "updated": f.get("updated", ""),
            "can_delete": f.get("origin") == "Cérebro CPA",
        }
        for f in (idx.get("files") or {}).values()
    ]
    docs.sort(key=lambda d: (0 if d["can_delete"] else 1, d["name"].lower()))
    return {
        "doc_count": len(docs),
        "chunk_count": idx.get("chunk_count", 0),
        "docs": docs,
    }


def save_knowledge_upload(filename: str, content: bytes) -> Path:
    ensure_dirs()
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    clean_name = re.sub(r"[^a-zA-Z0-9À-ÿ ._()-]", "_", (filename or "documento.txt").strip())
    if Path(clean_name).suffix.lower() not in DOC_EXTS:
        raise ValueError(f"Formato não suportado para o Cérebro CPA. Use PDF, Excel, CSV, Markdown ou TXT.")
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


def search_knowledge_chunks(query: str, sharepoint_folder: str = "", top_k: int = 6) -> list[dict[str, Any]]:
    """Busca rápida por relevância (BM25 simplificado + boost para códigos técnicos e part numbers)."""
    idx = sync_knowledge_index(sharepoint_folder)
    q_tokens = _tokenize(query)
    if not q_tokens:
        return []

    all_chunks: list[dict[str, Any]] = []
    for f in (idx.get("files") or {}).values():
        fname = f["name"]
        fname_norm = _norm(fname)
        for ch in f.get("chunks") or []:
            all_chunks.append({
                "file": fname,
                "origin": f["origin"],
                "location": ch["location"],
                "text": ch["text"],
                "fname_norm": fname_norm,
            })

    if not all_chunks:
        return []

    # Frequência de documento por termo (IDF)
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
                # Boost extra para códigos alfanuméricos (part numbers, modelos, erros SCxxx)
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

    hits = search_knowledge_chunks(cleaned, cfg.sharepoint_folder, top_k=6)
    if not hits:
        docs_info = list_knowledge_docs(cfg.sharepoint_folder)
        return {
            "answer": (
                f"Não encontrei nenhum trecho sobre isso nos {docs_info['doc_count']} documento(s) indexados do Cérebro CPA. "
                "Suba o manual, planilha de Part Numbers ou POP no Cérebro CPA (ou salve em 04_Documentos_Pauta no SharePoint) para eu consultar."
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
        "2. SEMPRE cite a fonte exata entre colchetes ao final de cada informação, ex.: [NomeDoArquivo.pdf · Página 4] ou [PartNumbers.xlsx · Aba 'Fusores'].\n"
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
