"""Entende datas e horários falados em português ("sexta", "amanhã às 10h", "05/01") sem usar IA."""

from __future__ import annotations

import calendar
import re
import unicodedata
from datetime import date, datetime, timedelta

_WEEKDAYS = {"segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}
_MONTHS = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6,
    "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
}
_NUMBERS = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5,
    "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10, "quinze": 15, "vinte": 20, "trinta": 30,
}
_NUM = r"(\d{1,3}|" + "|".join(_NUMBERS) + r")"


def _normalize(raw: str) -> str:
    txt = unicodedata.normalize("NFKD", (raw or "").lower())
    return " ".join("".join(c for c in txt if not unicodedata.combining(c)).split())


def _to_int(token: str) -> int:
    return int(token) if token.isdigit() else _NUMBERS[token]


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _next_month(ref: date) -> tuple[int, int]:
    return (ref.year + 1, 1) if ref.month == 12 else (ref.year, ref.month + 1)


def _without_year(ref: date, month: int, day: int) -> date | None:
    """Sem ano, vale a data mais próxima: "05/01" dito em 30/12 é janeiro do ano que vem."""
    found = _safe_date(ref.year, month, day)
    if found and (ref - found).days > 180:
        return _safe_date(ref.year + 1, month, day)
    return found


def parse_date_pt(raw: str, ref: date | None = None) -> str:
    """Converte um prazo falado em YYYY-MM-DD a partir de `ref` (dia em que foi dito). Vazio = não entendi."""
    txt = _normalize(raw)
    if not txt:
        return ""
    ref = ref or date.today()
    found = _find_date(txt, ref)
    return found.isoformat() if found else ""


def _find_date(txt: str, ref: date) -> date | None:
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", txt)
    if m:
        return _safe_date(int(m[1]), int(m[2]), int(m[3]))

    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?\b", txt)
    if m:
        day, month = int(m[1]), int(m[2])
        if m[3]:
            year = int(m[3])
            return _safe_date(year + 2000 if year < 100 else year, month, day)
        return _without_year(ref, month, day)

    m = re.search(r"\b(\d{1,2})o? de (" + "|".join(_MONTHS) + r")(?: de (\d{4}))?\b", txt)
    if m:
        day, month = int(m[1]), _MONTHS[m[2]]
        return _safe_date(int(m[3]), month, day) if m[3] else _without_year(ref, month, day)

    if "depois de amanha" in txt:
        return ref + timedelta(days=2)
    if re.search(r"\bamanha\b", txt):
        return ref + timedelta(days=1)
    if re.search(r"\bhoje\b", txt):
        return ref

    m = re.search(r"\b(?:em|daqui a|dentro de|prazo de|ate)\s+" + _NUM + r"\s+(dia|semana|mes)", txt)
    if m:
        amount = _to_int(m[1])
        if m[2] == "mes":
            total = ref.month - 1 + amount
            year, month = ref.year + total // 12, total % 12 + 1
            return date(year, month, min(ref.day, calendar.monthrange(year, month)[1]))
        return ref + timedelta(days=amount * (7 if m[2] == "semana" else 1))

    if re.search(r"\b(mes que vem|proximo mes)\b", txt):
        year, month = _next_month(ref)
        m = re.search(r"\bdia (\d{1,2})\b", txt)
        return _safe_date(year, month, int(m[1])) if m else _month_end(year, month)
    m = re.search(r"\bdia (\d{1,2})\b", txt)
    if m:
        found = _safe_date(ref.year, ref.month, int(m[1]))
        if found and found >= ref:
            return found
        year, month = _next_month(ref)
        return _safe_date(year, month, int(m[1]))

    monday = ref - timedelta(days=ref.weekday())
    next_week = bool(re.search(r"\b(semana que vem|proxima semana|semana seguinte)\b", txt))
    m = re.search(r"\b(" + "|".join(_WEEKDAYS) + r")\b", txt)
    if m:
        target = _WEEKDAYS[m[1]]
        if next_week:
            return monday + timedelta(days=7 + target)
        return ref + timedelta(days=(target - ref.weekday()) % 7 or 7)
    if next_week:
        return monday + timedelta(days=11)  # sexta da semana que vem
    if re.search(r"\b(fim|final) d[ae] semana\b|\b(esta|essa|nesta|nessa) semana\b", txt):
        friday = monday + timedelta(days=4)
        return friday if friday >= ref else ref

    if re.search(r"\b(fim|final) d[eo] mes\b|\b(este|esse|neste|nesse) mes\b", txt):
        return _month_end(ref.year, ref.month)

    return None


_HOUR_WORDS = {
    "uma": 1, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12,
}


def parse_time_pt(raw: str) -> str:
    """Converte "10h", "às 14:30", "meio-dia", "3 da tarde" em HH:MM. Vazio = sem horário."""
    txt = _normalize(raw)
    if re.search(r"\bmeio[- ]dia\b", txt):
        return "12:30" if re.search(r"\bmeio[- ]dia e meia\b", txt) else "12:00"
    # A transcrição costuma trazer a hora por extenso: "às dez", "duas e meia da tarde"
    txt = re.sub(rf"\b(as|pelas) ({'|'.join(_HOUR_WORDS)})\b(?! (?:dias|semanas|meses|pessoas))", lambda m: f"as {_HOUR_WORDS[m[2]]}", txt)
    txt = re.sub(rf"\b({'|'.join(_HOUR_WORDS)})(?=( e meia)? (?:horas?|da (?:tarde|noite|manha))\b)", lambda m: str(_HOUR_WORDS[m[1]]), txt)
    txt = re.sub(r"\b(\d{1,2})(?: horas?)? e meia\b", r"\1:30", txt)
    m = (
        re.search(r"\b(\d{1,2}):(\d{2})\b", txt)
        or re.search(r"\b(\d{1,2})\s?h(?:oras?|rs?)?\s?(\d{2})?\b", txt)
        or re.search(r"\bas (\d{1,2})()\b(?!/)", txt)
        or re.search(r"\b(\d{1,2})()(?= da (?:tarde|noite|manha)\b)", txt)
    )
    if not m:
        return ""
    hour, minute = int(m[1]), int(m[2] or 0)
    if hour < 12 and re.search(r"\bda (tarde|noite)\b", txt):
        hour += 12
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else ""


def to_ref_date(iso: str) -> date:
    """Dia de referência a partir de um created_at; se estiver ausente, usa hoje."""
    try:
        return datetime.fromisoformat((iso or "")[:19]).date()
    except ValueError:
        return date.today()


def format_date_br(iso: str) -> str:
    parts = (iso or "").split("-")
    return f"{parts[2]}/{parts[1]}" if len(parts) == 3 else ""
