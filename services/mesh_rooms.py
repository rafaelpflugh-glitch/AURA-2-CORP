"""AURA Meet (Arquitetura AURA Mesh): Sala Multiplayer, Speaker Lock (delta_db 150ms) e MeetingBundle."""

from __future__ import annotations

import secrets
import time
import uuid
from datetime import datetime
from typing import Any

# Janela de arbitragem de microfones na mesma sala física
SPEAKER_LOCK_WINDOW_MS = 150.0
SPEAKER_LOCK_DELTA_DB = 4.0
SPEAKER_SILENCE_FLOOR_DB = -45.0
SPEAKER_LOCK_EXPIRE_MS = 900.0

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _gen_room_code() -> str:
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(6))
    return f"{raw[:3]}-{raw[3:]}"


class SpeakerLockArbitrator:
    """
    Árbitro determinístico de microfones em sala compartilhada (delta_db + janela 150 ms).
    Evita transcrição duplicada quando múltiplos aparelhos captam a mesma voz na mesa.
    """

    def __init__(
        self,
        *,
        window_ms: float = SPEAKER_LOCK_WINDOW_MS,
        delta_db: float = SPEAKER_LOCK_DELTA_DB,
        silence_floor_db: float = SPEAKER_SILENCE_FLOOR_DB,
        expire_ms: float = SPEAKER_LOCK_EXPIRE_MS,
    ) -> None:
        self.window_ms = float(window_ms)
        self.delta_db = float(delta_db)
        self.silence_floor_db = float(silence_floor_db)
        self.expire_ms = float(expire_ms)
        self.holder_peer_id: str | None = None
        self.holder_db: float = -100.0
        self.holder_updated_ms: float = 0.0
        self.recent_levels: dict[str, tuple[float, float]] = {}  # peer_id -> (db, ts_ms)

    def update_level(self, peer_id: str, rms_db: float, now_ms: float | None = None) -> dict[str, Any]:
        ts = float(now_ms if now_ms is not None else time.time() * 1000.0)
        db = float(rms_db)
        self.recent_levels[peer_id] = (db, ts)

        # Limpa medições antigas fora da janela de 150 ms
        cutoff = ts - self.window_ms
        active_window = {
            pid: (lvl, t) for pid, (lvl, t) in self.recent_levels.items() if t >= cutoff
        }
        self.recent_levels = active_window

        # Expira lock se o detentor ficou em silêncio por mais de expire_ms
        if self.holder_peer_id and (ts - self.holder_updated_ms) > self.expire_ms:
            self.holder_peer_id = None
            self.holder_db = -100.0

        # Encontra o peer com sinal mais forte dentro da janela de 150 ms
        best_pid: str | None = None
        best_db = -100.0
        for pid, (lvl, _t) in active_window.items():
            if lvl > best_db:
                best_db = lvl
                best_pid = pid

        if best_pid is None or best_db < self.silence_floor_db:
            if self.holder_peer_id == peer_id and db < self.silence_floor_db and (ts - self.holder_updated_ms) > self.window_ms:
                self.holder_peer_id = None
                self.holder_db = -100.0
            return self.status(ts)

        if self.holder_peer_id is None:
            self.holder_peer_id = best_pid
            self.holder_db = best_db
            self.holder_updated_ms = ts
        elif self.holder_peer_id == peer_id:
            if db >= self.silence_floor_db:
                self.holder_db = db
                self.holder_updated_ms = ts
        else:
            # Troca o lock se o desafiante superar o detentor em pelo menos +delta_db (4 dB)
            # ou se o detentor já não enviou voz dentro da janela de 150 ms
            holder_recent = active_window.get(self.holder_peer_id)
            holder_current_db = holder_recent[0] if holder_recent else -100.0
            if best_pid != self.holder_peer_id and (
                holder_current_db < self.silence_floor_db
                or best_db >= (holder_current_db + self.delta_db)
            ):
                self.holder_peer_id = best_pid
                self.holder_db = best_db
                self.holder_updated_ms = ts

        return self.status(ts)

    def can_peer_speak(self, peer_id: str, now_ms: float | None = None) -> bool:
        ts = float(now_ms if now_ms is not None else time.time() * 1000.0)
        if self.holder_peer_id is None:
            return True
        if (ts - self.holder_updated_ms) > self.expire_ms:
            return True
        return self.holder_peer_id == peer_id

    def status(self, now_ms: float | None = None) -> dict[str, Any]:
        ts = float(now_ms if now_ms is not None else time.time() * 1000.0)
        active = bool(self.holder_peer_id and (ts - self.holder_updated_ms) <= self.expire_ms)
        return {
            "holder_peer_id": self.holder_peer_id if active else None,
            "holder_db": round(self.holder_db, 1) if active else None,
            "window_ms": self.window_ms,
            "delta_db": self.delta_db,
        }


class MeetRoom:
    def __init__(
        self,
        *,
        code: str,
        meeting_id: str,
        title: str,
        host_name: str,
    ) -> None:
        self.code = code
        self.meeting_id = meeting_id
        self.title = title or "Sala AURA Meet"
        self.host_name = host_name or "Anfitrião"
        self.created_at = datetime.now().isoformat(timespec="seconds")
        self.active = True
        self.participants: dict[str, dict[str, Any]] = {}
        self.arbitrator = SpeakerLockArbitrator()
        self.sockets: set[Any] = set()
        self.bundle: dict[str, Any] | None = None

    def add_participant(self, *, name: str, role: str = "", device: str = "PC", is_host: bool = False) -> dict[str, Any]:
        peer_id = f"peer_{uuid.uuid4().hex[:8]}"
        now_iso = datetime.now().isoformat(timespec="seconds")
        p = {
            "peer_id": peer_id,
            "name": (name or "Participante").strip(),
            "role": (role or "").strip(),
            "device": (device or "PC").strip(),
            "is_host": is_host,
            "joined_at": now_iso,
            "last_seen": now_iso,
            "db_level": -100.0,
        }
        self.participants[peer_id] = p
        return p

    def remove_participant(self, peer_id: str) -> bool:
        removed = self.participants.pop(peer_id, None)
        if self.arbitrator.holder_peer_id == peer_id:
            self.arbitrator.holder_peer_id = None
        return removed is not None

    def to_public_dict(self) -> dict[str, Any]:
        lock = self.arbitrator.status()
        holder_id = lock.get("holder_peer_id")
        holder_name = (self.participants.get(holder_id) or {}).get("name") if holder_id else None
        return {
            "code": self.code,
            "meeting_id": self.meeting_id,
            "title": self.title,
            "host_name": self.host_name,
            "created_at": self.created_at,
            "active": self.active,
            "participants": list(self.participants.values()),
            "participant_count": len(self.participants),
            "speaker_lock": {**lock, "holder_name": holder_name},
            "has_bundle": self.bundle is not None,
        }


# Registro em memória das salas AURA Meet ativas nesta sessão do servidor
_ROOMS: dict[str, MeetRoom] = {}


def create_meet_room(*, meeting_id: str, title: str, host_name: str = "Você") -> tuple[MeetRoom, dict[str, Any]]:
    # Reutiliza sala ativa se já houver uma aberta para esta reunião
    for existing in _ROOMS.values():
        if existing.active and existing.meeting_id == meeting_id:
            host = next((p for p in existing.participants.values() if p.get("is_host")), None)
            if not host:
                host = existing.add_participant(name=host_name, device="PC", is_host=True)
            return existing, host

    code = _gen_room_code()
    while code in _ROOMS:
        code = _gen_room_code()
    room = MeetRoom(code=code, meeting_id=meeting_id, title=title, host_name=host_name)
    host = room.add_participant(name=host_name, device="PC", is_host=True)
    _ROOMS[code] = room
    return room, host


def get_meet_room(code: str) -> MeetRoom | None:
    norm = (code or "").strip().upper()
    return _ROOMS.get(norm)


def list_meet_rooms() -> list[dict[str, Any]]:
    return [r.to_public_dict() for r in _ROOMS.values() if r.active]


def build_meeting_bundle(meeting: dict[str, Any], *, room_code: str = "") -> dict[str, Any]:
    """
    Constrói o pacote portátil MeetingBundle (Fase 7) para compartilhar entre instâncias AURA.
    Garante privacidade: NUNCA inclui `private_for_me`, `chat_history` privado ou segredos.
    """
    live = meeting.get("live_analysis") or {}
    minutes = meeting.get("final_minutes") or {}
    deliverables = meeting.get("deliverables") or {}

    clean_transcript = [
        {
            "id": s.get("id", ""),
            "time": s.get("time", ""),
            "offset_mmss": s.get("offset_mmss", ""),
            "offset_sec": s.get("offset_sec"),
            "speaker": s.get("speaker", "Participante"),
            "text": s.get("text", ""),
        }
        for s in (meeting.get("transcript") or [])
        if (s.get("text") or "").strip()
    ]

    participants_set: list[str] = []
    for raw_p in (meeting.get("participants") or "").split(","):
        p = raw_p.strip()
        if p and p not in participants_set:
            participants_set.append(p)
    for s in clean_transcript:
        spk = (s.get("speaker") or "").strip()
        if spk and spk not in participants_set and spk not in ("Sala", "Nota", "Destaque"):
            participants_set.append(spk)

    return {
        "bundle_version": "1.0",
        "protocol": "aura-meeting-bundle-v1",
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "room_code": room_code,
        "source_meeting_id": meeting.get("id", ""),
        "title": meeting.get("title", "Reunião AURA Meet"),
        "lens": meeting.get("lens", "geral"),
        "created_at": meeting.get("created_at", ""),
        "participants": participants_set,
        "summary": live.get("summary") or minutes.get("executive_summary") or "",
        "resolutions": live.get("resolutions") or minutes.get("resolutions") or [],
        "action_items": live.get("action_items") or minutes.get("action_items") or [],
        "topics": live.get("topics") or [],
        "ideas": live.get("ideas") or [],
        "final_minutes_markdown": minutes.get("markdown") or "",
        "deliverables": {
            k: v for k, v in deliverables.items() if k in ("flowchart", "raci", "followup")
        },
        "transcript": clean_transcript,
    }


def clear_all_meet_rooms() -> None:
    _ROOMS.clear()
