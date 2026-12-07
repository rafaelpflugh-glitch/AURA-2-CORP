"""Extração segura de texto de documentos anexados (PDF, XLSX, CSV, MD, TXT, JSON)."""

from __future__ import annotations

import io
from pathlib import Path

MAX_EXTRACTED_CHARS = 24000


def extract_document_text(filename: str, content: bytes) -> str:
    ext = Path(filename or "doc.txt").suffix.lower()

    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        pages = []
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"--- Página {idx} ---\n{txt}")
        text = "\n\n".join(pages)

    elif ext in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        sheets = []
        for name in wb.sheetnames:
            ws = wb[name]
            rows_txt = []
            for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if row_idx > 250:
                    rows_txt.append("... (linhas adicionais omitidas)")
                    break
                vals = [str(v).strip() if v is not None else "" for v in row]
                if any(vals):
                    rows_txt.append(" | ".join(vals))
            if rows_txt:
                sheets.append(f"--- Aba: {name} ---\n" + "\n".join(rows_txt))
        wb.close()
        text = "\n\n".join(sheets)

    else:
        # TXT, MD, CSV, JSON, LOG, etc.
        for enc in ("utf-8", "utf-8-sig", "latin-1"):
            try:
                text = content.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = content.decode("utf-8", errors="ignore")

    text = text.strip()
    if len(text) > MAX_EXTRACTED_CHARS:
        text = text[:MAX_EXTRACTED_CHARS] + "\n\n[... conteúdo truncado para manter agilidade da IA ...]"
    return text
