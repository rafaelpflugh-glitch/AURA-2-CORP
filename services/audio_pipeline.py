"""Pipeline profissional de áudio: 16 kHz mono, overlap de 1,5 s, VAD leve, glossário e fatiamento de arquivos longos."""

from __future__ import annotations

import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unicodedata
import wave
from pathlib import Path

MAX_SINGLE_UPLOAD_BYTES = 18 * 1024 * 1024  # 18 MB (abaixo do limite de 25 MB do Whisper)
DEFAULT_CHUNK_SECONDS = 600.0  # 10 minutos por fatia em arquivos longos
DEFAULT_OVERLAP_SECONDS = 1.5

# Alucinações conhecidas do Whisper em blocos curtos de silêncio ou ruído de sala
_WHISPER_HALLUCINATION_PATTERNS = (
    re.compile(r"^\s*legendas?\s+pela\s+comunidade.*$", re.I),
    re.compile(r"^\s*amara\.org.*$", re.I),
    re.compile(r"^\s*obrigad[oa]\s+por\s+assistir[!.\s]*$", re.I),
    re.compile(r"^\s*inscreva-?se\s+no\s+canal[!.\s]*$", re.I),
    re.compile(r"^\s*curta\s+e\s+compartilhe[!.\s]*$", re.I),
    re.compile(r"^\s*subt[íi]tulos?\s+por.*$", re.I),
    re.compile(r"^\s*m[úu]sica\s*$", re.I),
    re.compile(r"^\s*\[?\s*(m[úu]sica|aplausos|sil[êe]ncio|risos)\s*\]?\s*$", re.I),
    re.compile(r"^\s*(thank you for watching|thanks for watching|subscribe)[!.\s]*$", re.I),
    re.compile(r"^\s*[.\-_,;!?…\s]+$"),
)


def _norm_token(word: str) -> str:
    """Normaliza palavra para comparação tolerante a acentos e pontuação na junção do overlap."""
    cleaned = re.sub(r"[^\w]", "", word.lower())
    nfkd = unicodedata.normalize("NFD", cleaned)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def strip_whisper_hallucinations(text: str) -> str:
    """Remove alucinações típicas do Whisper em silêncio e espaços redundantes."""
    if not text:
        return ""
    lines: list[str] = []
    for raw in str(text).splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            continue
        if any(pat.match(line) for pat in _WHISPER_HALLUCINATION_PATTERNS):
            continue
        # Remove frases repetidas em loop (ex.: "sim sim sim sim sim")
        words = line.split()
        if len(words) >= 6 and len({_norm_token(w) for w in words if _norm_token(w)}) <= 1:
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def deduplicate_overlap_text(previous_text: str, next_text: str, max_overlap_words: int = 14) -> str:
    """Remove palavras duplicadas na fronteira entre dois chunks com overlap de 1,5 s."""
    prev_clean = (previous_text or "").strip()
    next_clean = (next_text or "").strip()
    if not prev_clean or not next_clean:
        return next_clean

    prev_words = prev_clean.split()
    next_words = next_clean.split()
    if not prev_words or not next_words:
        return next_clean

    prev_norm = [_norm_token(w) for w in prev_words]
    next_norm = [_norm_token(w) for w in next_words]

    max_k = min(max_overlap_words, len(prev_norm), len(next_norm))
    best_k = 0
    for k in range(max_k, 0, -1):
        suffix = prev_norm[-k:]
        prefix = next_norm[:k]
        if suffix == prefix and any(suffix):
            best_k = k
            break

    if best_k == 0 and max_k >= 3:
        # Tolerância de 1 palavra diferente quando há >= 4 palavras sobrepostas
        for k in range(min(max_k, 10), 3, -1):
            suffix = prev_norm[-k:]
            prefix = next_norm[:k]
            matches = sum(1 for a, b in zip(suffix, prefix) if a and a == b)
            if matches >= k - 1:
                best_k = k
                break

    if best_k > 0:
        return " ".join(next_words[best_k:]).strip()
    return next_clean


def build_whisper_glossary_prompt(
    glossary: list[str] | None = None,
    *,
    previous_tail: str = "",
    meeting_title: str = "",
) -> str:
    """Monta prompt conciso com glossário corporativo + cauda recente para guiar o Whisper."""
    parts: list[str] = []
    if meeting_title:
        parts.append(f"Reunião: {meeting_title.strip()[:80]}.")
    clean_terms = [t.strip() for t in (glossary or []) if t and t.strip()]
    if clean_terms:
        parts.append("Termos e siglas corporativas: " + ", ".join(clean_terms[:35]) + ".")
    if previous_tail:
        tail = " ".join(previous_tail.strip().split()[-28:])
        if tail:
            parts.append(tail)
    prompt = " ".join(parts).strip()
    return prompt[:750]


def wav_rms_level(wav_bytes: bytes) -> float:
    """Calcula nível RMS normalizado (0.0 a 1.0) de um WAV PCM16 mono/estéreo em CPU leve."""
    if not wav_bytes or len(wav_bytes) < 44:
        return 0.0
    try:
        with tempfile.SpooledTemporaryFile(max_size=2 * 1024 * 1024) as buf:
            buf.write(wav_bytes)
            buf.seek(0)
            with wave.open(buf, "rb") as wf:
                if wf.getsampwidth() != 2:
                    return 0.05  # formato diferente de PCM16: assume fala para não descartar
                frames = wf.readframes(wf.getnframes())
        if not frames:
            return 0.0
        count = len(frames) // 2
        if count <= 0:
            return 0.0
        # Subamostragem leve para CPU mínima em áudios grandes
        step = max(1, count // 16000)
        samples = struct.unpack(f"<{count}h", frames[: count * 2])
        acc = 0.0
        n = 0
        for i in range(0, count, step):
            s = samples[i] / 32768.0
            acc += s * s
            n += 1
        return math.sqrt(acc / max(1, n))
    except Exception:
        return 0.05


def wav_has_speech(wav_bytes: bytes, rms_threshold: float = 0.0045) -> bool:
    """Retorna True se o bloco WAV tiver energia vocal acima do piso de silêncio."""
    return wav_rms_level(wav_bytes) >= rms_threshold


def split_wav_with_overlap(
    wav_path: Path,
    *,
    chunk_seconds: float = DEFAULT_CHUNK_SECONDS,
    overlap_seconds: float = DEFAULT_OVERLAP_SECONDS,
) -> list[Path]:
    """Divide um arquivo WAV longo em fatias com overlap de 1,5 s usando apenas biblioteca padrão."""
    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        total_frames = wf.getnframes()
        duration = total_frames / max(1, rate)

        if duration <= chunk_seconds + 2.0:
            return [wav_path]

        chunk_frames = max(rate, int(chunk_seconds * rate))
        overlap_frames = max(0, int(overlap_seconds * rate))
        step_frames = max(rate, chunk_frames - overlap_frames)

        out_dir = Path(tempfile.mkdtemp(prefix="aura_wav_chunks_"))
        chunks: list[Path] = []
        start = 0
        idx = 0
        while start < total_frames:
            wf.setpos(start)
            frames = wf.readframes(min(chunk_frames, total_frames - start))
            if not frames:
                break
            out_file = out_dir / f"chunk_{idx:03d}.wav"
            with wave.open(str(out_file), "wb") as out_wf:
                out_wf.setnchannels(channels)
                out_wf.setsampwidth(sampwidth)
                out_wf.setframerate(rate)
                out_wf.writeframes(frames)
            chunks.append(out_file)
            if start + chunk_frames >= total_frames:
                break
            start += step_frames
            idx += 1
        return chunks or [wav_path]


def _normalize_to_wav_16k_ffmpeg(src_path: Path) -> Path | None:
    """Usa ffmpeg (se disponível no PATH) para normalizar qualquer áudio para 16 kHz mono WAV."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return None
    out_dir = Path(tempfile.mkdtemp(prefix="aura_norm_"))
    out_wav = out_dir / "normalized_16k.wav"
    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(src_path),
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=180, check=False)
        if res.returncode == 0 and out_wav.exists() and out_wav.stat().st_size > 44:
            return out_wav
    except Exception:
        pass
    shutil.rmtree(out_dir, ignore_errors=True)
    return None


def prepare_audio_chunks_for_stt(
    file_path: str | Path,
    *,
    max_single_bytes: int = MAX_SINGLE_UPLOAD_BYTES,
    chunk_seconds: float = DEFAULT_CHUNK_SECONDS,
    overlap_seconds: float = DEFAULT_OVERLAP_SECONDS,
) -> tuple[list[Path], list[Path]]:
    """
    Prepara um arquivo de áudio para transcrição STT:
    - Se for WAV longo ou maior que max_single_bytes, fatia com overlap de 1,5 s.
    - Se for MP3/M4A/WebM grande e ffmpeg estiver instalado, normaliza para 16 kHz mono WAV e fatia.
    Retorna (lista_de_arquivos_chunk, diretorios_temporarios_para_limpar).
    """
    src = Path(file_path)
    cleanup_dirs: list[Path] = []
    if not src.exists():
        raise FileNotFoundError(f"Arquivo de áudio não encontrado: {file_path}")

    size = src.stat().st_size
    ext = src.suffix.lower()

    if ext == ".wav":
        chunks = split_wav_with_overlap(src, chunk_seconds=chunk_seconds, overlap_seconds=overlap_seconds)
        if len(chunks) > 1:
            cleanup_dirs.append(chunks[0].parent)
        return chunks, cleanup_dirs

    if size > max_single_bytes:
        norm_wav = _normalize_to_wav_16k_ffmpeg(src)
        if norm_wav:
            cleanup_dirs.append(norm_wav.parent)
            chunks = split_wav_with_overlap(norm_wav, chunk_seconds=chunk_seconds, overlap_seconds=overlap_seconds)
            if len(chunks) > 1 and chunks[0].parent != norm_wav.parent:
                cleanup_dirs.append(chunks[0].parent)
            return chunks, cleanup_dirs

    return [src], cleanup_dirs


def cleanup_temp_dirs(dirs: list[Path]) -> None:
    for d in dirs:
        try:
            if d and d.exists():
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass
