"""Rastreador discreto de consumo e estimativa de custos da API (tokens + minutos de áudio)."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Any

from config import DATA_DIR, ensure_dirs

USAGE_FILE = DATA_DIR / "api_usage.json"
_LOCK = threading.Lock()
USD_TO_BRL = 5.80

# Tabela de referência oficial (Paid Tier USD por 1M tokens ou por minuto de áudio)
TOKEN_RATES_USD_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.6-flash": (1.50, 7.50),
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-4-neon": (2.50, 12.50),
    "claude": (3.00, 15.00),
}


def _month_key() -> str:
    return datetime.now().strftime("%Y-%m")


def _empty_bucket() -> dict[str, Any]:
    return {
        "calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "audio_in_sec": 0.0,
        "audio_out_sec": 0.0,
        "cost_usd": 0.0,
        "by_feature": {},
    }


def _load_data() -> dict[str, Any]:
    ensure_dirs()
    if not USAGE_FILE.exists():
        return {"all_time": _empty_bucket(), "months": {}, "recent": []}
    try:
        data = json.loads(USAGE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("all_time", _empty_bucket())
            data.setdefault("months", {})
            data.setdefault("recent", [])
            return data
    except Exception:
        pass
    return {"all_time": _empty_bucket(), "months": {}, "recent": []}


def _save_data(data: dict[str, Any]) -> None:
    ensure_dirs()
    USAGE_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _rate_for_model(model: str) -> tuple[float, float]:
    m = (model or "").lower()
    if "ollama" in m or "local" in m or "qwen" in m or "llama" in m:
        return (0.0, 0.0)
    for prefix, rates in TOKEN_RATES_USD_PER_1M.items():
        if prefix in m:
            return rates
    return (0.30, 2.50)


def _apply_to_bucket(
    bucket: dict[str, Any],
    *,
    feature: str,
    input_tokens: int,
    output_tokens: int,
    audio_in_sec: float,
    audio_out_sec: float,
    cost_usd: float,
) -> None:
    bucket["calls"] = int(bucket.get("calls", 0)) + 1
    bucket["input_tokens"] = int(bucket.get("input_tokens", 0)) + input_tokens
    bucket["output_tokens"] = int(bucket.get("output_tokens", 0)) + output_tokens
    bucket["audio_in_sec"] = round(float(bucket.get("audio_in_sec", 0.0)) + audio_in_sec, 2)
    bucket["audio_out_sec"] = round(float(bucket.get("audio_out_sec", 0.0)) + audio_out_sec, 2)
    bucket["cost_usd"] = round(float(bucket.get("cost_usd", 0.0)) + cost_usd, 6)

    by_f = bucket.setdefault("by_feature", {})
    fb = by_f.setdefault(feature, {"calls": 0, "cost_usd": 0.0})
    fb["calls"] = int(fb.get("calls", 0)) + 1
    fb["cost_usd"] = round(float(fb.get("cost_usd", 0.0)) + cost_usd, 6)


def record_token_usage(
    *,
    model: str,
    feature: str,
    input_tokens: int,
    output_tokens: int,
) -> None:
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    r_in, r_out = _rate_for_model(model)
    cost = (in_tok / 1_000_000.0) * r_in + (out_tok / 1_000_000.0) * r_out

    with _LOCK:
        data = _load_data()
        mk = _month_key()
        m_bucket = data["months"].setdefault(mk, _empty_bucket())
        for b in (data["all_time"], m_bucket):
            _apply_to_bucket(
                b,
                feature=feature,
                input_tokens=in_tok,
                output_tokens=out_tok,
                audio_in_sec=0.0,
                audio_out_sec=0.0,
                cost_usd=cost,
            )
        data["recent"].insert(0, {
            "time": datetime.now().strftime("%d/%m %H:%M"),
            "feature": feature,
            "model": model,
            "tokens": in_tok + out_tok,
            "cost_usd": round(cost, 6),
        })
        data["recent"] = data["recent"][:25]
        _save_data(data)


def record_audio_usage(
    *,
    model: str,
    feature: str,
    audio_in_sec: float = 0.0,
    audio_out_sec: float = 0.0,
) -> None:
    in_s = max(0.0, float(audio_in_sec))
    out_s = max(0.0, float(audio_out_sec))
    if in_s <= 0 and out_s <= 0:
        return
    m = (model or "").lower()
    if "live" in m and "transcribe" not in m:
        # Gemini 3.8 Live: ~$0.005/min input audio + ~$0.018/min output audio
        cost = (in_s / 60.0) * 0.005 + (out_s / 60.0) * 0.018
    else:
        # Gemini 3.5 Transcribe: ~$0.005/min blended
        cost = (in_s / 60.0) * 0.005

    with _LOCK:
        data = _load_data()
        mk = _month_key()
        m_bucket = data["months"].setdefault(mk, _empty_bucket())
        for b in (data["all_time"], m_bucket):
            _apply_to_bucket(
                b,
                feature=feature,
                input_tokens=0,
                output_tokens=0,
                audio_in_sec=in_s,
                audio_out_sec=out_s,
                cost_usd=cost,
            )
        data["recent"].insert(0, {
            "time": datetime.now().strftime("%d/%m %H:%M"),
            "feature": feature,
            "model": model,
            "audio_sec": round(in_s + out_s, 1),
            "cost_usd": round(cost, 6),
        })
        data["recent"] = data["recent"][:25]
        _save_data(data)


def extract_interaction_tokens(interaction: Any, fallback_in_chars: int = 0, fallback_out_chars: int = 0) -> tuple[int, int]:
    """Lê contagem exata de tokens da Interactions API quando disponível; cai em estimativa leve senão."""
    usage = getattr(interaction, "usage", None)
    if usage is not None:
        in_tok = (
            getattr(usage, "total_input_tokens", None)
            or getattr(usage, "input_tokens", None)
            or getattr(usage, "prompt_token_count", None)
        )
        out_tok = (
            getattr(usage, "total_output_tokens", None)
            or getattr(usage, "output_tokens", None)
            or getattr(usage, "candidates_token_count", None)
        )
        if in_tok is not None or out_tok is not None:
            return int(in_tok or 0), int(out_tok or 0)
    return max(1, fallback_in_chars // 4), max(1, fallback_out_chars // 4)


def get_usage_summary() -> dict[str, Any]:
    with _LOCK:
        data = _load_data()
    mk = _month_key()
    month = data.get("months", {}).get(mk) or _empty_bucket()
    all_time = data.get("all_time") or _empty_bucket()

    def _enrich(b: dict[str, Any]) -> dict[str, Any]:
        usd = float(b.get("cost_usd", 0.0))
        return {
            "calls": int(b.get("calls", 0)),
            "input_tokens": int(b.get("input_tokens", 0)),
            "output_tokens": int(b.get("output_tokens", 0)),
            "audio_min": round((float(b.get("audio_in_sec", 0.0)) + float(b.get("audio_out_sec", 0.0))) / 60.0, 2),
            "cost_usd": round(usd, 4),
            "cost_brl": round(usd * USD_TO_BRL, 2),
            "by_feature": b.get("by_feature") or {},
        }

    return {
        "month_label": mk,
        "usd_to_brl": USD_TO_BRL,
        "month": _enrich(month),
        "all_time": _enrich(all_time),
        "recent": data.get("recent") or [],
    }


def reset_usage() -> dict[str, Any]:
    with _LOCK:
        _save_data({"all_time": _empty_bucket(), "months": {}, "recent": []})
    return get_usage_summary()
