"""Protocolo A2A de Agendamento Cego (free_busy) — Fase 8.

Privacidade por design: compartilha APENAS blocos de horário ocupado (data, início, fim).
NUNCA expõe títulos, participantes, pautas ou notas da Agenda local.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta
from typing import Any

PROTOCOL_ID = "aura-a2a-freebusy-v1"
DEFAULT_EVENT_DURATION_MIN = 60


def _parse_hhmm(hhmm: str) -> int | None:
    """Converte 'HH:MM' para minutos desde 00:00."""
    raw = (hhmm or "").strip()
    if ":" not in raw:
        return None
    parts = raw.split(":", 1)
    try:
        hh = int(parts[0])
        mm = int(parts[1][:2])
    except ValueError:
        return None
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return hh * 60 + mm
    return None


def _fmt_hhmm(minutes: int) -> str:
    m = max(0, min(23 * 60 + 59, int(minutes)))
    return f"{m // 60:02d}:{m % 60:02d}"


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda x: (x[0], x[1]))
    merged: list[tuple[int, int]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_s, prev_e = merged[-1]
        if start <= prev_e:
            merged[-1] = (prev_s, max(prev_e, end))
        else:
            merged.append((start, end))
    return merged


def export_blind_free_busy(
    agenda_items: list[dict[str, Any]],
    *,
    owner_label: str = "Participante AURA",
    start_date: str | None = None,
    days: int = 5,
    work_start: str = "09:00",
    work_end: str = "18:00",
    default_duration_min: int = DEFAULT_EVENT_DURATION_MIN,
) -> dict[str, Any]:
    """
    Gera pacote A2A cego `free_busy` a partir da Agenda local.
    Remove 100% de títulos, notas, participantes e qualquer dado confidencial.
    """
    base = date.fromisoformat(start_date) if start_date else date.today()
    days_clamped = max(1, min(14, int(days or 5)))
    target_dates = [(base + timedelta(days=i)).isoformat() for i in range(days_clamped)]
    target_set = set(target_dates)

    by_day: dict[str, list[tuple[int, int]]] = {d: [] for d in target_dates}
    for item in agenda_items or []:
        if item.get("done"):
            continue
        d = (item.get("date") or "").strip()
        if d not in target_set:
            continue
        start_m = _parse_hhmm(item.get("time") or "")
        if start_m is None:
            continue
        dur = int(item.get("duration_minutes") or default_duration_min)
        dur = max(15, min(480, dur))
        end_m = min(23 * 60 + 59, start_m + dur)
        by_day[d].append((start_m, end_m))

    busy_blocks: list[dict[str, str]] = []
    for d in target_dates:
        for s_m, e_m in _merge_intervals(by_day[d]):
            busy_blocks.append(
                {
                    "date": d,
                    "start": _fmt_hhmm(s_m),
                    "end": _fmt_hhmm(e_m),
                    "status": "busy",
                }
            )

    payload: dict[str, Any] = {
        "protocol": PROTOCOL_ID,
        "owner_label": (owner_label or "Participante AURA").strip()[:60],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "range": {"start_date": target_dates[0], "end_date": target_dates[-1], "days": days_clamped},
        "work_hours": {"start": work_start, "end": work_end},
        "busy_blocks": busy_blocks,
    }
    digest = hashlib.sha256(
        json.dumps(payload["busy_blocks"], sort_keys=True).encode("utf-8")
    ).hexdigest()[:12]
    payload["integrity_hash"] = digest
    return payload


def negotiate_common_slots(
    local_free_busy: dict[str, Any],
    peer_bundles: list[dict[str, Any]],
    *,
    duration_minutes: int = 60,
    work_start: str = "09:00",
    work_end: str = "18:00",
    step_minutes: int = 30,
    skip_weekends: bool = True,
    max_suggestions: int = 8,
) -> dict[str, Any]:
    """
    Cruza o `free_busy` local com 1 ou mais pacotes `free_busy` de colegas e encontra
    os melhores horários livres em comum — sem jamais ver o conteúdo das agendas.
    """
    all_bundles = [local_free_busy] + [b for b in (peer_bundles or []) if isinstance(b, dict)]
    dur = max(15, min(240, int(duration_minutes or 60)))
    step = max(15, min(60, int(step_minutes or 30)))
    ws = _parse_hhmm(work_start)
    we = _parse_hhmm(work_end)
    if ws is None:
        ws = 9 * 60
    if we is None or we <= ws:
        we = 18 * 60

    rng = local_free_busy.get("range") or {}
    start_iso = rng.get("start_date") or date.today().isoformat()
    days = int(rng.get("days") or 5)
    base = date.fromisoformat(start_iso)
    candidate_dates = [(base + timedelta(days=i)) for i in range(max(1, min(14, days)))]

    busy_by_day: dict[str, list[tuple[int, int]]] = {}
    participants: list[str] = []
    for bundle in all_bundles:
        label = (bundle.get("owner_label") or "Participante").strip()
        if label and label not in participants:
            participants.append(label)
        for blk in bundle.get("busy_blocks") or []:
            d = (blk.get("date") or "").strip()
            s = _parse_hhmm(blk.get("start") or "")
            e = _parse_hhmm(blk.get("end") or "")
            if d and s is not None and e is not None and e > s:
                busy_by_day.setdefault(d, []).append((s, e))

    weekdays_pt = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
    suggestions: list[dict[str, Any]] = []

    for d_obj in candidate_dates:
        if skip_weekends and d_obj.weekday() >= 5:
            continue
        iso = d_obj.isoformat()
        merged_busy = _merge_intervals(busy_by_day.get(iso, []))

        # Calcula janelas livres dentro do horário comercial [ws, we]
        free_windows: list[tuple[int, int]] = []
        cursor = ws
        for b_s, b_e in merged_busy:
            if b_e <= cursor:
                continue
            if b_s >= we:
                break
            if b_s > cursor:
                free_windows.append((cursor, min(b_s, we)))
            cursor = max(cursor, min(b_e, we))
        if cursor < we:
            free_windows.append((cursor, we))

        # Extrai sugestões discretas em passos de `step` minutos
        for fw_s, fw_e in free_windows:
            t = fw_s
            while t + dur <= fw_e:
                suggestions.append(
                    {
                        "date": iso,
                        "weekday": weekdays_pt[d_obj.weekday()],
                        "date_br": d_obj.strftime("%d/%m"),
                        "start": _fmt_hhmm(t),
                        "end": _fmt_hhmm(t + dur),
                        "duration_minutes": dur,
                    }
                )
                if len(suggestions) >= max_suggestions:
                    break
                # Avança pelo menos `dur` para sugerir opções realmente distintas (manhã/tarde)
                t += max(step, dur)
            if len(suggestions) >= max_suggestions:
                break
        if len(suggestions) >= max_suggestions:
            break

    return {
        "protocol": PROTOCOL_ID,
        "participants": participants,
        "participant_count": len(participants),
        "duration_minutes": dur,
        "common_slots": suggestions,
        "privacy_guarantee": "Apenas blocos free/busy foram cruzados. Nenhum título ou detalhe de agenda foi compartilhado.",
    }
