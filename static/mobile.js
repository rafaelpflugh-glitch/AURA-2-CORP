/* AURA Mobile — Rota dedicada 1-mão (Sala, Agenda, Atas) + Wake Lock + Fila Offline IndexedDB */

const $ = (id) => document.getElementById(id);

const mob = {
  token: "",
  meetings: [],
  currentMeeting: null,
  agenda: [],
  recording: false,
  startedAt: 0,
  timerHandle: null,
  audioCtx: null,
  stream: null,
  processor: null,
  wakeLock: null,
  overlapTail: new Int16Array(0),
  bufChunks: [],
  bufSamples: 0,
  hasSpeech: false,
  lastSpeechAt: 0,
  lastTailText: "",
  retryDelayMs: 2000,
  drainingQueue: false,
  retryTimer: null,
  activeReaderMeeting: null,
  ttsAudio: null,
};

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function mobToast(msg, type = "info") {
  const el = document.createElement("div");
  el.className = `mob-toast ${type}`;
  el.textContent = msg;
  $("mobToasts")?.appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

// ─── Token de Pareamento QR Code ─────────────────────────────────────────────

function initMobileToken() {
  const params = new URLSearchParams(window.location.search);
  const urlTok = (params.get("t") || "").trim();
  if (urlTok) {
    mob.token = urlTok;
    try { sessionStorage.setItem("aura_mobile_token", urlTok); } catch (_) {}
    // Remove ?t= da barra de endereço para privacidade visual
    try {
      const cleanUrl = window.location.pathname;
      window.history.replaceState({}, document.title, cleanUrl);
    } catch (_) {}
  } else {
    try { mob.token = sessionStorage.getItem("aura_mobile_token") || ""; } catch (_) {}
  }
}

async function mobApi(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (mob.token) headers.set("X-Mobile-Token", mob.token);
  const resp = await fetch(path, { ...options, headers });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.detail || `Erro HTTP ${resp.status}`);
  return data;
}

// ─── Screen Wake Lock (mantém tela acesa na mesa da reunião) ─────────────────

async function acquireWakeLock() {
  if (!("wakeLock" in navigator) || mob.wakeLock) return;
  try {
    mob.wakeLock = await navigator.wakeLock.request("screen");
    $("mobWakePill")?.classList.remove("hidden");
    mob.wakeLock.addEventListener("release", () => {
      mob.wakeLock = null;
      $("mobWakePill")?.classList.add("hidden");
    });
  } catch (_) {}
}

function releaseWakeLock() {
  if (mob.wakeLock) {
    mob.wakeLock.release().catch(() => {});
    mob.wakeLock = null;
  }
  $("mobWakePill")?.classList.add("hidden");
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && mob.recording) {
    acquireWakeLock();
  }
});

// ─── Fila Offline Persistente (IndexedDB + Backoff Exponencial) ──────────────

const IDB_NAME = "aura_mobile_offline_db";
const IDB_STORE = "audio_chunks";

function openQueueDb() {
  return new Promise((resolve, reject) => {
    if (!("indexedDB" in window)) { reject(new Error("Sem IndexedDB")); return; }
    const req = indexedDB.open(IDB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(IDB_STORE)) {
        db.createObjectStore(IDB_STORE, { keyPath: "id", autoIncrement: true });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function queuePutChunk(item) {
  try {
    const db = await openQueueDb();
    await new Promise((resolve, reject) => {
      const tx = db.transaction(IDB_STORE, "readwrite");
      tx.objectStore(IDB_STORE).add(item);
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
    });
    db.close();
  } catch (_) {}
  await updateQueueBadge();
}

async function queueGetAll() {
  try {
    const db = await openQueueDb();
    const items = await new Promise((resolve, reject) => {
      const tx = db.transaction(IDB_STORE, "readonly");
      const req = tx.objectStore(IDB_STORE).getAll();
      req.onsuccess = () => resolve(req.result || []);
      req.onerror = () => reject(req.error);
    });
    db.close();
    return items;
  } catch (_) {
    return [];
  }
}

async function queueDeleteById(id) {
  try {
    const db = await openQueueDb();
    await new Promise((resolve, reject) => {
      const tx = db.transaction(IDB_STORE, "readwrite");
      tx.objectStore(IDB_STORE).delete(id);
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
    });
    db.close();
  } catch (_) {}
  await updateQueueBadge();
}

async function updateQueueBadge() {
  const items = await queueGetAll();
  const badge = $("mobQueueBadge");
  if (badge) {
    badge.textContent = `${items.length} na fila`;
    badge.classList.toggle("hidden", items.length === 0);
  }
  const sub = $("mobNetStatus");
  if (sub) {
    if (!navigator.onLine) {
      sub.textContent = items.length ? `Offline · ${items.length} bloco(s) salvos` : "Offline · gravando localmente";
      sub.classList.add("offline");
    } else if (items.length > 0) {
      sub.textContent = `Sincronizando ${items.length} bloco(s)…`;
      sub.classList.remove("offline");
    } else {
      sub.textContent = "Online · Conectado ao PC";
      sub.classList.remove("offline");
    }
  }
}

async function drainOfflineQueue() {
  if (mob.drainingQueue) return;
  const items = await queueGetAll();
  if (!items.length) {
    mob.retryDelayMs = 2000;
    await updateQueueBadge();
    return;
  }
  if (!navigator.onLine) {
    scheduleQueueRetry();
    return;
  }

  mob.drainingQueue = true;
  try {
    for (const item of items) {
      const fd = new FormData();
      const wavBlob = new Blob([item.wavBuffer], { type: "audio/wav" });
      fd.append("file", wavBlob, "mobile_chunk.wav");
      fd.append("channel", "mic");
      fd.append("previous_tail", mob.lastTailText || "");
      if (item.offsetSec >= 0) fd.append("offset_sec", Number(item.offsetSec).toFixed(1));

      const res = await mobApi(`/api/meetings/${encodeURIComponent(item.meetingId)}/transcribe-chunk`, {
        method: "POST",
        body: fd,
      });
      await queueDeleteById(item.id);
      mob.retryDelayMs = 2000;

      if (!res.skipped && res.segment && mob.currentMeeting?.id === item.meetingId) {
        mob.currentMeeting.transcript = mob.currentMeeting.transcript || [];
        mob.currentMeeting.transcript.push(res.segment);
        mob.lastTailText = res.text || res.segment.text || "";
        renderMobileTranscript();
      }
    }
  } catch (_) {
    // Falha de rede: mantém na fila IndexedDB e agenda retentativa com backoff exponencial (2s..30s)
    scheduleQueueRetry();
  } finally {
    mob.drainingQueue = false;
    await updateQueueBadge();
  }
}

function scheduleQueueRetry() {
  clearTimeout(mob.retryTimer);
  const wait = mob.retryDelayMs;
  mob.retryDelayMs = Math.min(30000, Math.round(mob.retryDelayMs * 1.8));
  mob.retryTimer = setTimeout(() => drainOfflineQueue(), wait);
}

window.addEventListener("online", () => {
  mob.retryDelayMs = 2000;
  updateQueueBadge();
  drainOfflineQueue();
});
window.addEventListener("offline", updateQueueBadge);

// ─── Captação 16 kHz Mono WAV + VAD + Overlap 1,5 s ──────────────────────────

function downsampleTo16k(float32, inputRate) {
  const target = 16000;
  let samples = float32;
  if (inputRate !== target) {
    const ratio = inputRate / target;
    const len = Math.round(float32.length / ratio);
    samples = new Float32Array(len);
    let outIdx = 0;
    let inIdx = 0;
    while (outIdx < len) {
      const next = Math.round((outIdx + 1) * ratio);
      let sum = 0;
      let cnt = 0;
      for (let i = inIdx; i < next && i < float32.length; i++) { sum += float32[i]; cnt++; }
      samples[outIdx++] = cnt ? sum / cnt : 0;
      inIdx = next;
    }
  }
  const pcm16 = new Int16Array(samples.length);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return pcm16;
}

function concatInt16(list) {
  let n = 0;
  for (const a of list) n += a.length;
  const out = new Int16Array(n);
  let pos = 0;
  for (const a of list) { out.set(a, pos); pos += a.length; }
  return out;
}

function buildWavBuffer(int16) {
  const dataSize = int16.length * 2;
  const buf = new ArrayBuffer(44 + dataSize);
  const v = new DataView(buf);
  const str = (off, s) => { for (let i = 0; i < s.length; i++) v.setUint8(off + i, s.charCodeAt(i)); };
  str(0, "RIFF");
  v.setUint32(4, 36 + dataSize, true);
  str(8, "WAVE");
  str(12, "fmt ");
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true);
  v.setUint16(22, 1, true);
  v.setUint32(24, 16000, true);
  v.setUint32(28, 32000, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  str(36, "data");
  v.setUint32(40, dataSize, true);
  let off = 44;
  for (let i = 0; i < int16.length; i++) { v.setInt16(off, int16[i], true); off += 2; }
  return buf;
}

async function flushMobileChunk(force = false) {
  if (!mob.bufSamples || !mob.currentMeeting) return;
  const raw = concatInt16(mob.bufChunks);
  mob.bufChunks = [];
  mob.bufSamples = 0;

  const OVERLAP = 24000; // 1,5 s a 16 kHz
  const shouldSend = mob.hasSpeech && (raw.length >= 9600 || force);
  mob.hasSpeech = false;

  if (!shouldSend) {
    mob.overlapTail = raw.length > OVERLAP ? raw.slice(raw.length - OVERLAP) : raw;
    return;
  }

  const combined = mob.overlapTail.length ? concatInt16([mob.overlapTail, raw]) : raw;
  mob.overlapTail = raw.length > OVERLAP ? raw.slice(raw.length - OVERLAP) : raw;

  const wavBuffer = buildWavBuffer(combined);
  const offsetSec = mob.startedAt ? Math.max(0, (Date.now() - mob.startedAt) / 1000 - 2.0) : -1;

  await queuePutChunk({
    meetingId: mob.currentMeeting.id,
    wavBuffer,
    offsetSec,
    createdAt: Date.now(),
  });
  drainOfflineQueue();
}

async function startMobileRecording() {
  if (!mob.currentMeeting) {
    await createMobileMeeting();
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    const AC = window.AudioContext || window.webkitAudioContext;
    const ctx = new AC();
    const src = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    const silent = ctx.createGain();
    silent.gain.value = 0;
    src.connect(proc);
    proc.connect(silent);
    silent.connect(ctx.destination);

    mob.stream = stream;
    mob.audioCtx = ctx;
    mob.processor = proc;
    mob.recording = true;
    mob.startedAt = Date.now();
    mob.bufChunks = [];
    mob.bufSamples = 0;
    mob.overlapTail = new Int16Array(0);
    mob.hasSpeech = false;

    await acquireWakeLock();

    proc.onaudioprocess = (e) => {
      if (!mob.recording) return;
      const input = e.inputBuffer.getChannelData(0);
      let sq = 0;
      for (let i = 0; i < input.length; i += 2) sq += input[i] * input[i];
      const rms = Math.sqrt(sq / Math.max(1, input.length / 2));
      const pct = Math.min(100, Math.round(rms * 420));
      if ($("mobVuFill")) $("mobVuFill").style.width = `${pct}%`;

      const pcm16 = downsampleTo16k(input, ctx.sampleRate);
      const now = Date.now();
      if (rms >= 0.011) {
        mob.hasSpeech = true;
        mob.lastSpeechAt = now;
      }
      mob.bufChunks.push(pcm16);
      mob.bufSamples += pcm16.length;

      if (!mob.hasSpeech && mob.bufSamples > 14400) {
        const flat = concatInt16(mob.bufChunks);
        const keep = flat.slice(Math.max(0, flat.length - 9600));
        mob.bufChunks = [keep];
        mob.bufSamples = keep.length;
        return;
      }
      if (mob.hasSpeech) {
        const pauseOk = mob.bufSamples >= 35200 && (now - mob.lastSpeechAt) >= 1150;
        const maxOk = mob.bufSamples >= 192000; // 12s
        if (pauseOk || maxOk) flushMobileChunk(false);
      }
    };

    $("btnMobRecord")?.classList.add("recording");
    if ($("mobRecordLabel")) $("mobRecordLabel").textContent = "Parar Gravação";
    $("mobRecDot")?.classList.add("live");
    if ($("mobLiveState")) $("mobLiveState").textContent = "Ouvindo (VAD + 16 kHz)";

    clearInterval(mob.timerHandle);
    mob.timerHandle = setInterval(() => {
      const sec = Math.floor((Date.now() - mob.startedAt) / 1000);
      const mm = String(Math.floor(sec / 60)).padStart(2, "0");
      const ss = String(sec % 60).padStart(2, "0");
      if ($("mobTimer")) $("mobTimer").textContent = `${mm}:${ss}`;
    }, 1000);
  } catch (err) {
    mobToast("Permita o microfone no navegador do celular.", "error");
  }
}

async function stopMobileRecording() {
  if (!mob.recording) return;
  mob.recording = false;
  clearInterval(mob.timerHandle);
  mob.timerHandle = null;
  await flushMobileChunk(true);

  if (mob.processor) { try { mob.processor.disconnect(); } catch (_) {} mob.processor = null; }
  if (mob.audioCtx) { try { mob.audioCtx.close(); } catch (_) {} mob.audioCtx = null; }
  if (mob.stream) { mob.stream.getTracks().forEach((t) => t.stop()); mob.stream = null; }
  releaseWakeLock();

  $("btnMobRecord")?.classList.remove("recording");
  if ($("mobRecordLabel")) $("mobRecordLabel").textContent = "Iniciar Gravação na Sala";
  $("mobRecDot")?.classList.remove("live");
  if ($("mobVuFill")) $("mobVuFill").style.width = "0%";
  if ($("mobLiveState")) $("mobLiveState").textContent = "Pronto na mesa";
}

// ─── Renderização: Sala, Agenda e Atas ───────────────────────────────────────

function renderMobileTranscript() {
  const feed = $("mobTranscriptFeed");
  if (!feed) return;
  const segs = mob.currentMeeting?.transcript || [];
  if (!segs.length) {
    feed.innerHTML = `<div class="mob-empty">Toque no botão abaixo para começar a escutar a reunião na mesa.<br/><br/>Se o Wi-Fi cair, o áudio fica salvo na fila offline do celular e sincroniza sozinho.</div>`;
    return;
  }
  feed.innerHTML = segs
    .map((s) => {
      const ts = s.offset_mmss ? `[${s.offset_mmss}]` : (s.time || "");
      return `
      <div class="mob-seg-card ${s.source === "marker" ? "is-mark" : ""}">
        <div class="mob-seg-head">
          <button type="button" class="mob-spk-btn" data-rename-spk="${escapeHtml(s.speaker || "Sala")}">${escapeHtml(s.speaker || "Sala")}</button>
          <span>${escapeHtml(ts)}</span>
        </div>
        <div class="mob-seg-text">${escapeHtml(s.text)}</div>
      </div>`;
    })
    .join("");
  feed.querySelectorAll("[data-rename-spk]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const oldName = btn.dataset.renameSpk;
      const next = prompt(`Renomear "${oldName}" em toda a reunião para:`, oldName);
      if (!next || next.trim() === oldName || !mob.currentMeeting) return;
      try {
        const res = await mobApi(`/api/meetings/${mob.currentMeeting.id}/rename-speaker`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ old_name: oldName, new_name: next.trim() }),
        });
        mob.currentMeeting = res.meeting;
        renderMobileTranscript();
        mobToast(`Renomeado para "${next.trim()}"!`, "success");
      } catch (err) { mobToast(err.message, "error"); }
    });
  });
  feed.scrollTop = feed.scrollHeight;
}

async function refreshMobileMeetings(keepId = null) {
  try {
    mob.meetings = await mobApi("/api/meetings");
    const sel = $("mobMeetingSelect");
    if (sel) {
      sel.innerHTML = mob.meetings
        .map((m) => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.title)}</option>`)
        .join("");
    }
    const targetId = keepId || mob.currentMeeting?.id || mob.meetings[0]?.id;
    if (targetId) {
      if (sel) sel.value = targetId;
      mob.currentMeeting = await mobApi(`/api/meetings/${encodeURIComponent(targetId)}`);
      renderMobileTranscript();
    } else {
      await createMobileMeeting();
    }
    renderMobileAtasList();
  } catch (err) {
    mobToast(err.message, "error");
  }
}

async function createMobileMeeting() {
  if (mob.recording) await stopMobileRecording();
  const created = await mobApi("/api/meetings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: "", mode: "presencial", participants: "" }),
  });
  mob.currentMeeting = created;
  mob.lastTailText = "";
  await refreshMobileMeetings(created.id);
  mobToast("Nova sala criada!", "success");
}

async function refreshMobileAgenda() {
  try {
    mob.agenda = await mobApi("/api/agenda");
    const list = $("mobAgendaList");
    if (!list) return;
    const open = mob.agenda.filter((i) => !i.done);
    const items = open.length ? open : mob.agenda.slice(0, 10);
    if (!items.length) {
      list.innerHTML = `<div class="mob-empty">Agenda livre! Digite ou fale acima para agendar um compromisso ou lembrete.</div>`;
      return;
    }
    list.innerHTML = items
      .map((it) => {
        const tone = it.kind === "prazo" ? "tone-warn" : it.kind === "lembrete" ? "tone-ok" : "";
        const dt = (it.date || "").split("-").reverse().slice(0, 2).join("/");
        return `
        <div class="mob-card ${tone} ${it.done ? "done" : ""}">
          <input type="checkbox" data-ag-id="${escapeHtml(it.id)}" ${it.done ? "checked" : ""} />
          <div class="mob-card-body">
            <div class="mob-card-title">${escapeHtml(it.title)}</div>
            <div class="mob-card-meta">${escapeHtml(dt)}${it.time ? ` · ${escapeHtml(it.time)}` : ""}${it.participants ? ` · ${escapeHtml(it.participants)}` : ""}</div>
          </div>
        </div>`;
      })
      .join("");
    list.querySelectorAll("[data-ag-id]").forEach((chk) => {
      chk.addEventListener("change", async () => {
        await mobApi(`/api/agenda/${encodeURIComponent(chk.dataset.agId)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ done: chk.checked }),
        });
        await refreshMobileAgenda();
      });
    });
  } catch (_) {}
}

function renderSimpleMd(md) {
  return escapeHtml(md || "")
    .replace(/^### (.+)$/gm, "<h3>$1</h3>")
    .replace(/^## (.+)$/gm, "<h2>$1</h2>")
    .replace(/^# (.+)$/gm, "<h1>$1</h1>")
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/^- (.+)$/gm, "<li>$1</li>")
    .replace(/\r?\n/g, "<br/>");
}

function renderMobileAtasList() {
  const host = $("mobAtasList");
  if (!host) return;
  if (!mob.meetings.length) {
    host.innerHTML = `<div class="mob-empty">Nenhuma reunião registrada ainda.</div>`;
    return;
  }
  host.innerHTML = mob.meetings
    .map((m) => {
      const dt = (m.created_at || "").slice(0, 10).split("-").reverse().join("/");
      return `
      <button type="button" class="mob-ata-item ${m.has_minutes ? "has-min" : ""}" data-open-ata="${escapeHtml(m.id)}">
        <div class="mob-card-title">${escapeHtml(m.title)}</div>
        <div class="mob-card-meta">${escapeHtml(dt)} · ${m.has_minutes ? "Ata Executiva pronta" : "Sem ata gerada"}</div>
      </button>`;
    })
    .join("");
  host.querySelectorAll("[data-open-ata]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const m = await mobApi(`/api/meetings/${encodeURIComponent(btn.dataset.openAta)}`);
      mob.activeReaderMeeting = m;
      $("mobAtasList").classList.add("hidden");
      $("mobAtaReader").classList.remove("hidden");
      const md = m.final_minutes?.markdown || "";
      $("mobAtaContent").innerHTML = md
        ? renderSimpleMd(md)
        : `<div class="mob-empty">Esta reunião ainda não tem Ata gerada.<br/><br/>Volte na aba <strong>Sala</strong> e toque em <strong>📄 Gerar Ata</strong>.</div>`;
    });
  });
}

function switchMobTab(tab) {
  document.querySelectorAll("[data-mob-tab]").forEach((b) => b.classList.toggle("active", b.dataset.mobTab === tab));
  $("mobViewSala").classList.toggle("active", tab === "sala");
  $("mobViewAgenda").classList.toggle("active", tab === "agenda");
  $("mobViewAtas").classList.toggle("active", tab === "atas");
  if (tab === "agenda") refreshMobileAgenda();
  if (tab === "atas") {
    $("mobAtasList").classList.remove("hidden");
    $("mobAtaReader").classList.add("hidden");
    refreshMobileMeetings(mob.currentMeeting?.id);
  }
}

function bindMobileEvents() {
  document.querySelectorAll("[data-mob-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchMobTab(btn.dataset.mobTab));
  });
  $("btnMobNewMeeting")?.addEventListener("click", createMobileMeeting);
  $("mobMeetingSelect")?.addEventListener("change", async (e) => {
    if (mob.recording) await stopMobileRecording();
    mob.currentMeeting = await mobApi(`/api/meetings/${encodeURIComponent(e.target.value)}`);
    renderMobileTranscript();
  });
  $("btnMobRecord")?.addEventListener("click", () => {
    if (mob.recording) stopMobileRecording();
    else startMobileRecording();
  });
  $("btnMobMark")?.addEventListener("click", async () => {
    if (!mob.currentMeeting) return;
    try {
      const res = await mobApi(`/api/meetings/${mob.currentMeeting.id}/transcript`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ speaker: "Destaque", text: "★ Momento importante marcado pelo celular", source: "marker" }),
      });
      mob.currentMeeting.transcript.push(res.segment);
      renderMobileTranscript();
      mobToast("Momento marcado!", "success");
    } catch (err) { mobToast(err.message, "error"); }
  });
  $("mobCameraInput")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    mobToast("Enviando foto para o PC (Visão AURA + Ctrl+V)…", "info");
    const fd = new FormData();
    fd.append("file", file);
    try {
      await mobApi(`/api/aura/upload?meeting_id=${encodeURIComponent(mob.currentMeeting?.id || "")}`, {
        method: "POST",
        body: fd,
      });
      mobToast("Foto enviada e lida no PC!", "success");
    } catch (err) { mobToast(err.message, "error"); }
  });
  $("btnMobGenMinutes")?.addEventListener("click", async () => {
    if (!mob.currentMeeting) return;
    if (mob.recording) await stopMobileRecording();
    mobToast("Gerando Ata Executiva…", "info");
    try {
      const min = await mobApi(`/api/meetings/${mob.currentMeeting.id}/minutes`, { method: "POST" });
      mob.currentMeeting.final_minutes = min;
      mobToast("Ata Executiva pronta!", "success");
      switchMobTab("atas");
    } catch (err) { mobToast(err.message, "error"); }
  });
  $("mobAgendaForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const inp = $("mobAgendaInput");
    const txt = (inp?.value || "").trim();
    if (!txt) return;
    inp.value = "";
    try {
      await mobApi("/api/assistant/command", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: txt }),
      });
      await refreshMobileAgenda();
      mobToast("Agenda atualizada!", "success");
    } catch (err) { mobToast(err.message, "error"); }
  });
  $("btnMobAtaBack")?.addEventListener("click", () => {
    if (mob.ttsAudio) { try { mob.ttsAudio.pause(); } catch (_) {} mob.ttsAudio = null; }
    $("mobAtaReader").classList.add("hidden");
    $("mobAtasList").classList.remove("hidden");
  });
  $("btnMobAtaShare")?.addEventListener("click", async () => {
    const md = mob.activeReaderMeeting?.final_minutes?.markdown || "";
    if (!md) return;
    if (navigator.share) {
      await navigator.share({ title: mob.activeReaderMeeting.title || "Ata CPA", text: md }).catch(() => {});
    } else {
      await navigator.clipboard.writeText(md);
      mobToast("Ata copiada!", "success");
    }
  });
  $("btnMobAtaSpeak")?.addEventListener("click", async () => {
    if (mob.ttsAudio) {
      mob.ttsAudio.pause();
      mob.ttsAudio = null;
      $("btnMobAtaSpeak").textContent = "🔊 Ouvir";
      return;
    }
    const md = mob.activeReaderMeeting?.final_minutes?.markdown || "";
    if (!md) return;
    $("btnMobAtaSpeak").textContent = "…";
    try {
      const headers = new Headers({ "Content-Type": "application/json" });
      if (mob.token) headers.set("X-Mobile-Token", mob.token);
      const resp = await fetch("/api/tts/synthesize", {
        method: "POST",
        headers,
        body: JSON.stringify({ text: md.slice(0, 1400) }),
      });
      if ((resp.headers.get("content-type") || "").includes("audio/")) {
        const blob = await resp.blob();
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        mob.ttsAudio = audio;
        $("btnMobAtaSpeak").textContent = "■ Parar";
        audio.onended = () => {
          URL.revokeObjectURL(url);
          mob.ttsAudio = null;
          $("btnMobAtaSpeak").textContent = "🔊 Ouvir";
        };
        audio.play();
      } else {
        $("btnMobAtaSpeak").textContent = "🔊 Ouvir";
      }
    } catch (_) {
      $("btnMobAtaSpeak").textContent = "🔊 Ouvir";
    }
  });
}

async function bootMobile() {
  initMobileToken();
  bindMobileEvents();
  await updateQueueBadge();
  await Promise.all([refreshMobileMeetings(), refreshMobileAgenda()]);
  drainOfflineQueue();
}

bootMobile();
