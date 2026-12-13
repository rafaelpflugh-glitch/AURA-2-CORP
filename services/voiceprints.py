"""Identificação de Falantes em 3 Camadas (Canal Mic/PC + Voiceprint Local Opt-in LGPD + Clipes 3s de Visitantes).

100% local em disco (data/voiceprints.json) — nenhuma biometria vocal sai para a nuvem.
"""

from __future__ import annotations

import io
import json
import math
import re
import struct
import uuid
import wave
from datetime import datetime
from pathlib import Path
from typing import Any

from config import AUDIO_DIR, DATA_DIR, ensure_dirs

VOICEPRINTS_FILE = DATA_DIR / "voiceprints.json"
CLIPS_ROOT = AUDIO_DIR / "clips"

# 24 frequências log-espaçadas cobrindo faixa vocal humana (95 Hz a 6800 Hz)
_BAND_FREQS_HZ: tuple[float, ...] = (
    95.0, 120.0, 150.0, 185.0, 230.0, 285.0,
    350.0, 430.0, 530.0, 650.0, 800.0, 980.0,
    1200.0, 1460.0, 1780.0, 2150.0, 2600.0, 3150.0,
    3800.0, 4500.0, 5200.0, 5800.0, 6300.0, 6800.0,
)

# Limiares conservadores para minimizar falsos positivos em sala real
VOICEPRINT_MATCH_THRESHOLD = 0.87
VOICEPRINT_MIN_MARGIN = 0.02
VISITOR_CLUSTER_THRESHOLD = 0.85

# Centróides voláteis por reunião (apenas em memória RAM para agrupar Visitante 1, Visitante 2...)
_SESSION_VISITORS: dict[str, list[dict[str, Any]]] = {}


def format_offset_mmss(offset_sec: float | int | None) -> str:
    """Formata deslocamento em segundos para MM:SS (ex.: 74 -> '01:14')."""
    if offset_sec is None:
        return ""
    sec = max(0, int(round(float(offset_sec))))
    mm, ss = divmod(sec, 60)
    return f"{mm:02d}:{ss:02d}"


def _read_wav_pcm16_mono(wav_bytes: bytes) -> tuple[list[float], int]:
    """Lê WAV PCM16 e retorna (amostras float -1..1 mono, sample_rate)."""
    if not wav_bytes or len(wav_bytes) < 44:
        return [], 16000
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        rate = wf.getframerate() or 16000
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if sampwidth != 2 or not raw:
        return [], rate

    total_ints = len(raw) // 2
    ints = struct.unpack(f"<{total_ints}h", raw[: total_ints * 2])
    if channels <= 1:
        samples = [x / 32768.0 for x in ints]
    else:
        samples = []
        for i in range(0, len(ints) - channels + 1, channels):
            samples.append(sum(ints[i : i + channels]) / (channels * 32768.0))
    return samples, rate


def _goertzel_power(frame: list[float], freq_hz: float, rate: int) -> float:
    """Calcula potência espectral em uma frequência específica com custo mínimo de CPU."""
    n = len(frame)
    if n == 0 or freq_hz >= rate * 0.48:
        return 0.0
    k = int(0.5 + (n * freq_hz) / rate)
    omega = (2.0 * math.pi * k) / n
    coeff = 2.0 * math.cos(omega)
    s_prev = 0.0
    s_prev2 = 0.0
    for x in frame:
        s = x + coeff * s_prev - s_prev2
        s_prev2 = s_prev
        s_prev = s
    power = s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2
    return max(0.0, power / (n * n))


def extract_voice_embedding(wav_bytes: bytes) -> tuple[list[float], float]:
    """
    Extrai assinatura vocal local normalizada (32 dimensões) a partir de WAV PCM16.
    Retorna (vetor_L2_normalizado, duracao_segundos).
    """
    samples, rate = _read_wav_pcm16_mono(wav_bytes)
    if not samples or rate <= 0:
        return [], 0.0
    duration_sec = len(samples) / float(rate)

    # Limita a 20s para manter CPU instantânea mesmo em cadastros longos
    max_samples = int(min(len(samples), rate * 20))
    samples = samples[:max_samples]

    frame_len = max(160, int(rate * 0.032))  # 32 ms
    hop = max(160, int(rate * 0.032))  # sem overlap pesado para velocidade
    max_frames = 180
    total_possible = max(1, (len(samples) - frame_len) // hop)
    stride = max(1, total_possible // max_frames) * hop

    voiced_band_acc = [0.0] * len(_BAND_FREQS_HZ)
    voiced_band_sq = [0.0] * len(_BAND_FREQS_HZ)
    zcr_vals: list[float] = []
    centroid_vals: list[float] = []
    voiced_count = 0

    for start in range(0, len(samples) - frame_len + 1, stride):
        frame = samples[start : start + frame_len]
        rms = math.sqrt(sum(x * x for x in frame) / frame_len)
        if rms < 0.008:
            continue

        # Janela de Hann leve + pré-ênfase suave
        norm_rms = max(rms, 1e-5)
        pre = [
            ((frame[i] - (0.95 * frame[i - 1] if i > 0 else 0.0)) / norm_rms)
            * (0.5 - 0.5 * math.cos(2.0 * math.pi * i / max(1, frame_len - 1)))
            for i in range(frame_len)
        ]

        # Zero-crossing rate
        zcr = sum(1 for i in range(1, frame_len) if (frame[i] >= 0) != (frame[i - 1] >= 0)) / frame_len
        zcr_vals.append(zcr)

        # Energia por banda vocal
        band_logs: list[float] = []
        weighted_freq = 0.0
        total_pow = 0.0
        for idx, f_hz in enumerate(_BAND_FREQS_HZ):
            p = _goertzel_power(pre, f_hz, rate)
            lp = math.log1p(p * 1000.0)
            band_logs.append(lp)
            voiced_band_acc[idx] += lp
            voiced_band_sq[idx] += lp * lp
            weighted_freq += f_hz * p
            total_pow += p
        if total_pow > 1e-9:
            centroid_vals.append((weighted_freq / total_pow) / 4000.0)
        voiced_count += 1

    if voiced_count < 3:
        return [], round(duration_sec, 2)

    means = [v / voiced_count for v in voiced_band_acc]
    # Normalização de média espectral (CMN) remove ganho/microfone e preserva timbre vocal
    mean_avg = sum(means) / len(means)
    centered_bands = [m - mean_avg for m in means]

    stds = [
        math.sqrt(max(0.0, (voiced_band_sq[i] / voiced_count) - (means[i] * means[i])))
        for i in range(len(means))
    ]
    # 4 macro-variâncias espectrais (grave, médio-grave, médio-agudo, agudo)
    macro_std = [
        sum(stds[0:6]) / 6.0,
        sum(stds[6:12]) / 6.0,
        sum(stds[12:18]) / 6.0,
        sum(stds[18:24]) / 6.0,
    ]

    zcr_mean = sum(zcr_vals) / len(zcr_vals)
    zcr_std = math.sqrt(sum((z - zcr_mean) ** 2 for z in zcr_vals) / len(zcr_vals))
    cent_mean = (sum(centroid_vals) / len(centroid_vals)) if centroid_vals else 0.0
    # Razão grave/agudo (distingue muito bem timbres masculinos vs. femininos)
    low_e = sum(means[0:6]) / 6.0
    mid_e = sum(means[6:15]) / 9.0
    high_e = sum(means[15:24]) / 9.0
    pitch_ratio = (low_e - high_e) / (abs(mid_e) + 1.0)

    raw_vec = centered_bands + macro_std + [zcr_mean * 3.0, zcr_std * 4.0, cent_mean * 2.0, pitch_ratio]
    norm = math.sqrt(sum(v * v for v in raw_vec))
    if norm < 1e-9:
        return [], round(duration_sec, 2)
    return [round(v / norm, 6) for v in raw_vec], round(duration_sec, 2)


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na < 1e-9 or nb < 1e-9:
        return 0.0
    return max(-1.0, min(1.0, dot / (na * nb)))


def _load_voiceprints_raw() -> list[dict[str, Any]]:
    ensure_dirs()
    if not VOICEPRINTS_FILE.exists():
        return []
    try:
        data = json.loads(VOICEPRINTS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_voiceprints_raw(items: list[dict[str, Any]]) -> None:
    ensure_dirs()
    VOICEPRINTS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def list_voiceprints_public() -> list[dict[str, Any]]:
    """Lista perfis vocais sem expor o vetor biométrico bruto."""
    out = []
    for vp in _load_voiceprints_raw():
        out.append(
            {
                "id": vp.get("id", ""),
                "name": vp.get("name", ""),
                "role": vp.get("role", ""),
                "consent_given": bool(vp.get("consent_given")),
                "consent_at": vp.get("consent_at", ""),
                "sample_seconds": vp.get("sample_seconds", 0.0),
                "engine": vp.get("engine", "local_spectral_v1"),
            }
        )
    return out


def enroll_voiceprint(
    *,
    name: str,
    wav_bytes: bytes,
    consent_given: bool,
    role: str = "",
) -> dict[str, Any]:
    """Cadastra perfil vocal local com consentimento explícito LGPD."""
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Informe o nome do participante.")
    if not consent_given:
        raise ValueError(
            "Consentimento LGPD obrigatório: confirme que o participante autorizou o cadastro local de voz."
        )

    embedding, duration = extract_voice_embedding(wav_bytes)
    if not embedding or duration < 1.0:
        raise ValueError(
            "Áudio muito curto ou sem voz detectável. Grave pelo menos 3 a 15 segundos falando normalmente."
        )

    items = _load_voiceprints_raw()
    now_iso = datetime.now().isoformat(timespec="seconds")

    # Se já existir um perfil com o mesmo nome, atualiza a amostra mantendo histórico de consentimento
    existing = next((x for x in items if (x.get("name") or "").strip().lower() == clean_name.lower()), None)
    if existing:
        existing["name"] = clean_name
        existing["role"] = (role or existing.get("role") or "").strip()
        existing["consent_given"] = True
        existing["consent_at"] = now_iso
        existing["sample_seconds"] = duration
        existing["embedding"] = embedding
        existing["engine"] = "local_spectral_v1"
        saved = existing
    else:
        saved = {
            "id": f"vp_{uuid.uuid4().hex[:8]}",
            "name": clean_name,
            "role": (role or "").strip(),
            "consent_given": True,
            "consent_at": now_iso,
            "sample_seconds": duration,
            "engine": "local_spectral_v1",
            "embedding": embedding,
        }
        items.append(saved)

    _save_voiceprints_raw(items)
    return {
        "id": saved["id"],
        "name": saved["name"],
        "role": saved["role"],
        "consent_given": True,
        "consent_at": saved["consent_at"],
        "sample_seconds": saved["sample_seconds"],
        "engine": saved["engine"],
    }


def delete_voiceprint(vp_id: str) -> bool:
    items = _load_voiceprints_raw()
    kept = [x for x in items if x.get("id") != vp_id]
    if len(kept) == len(items):
        return False
    _save_voiceprints_raw(kept)
    return True


def extract_3s_clip_wav(wav_bytes: bytes, clip_seconds: float = 3.0) -> bytes:
    """Recorta até 3 segundos centrados no trecho de maior energia vocal para o botão '▶ 3s'."""
    if not wav_bytes or len(wav_bytes) < 44:
        return b""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            rate = wf.getframerate() or 16000
            nframes = wf.getnframes()
            raw = wf.readframes(nframes)
        if sampwidth != 2 or nframes <= 0:
            return wav_bytes

        target_frames = int(clip_seconds * rate)
        if nframes <= target_frames:
            return wav_bytes

        frame_bytes = channels * sampwidth
        # Procura janela de 0,5 s com maior energia para centralizar o clipe de 3 s
        win = max(1, int(0.5 * rate))
        best_pos = 0
        best_energy = -1.0
        step = max(1, win // 2)
        for start in range(0, max(1, nframes - win), step):
            seg_raw = raw[start * frame_bytes : (start + win) * frame_bytes]
            cnt = len(seg_raw) // 2
            if cnt <= 0:
                continue
            vals = struct.unpack(f"<{cnt}h", seg_raw[: cnt * 2])
            sample_step = max(1, cnt // 200)
            energy = sum(vals[i] * vals[i] for i in range(0, cnt, sample_step))
            if energy > best_energy:
                best_energy = energy
                best_pos = start

        clip_start = max(0, min(nframes - target_frames, best_pos - int(0.75 * rate)))
        clip_raw = raw[clip_start * frame_bytes : (clip_start + target_frames) * frame_bytes]

        out = io.BytesIO()
        with wave.open(out, "wb") as out_wf:
            out_wf.setnchannels(channels)
            out_wf.setsampwidth(sampwidth)
            out_wf.setframerate(rate)
            out_wf.writeframes(clip_raw)
        return out.getvalue()
    except Exception:
        return b""


def save_segment_clip_wav(meeting_id: str, seg_id: str, wav_bytes: bytes) -> str:
    """Salva clipe curto (3 s) de um segmento em disco local e retorna o nome do arquivo."""
    clip_data = extract_3s_clip_wav(wav_bytes, clip_seconds=3.0)
    if not clip_data or len(clip_data) < 200:
        return ""
    safe_mid = re.sub(r"[^a-zA-Z0-9_-]", "", meeting_id)[:40]
    safe_sid = re.sub(r"[^a-zA-Z0-9_-]", "", seg_id)[:24]
    if not safe_mid or not safe_sid:
        return ""
    target_dir = CLIPS_ROOT / safe_mid
    target_dir.mkdir(parents=True, exist_ok=True)
    fname = f"clip_{safe_sid}.wav"
    (target_dir / fname).write_bytes(clip_data)
    return fname


def get_segment_clip_path(meeting_id: str, clip_name: str) -> Path | None:
    """Resolve com segurança o caminho de um clipe salvo (bloqueia path traversal)."""
    if not meeting_id or not clip_name:
        return None
    if not re.fullmatch(r"clip_[a-zA-Z0-9_-]{4,24}\.wav", clip_name):
        return None
    safe_mid = re.sub(r"[^a-zA-Z0-9_-]", "", meeting_id)[:40]
    path = (CLIPS_ROOT / safe_mid / clip_name).resolve()
    try:
        path.relative_to(CLIPS_ROOT.resolve())
    except ValueError:
        return None
    return path if path.exists() and path.is_file() else None


def identify_speaker_3_layers(
    *,
    wav_bytes: bytes,
    channel: str,
    meeting_id: str,
    user_name: str = "",
) -> dict[str, Any]:
    """
    Identificação em 3 camadas:
    1) Canal Mic → sempre identifica como o usuário dono do PC (confiança 1.0).
    2) Canal PC/Misto → compara contra perfis vocais locais com consentimento LGPD.
    3) Visitantes → agrupa vozes não cadastradas na mesma reunião (Visitante 1, 2...) e marca para salvar clipe de 3 s.
    """
    ch = (channel or "mic").strip().lower()
    if ch == "mic":
        return {
            "speaker": (user_name or "").strip() or "Você (Mic)",
            "confidence": 1.0,
            "voiceprint_id": "",
            "match_layer": "channel_mic",
            "save_clip": False,
        }

    emb, _dur = extract_voice_embedding(wav_bytes)
    if not emb:
        return {
            "speaker": "Participante (PC)" if ch == "system" else "Sala",
            "confidence": 0.0,
            "voiceprint_id": "",
            "match_layer": "fallback",
            "save_clip": True,
        }

    # Camada 2: Perfis vocais locais opt-in (LGPD)
    registered = [vp for vp in _load_voiceprints_raw() if vp.get("consent_given") and vp.get("embedding")]
    if registered:
        scored = sorted(
            ((cosine_similarity(emb, vp["embedding"]), vp) for vp in registered),
            key=lambda pair: pair[0],
            reverse=True,
        )
        best_score, best_vp = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else 0.0
        if best_score >= VOICEPRINT_MATCH_THRESHOLD and (best_score - second_score) >= VOICEPRINT_MIN_MARGIN:
            return {
                "speaker": best_vp["name"],
                "confidence": round(float(best_score), 3),
                "voiceprint_id": best_vp["id"],
                "match_layer": "voiceprint_local",
                "save_clip": False,
            }

    # Camada 3: Agrupamento de Visitantes na reunião + Clipe de 3 s
    visitors = _SESSION_VISITORS.setdefault(meeting_id, [])
    best_vis = None
    best_v_score = 0.0
    for v in visitors:
        sc = cosine_similarity(emb, v["centroid"])
        if sc > best_v_score:
            best_v_score = sc
            best_vis = v

    if best_vis is not None and best_v_score >= VISITOR_CLUSTER_THRESHOLD:
        # Atualiza centróide suavemente com média móvel normalizada
        n = best_vis["count"]
        blended = [(c * n + e) / (n + 1) for c, e in zip(best_vis["centroid"], emb)]
        norm = math.sqrt(sum(x * x for x in blended)) or 1.0
        best_vis["centroid"] = [x / norm for x in blended]
        best_vis["count"] = n + 1
        return {
            "speaker": best_vis["label"],
            "confidence": round(float(best_v_score), 3),
            "voiceprint_id": "",
            "match_layer": "visitor_cluster",
            "save_clip": True,
        }

    next_idx = len(visitors) + 1
    label = f"Visitante {next_idx}"
    visitors.append({"label": label, "centroid": emb, "count": 1})
    return {
        "speaker": label,
        "confidence": 0.5,
        "voiceprint_id": "",
        "match_layer": "visitor_new",
        "save_clip": True,
    }


def clear_meeting_visitor_clusters(meeting_id: str) -> None:
    _SESSION_VISITORS.pop(meeting_id, None)
