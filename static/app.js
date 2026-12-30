/* CPA Copilot — Interface Minimalista com Recursos Corporativos */

const LENS_SHORT_NAMES = {
  solucoes_digitais: "Soluções Digitais",
  qualidade_processos: "Qualidade & Processos",
  executiva: "Executiva",
  comercial: "Comercial",
  geral: "Geral",
};

const RESOLUTION_CYCLE = {
  aprovada: "pendente",
  pendente: "revisitar",
  revisitar: "aprovada",
};

const state = {
  meetings: [],
  vaults: [],
  activeVaultId: "geral",
  pendingUnlockVaultId: null,
  agenda: [],
  sharepoint: null,
  auraHome: null,
  clips: [],
  activeView: "aura", // aura | meetings | agenda | sharepoint
  agendaFilter: "upcoming", // upcoming | today | done | all | date
  selectedDate: null,
  calCursor: new Date(),
  editingAgendaId: null,
  pendingAgendaMeetingId: null,
  currentMeeting: null,
  config: null,
  audioSource: "mic",
  selectedMicId: "",
  isListening: false,
  audioCtx: null,
  mediaStreams: [],
  processorNode: null,
  mediaRecorder: null,
  recordedChunks: [],
  ws: null,
  speechRec: null,
  micTestStream: null,
  micTestRaf: null,
  autoAnalyzeTimer: null,
  segmentsAtLastAnalysis: 0,
  analyzing: false,
  transcriptFilter: "",
  authEnabled: false,
  booted: false,
  deferredInstallPrompt: null,
  forceFullMeetingView: false,
  liveRecStartedAt: null,
  liveRecTimerHandle: null,
  vadCaptures: [],
  chunkUploadQueue: Promise.resolve(),
  channelTails: {},
};

const $ = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function toast(msg, type = "info") {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  $("toastContainer").appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

function setStatus(text, mode = "idle") {
  if (state._busyTimer) {
    clearInterval(state._busyTimer);
    state._busyTimer = null;
  }
  $("statusText").textContent = text;
  const dot = $("statusDot");
  const eq = $("eqBars");
  dot.className = "status-dot";
  if (mode !== "idle") dot.classList.add(mode);
  if (eq) {
    const isLive = mode === "live";
    eq.classList.toggle("hidden", !isLive);
    dot.classList.toggle("hidden", isLive);
  }

  if (mode === "busy") {
    const start = Date.now();
    state._busyTimer = setInterval(() => {
      const sec = Math.floor((Date.now() - start) / 1000);
      if (sec >= 2) $("statusText").textContent = `${text} (${sec}s)`;
    }, 1000);
  }
}

async function api(path, options = {}) {
  const resp = await fetch(path, options);
  const data = await resp.json().catch(() => ({}));
  if (resp.status === 401 && data.auth_required) {
    showLoginOverlay();
    throw new Error(data.detail || "Sessão expirada. Faça login novamente.");
  }
  if (!resp.ok) throw new Error(data.detail || `Erro HTTP ${resp.status}`);
  return data;
}

// Renderizador seguro de Markdown para a Ata Final
function renderMarkdown(md) {
  const lines = escapeHtml(md || "").split(/\r?\n/);
  let html = "";
  let inList = false;
  let inTable = false;

  const inline = (t) =>
    t
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\*(.+?)\*/g, "<em>$1</em>")
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\[(\d{2}:\d{2})\]/g, '<button type="button" class="ts-jump-btn" data-jump-ts="$1" title="Ir para este momento na transcrição">$1</button>');

  const closeBlocks = () => {
    if (inList) { html += "</ul>"; inList = false; }
    if (inTable) { html += "</tbody></table>"; inTable = false; }
  };

  for (const rawLine of lines) {
    const raw = rawLine.trim();
    if (!raw) { closeBlocks(); continue; }

    if (raw.startsWith("|") && raw.endsWith("|")) {
      const cells = raw.slice(1, -1).split("|").map((c) => c.trim());
      if (cells.every((c) => /^:?-+:?$/.test(c))) continue;
      if (!inTable) {
        if (inList) { html += "</ul>"; inList = false; }
        inTable = true;
        html += "<table><thead><tr>" + cells.map((c) => `<th>${inline(c)}</th>`).join("") + "</tr></thead><tbody>";
      } else {
        html += "<tr>" + cells.map((c) => `<td>${inline(c)}</td>`).join("") + "</tr>";
      }
      continue;
    }

    if (inTable) { html += "</tbody></table>"; inTable = false; }

    if (raw.startsWith("### ")) { closeBlocks(); html += `<h3>${inline(raw.slice(4))}</h3>`; }
    else if (raw.startsWith("## ")) { closeBlocks(); html += `<h2>${inline(raw.slice(3))}</h2>`; }
    else if (raw.startsWith("# ")) { closeBlocks(); html += `<h1>${inline(raw.slice(2))}</h1>`; }
    else if (/^[-*]\s+/.test(raw)) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${inline(raw.replace(/^[-*]\s+/, ""))}</li>`;
    } else {
      closeBlocks();
      html += `<p>${inline(raw)}</p>`;
    }
  }
  closeBlocks();
  return html;
}

// ─── Inicialização, PWA & Autenticação Opcional ─────────────────────────────

function initPwa() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    state.deferredInstallPrompt = e;
    const btn = $("btnInstallPwa");
    if (btn) btn.classList.remove("hidden");
  });
  window.addEventListener("appinstalled", () => {
    state.deferredInstallPrompt = null;
    const btn = $("btnInstallPwa");
    if (btn) btn.classList.add("hidden");
    toast("AURA 2 CORP instalado como aplicativo!", "success");
  });
}

function showLoginOverlay(msg = "") {
  const overlay = $("loginOverlay");
  const errEl = $("loginError");
  if (!overlay) return;
  if (msg) {
    errEl.textContent = msg;
    errEl.classList.remove("hidden");
  } else {
    errEl.classList.add("hidden");
  }
  overlay.classList.remove("hidden");
  setTimeout(() => $("loginPassword")?.focus(), 60);
}

function hideLoginOverlay() {
  const overlay = $("loginOverlay");
  if (overlay) overlay.classList.add("hidden");
  const errEl = $("loginError");
  if (errEl) errEl.classList.add("hidden");
  const pwd = $("loginPassword");
  if (pwd) pwd.value = "";
}

async function bootAppData() {
  if (state.booted) return;
  state.booted = true;
  await loadAppConfig();
  await refreshVaults();
  await Promise.all([refreshMeetingsList(), refreshAgenda(), refreshSharePoint(), refreshAuraHome()]);

  if (state.meetings.length > 0) {
    state.currentMeeting = await api(`/api/meetings/${state.meetings[0].id}`).catch(() => null);
    if (state.currentMeeting) renderCurrentMeeting();
  }
  switchMainView("aura");
  setInterval(updateUpcomingReminder, 25000);
  setInterval(() => refreshSharePoint(true), 45000);
}

async function init() {
  initPwa();
  initTooltips();
  bindEvents();

  const loginForm = $("loginForm");
  if (loginForm) {
    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const pwd = ($("loginPassword")?.value || "").trim();
      if (!pwd) return;
      const btn = $("btnLoginSubmit");
      if (btn) btn.disabled = true;
      try {
        await api("/api/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ password: pwd }),
        });
        hideLoginOverlay();
        $("btnLogout")?.classList.remove("hidden");
        await bootAppData();
        toast("Acesso liberado.", "success");
      } catch (err) {
        showLoginOverlay(err.message || "Senha incorreta.");
      } finally {
        if (btn) btn.disabled = false;
      }
    });
  }

  try {
    const auth = await api("/api/auth/status");
    state.authEnabled = Boolean(auth.auth_enabled);
    if (state.authEnabled && !auth.authenticated) {
      showLoginOverlay();
      return;
    }
    if (state.authEnabled) {
      $("btnLogout")?.classList.remove("hidden");
    }
  } catch {
    // segue fluxo normal se offline
  }

  await bootAppData();
}

// ─── Tooltips discretos ao passar o mouse ────────────────────────────────────

function initTooltips() {
  const tipEl = $("floatingTip");
  if (!tipEl) return;

  let showTimer = null;
  let activeTarget = null;

  const hide = () => {
    clearTimeout(showTimer);
    activeTarget = null;
    tipEl.classList.remove("visible");
    tipEl.classList.add("hidden");
  };

  const position = (target) => {
    const rect = target.getBoundingClientRect();
    tipEl.classList.remove("hidden");
    const tipRect = tipEl.getBoundingClientRect();
    const gap = 8;

    let top = rect.bottom + gap;
    if (top + tipRect.height > window.innerHeight - 10) {
      top = Math.max(8, rect.top - tipRect.height - gap);
    }

    let left = rect.left + rect.width / 2 - tipRect.width / 2;
    left = Math.max(10, Math.min(left, window.innerWidth - tipRect.width - 10));

    tipEl.style.top = `${Math.round(top)}px`;
    tipEl.style.left = `${Math.round(left)}px`;
  };

  document.addEventListener("mouseover", (e) => {
    const target = e.target.closest("[data-tip], [title]");
    if (!target || target === activeTarget) return;

    // Migra title nativo para data-tip para evitar o balão padrão feio do Windows
    if (target.hasAttribute("title") && !target.hasAttribute("data-tip")) {
      const t = target.getAttribute("title");
      if (t) target.setAttribute("data-tip", t);
      target.removeAttribute("title");
    } else if (target.hasAttribute("title")) {
      target.removeAttribute("title");
    }

    const text = (target.getAttribute("data-tip") || "").trim();
    if (!text) return;

    clearTimeout(showTimer);
    activeTarget = target;
    showTimer = setTimeout(() => {
      if (activeTarget !== target) return;
      tipEl.textContent = text;
      position(target);
      requestAnimationFrame(() => tipEl.classList.add("visible"));
    }, 320);
  });

  document.addEventListener("mouseout", (e) => {
    if (!activeTarget) return;
    const related = e.relatedTarget;
    if (related && activeTarget.contains(related)) return;
    hide();
  });

  document.addEventListener("mousedown", hide);
  document.addEventListener("scroll", hide, true);
  window.addEventListener("blur", hide);
}

async function syncDynamicLensDropdowns(lenses) {
  const list = Array.isArray(lenses) && lenses.length ? lenses : [];
  if (!list.length) return;
  for (const selId of ["meetingLensSelect", "agLens", "newVaultLens"]) {
    const sel = $(selId);
    if (!sel) continue;
    const prev = sel.value;
    sel.innerHTML = list
      .map((l) => `<option value="${escapeHtml(l.id)}">${escapeHtml(l.label)}</option>`)
      .join("");
    if (prev && list.some((l) => l.id === prev)) {
      sel.value = prev;
    }
  }
}

async function loadAppConfig() {
  const [cfg, prefs] = await Promise.all([
    api("/api/config"),
    api("/api/preferences").catch(() => null),
  ]);
  state.config = cfg;
  state.preferences = prefs;
  const presetLabels = {
    free_optimized: "Grátis",
    max_precision: "Precisão",
    balanced: "Equilibrado",
    local_only: "100% Local",
    custom: "4 Slots",
  };
  const fallbackLabels = { gemini: "Gemini", claude: "Claude", openai_compat: "Local" };
  const activePreset = prefs?.ai?.preset;
  $("providerLabel").textContent =
    (activePreset && presetLabels[activePreset]) ||
    fallbackLabels[state.config.ai_provider] ||
    state.config.ai_provider;
  if (prefs?.lenses) {
    syncDynamicLensDropdowns(prefs.lenses);
  }
}

// ─── Cofres Corporativos (Isolamento por Setor & AES-256-GCM) ────────────────

function getActiveVault() {
  return state.vaults.find((v) => v.id === state.activeVaultId) || state.vaults[0] || { id: "geral", name: "Geral CPA", encrypted: false, locked: false };
}

function vaultLockIconSvg(locked, encrypted) {
  if (locked) {
    return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>`;
  }
  if (encrypted) {
    return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>`;
  }
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="10" rx="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/></svg>`;
}

async function refreshVaults() {
  state.vaults = await api("/api/vaults");
  if (!state.vaults.some((v) => v.id === state.activeVaultId)) {
    state.activeVaultId = "geral";
  }
  const active = getActiveVault();
  if (active.locked) {
    state.activeVaultId = "geral";
  }
  renderVaultSelector();
  renderMoveVaultSelect();
}

function renderVaultSelector() {
  const active = getActiveVault();
  const picker = $("btnVaultPicker");
  if (picker) {
    picker.classList.toggle("encrypted", Boolean(active.encrypted));
  }
  if ($("vaultActiveName")) $("vaultActiveName").textContent = active.name;
  if ($("vaultActiveIcon")) $("vaultActiveIcon").innerHTML = vaultLockIconSvg(active.locked, active.encrypted);
  if ($("vaultActiveAes")) $("vaultActiveAes").classList.toggle("hidden", !active.encrypted);
  if ($("btnLockCurrentVault")) $("btnLockCurrentVault").classList.toggle("hidden", !(active.encrypted && !active.locked));

  const listEl = $("vaultDropdownList");
  if (!listEl) return;
  listEl.innerHTML = "";
  for (const v of state.vaults) {
    const btn = document.createElement("button");
    btn.className =
      "dropdown-item vault-opt" +
      (v.id === state.activeVaultId ? " active" : "") +
      (v.encrypted ? " is-encrypted" : "") +
      (v.locked ? " is-locked" : "");
    const statusLabel = v.locked ? "Trancado" : v.encrypted ? `AES · ${v.meeting_count}` : `${v.meeting_count}`;
    btn.innerHTML = `
      <span class="vault-opt-left">
        ${vaultLockIconSvg(v.locked, v.encrypted)}
        <span class="vault-opt-name">${escapeHtml(v.name)}</span>
      </span>
      <span class="vault-opt-meta">${statusLabel}</span>
    `;
    btn.addEventListener("click", () => {
      $("vaultDropdown").classList.add("hidden");
      selectVault(v.id);
    });
    listEl.appendChild(btn);
  }
}

function renderMoveVaultSelect() {
  const sel = $("moveMeetingVaultSelect");
  if (!sel) return;
  const currentVid = state.currentMeeting?.vault_id || state.activeVaultId || "geral";
  sel.innerHTML = state.vaults
    .filter((v) => !v.locked)
    .map((v) => `<option value="${escapeHtml(v.id)}" ${v.id === currentVid ? "selected" : ""}>${escapeHtml(v.name)}${v.encrypted ? " (AES-256)" : ""}</option>`)
    .join("");
}

async function selectVault(vaultId) {
  const v = state.vaults.find((x) => x.id === vaultId);
  if (!v) return;
  if (v.locked) {
    openVaultUnlockModal(v);
    return;
  }
  state.activeVaultId = v.id;
  renderVaultSelector();
  await refreshMeetingsList();
  if (state.activeView === "aura") {
    state.currentMeeting = state.meetings.length > 0 ? await api(`/api/meetings/${state.meetings[0].id}`).catch(() => null) : null;
    await refreshAuraHome();
  } else if (state.meetings.length > 0) {
    await selectMeeting(state.meetings[0].id);
  } else {
    state.currentMeeting = null;
    await createNewMeeting();
  }
  toast(`Cofre ativo: ${v.name}${v.encrypted ? " (AES-256-GCM)" : ""}`, "info");
}

function openVaultUnlockModal(vault) {
  state.pendingUnlockVaultId = vault.id;
  $("vaultUnlockTitle").textContent = `Desbloquear "${vault.name}"`;
  $("vaultUnlockPassword").value = "";
  $("vaultUnlockError").classList.add("hidden");
  $("vaultUnlockModal").classList.remove("hidden");
  setTimeout(() => $("vaultUnlockPassword")?.focus(), 50);
}

async function lockCurrentVault() {
  const active = getActiveVault();
  if (!active || !active.encrypted) return;
  await api(`/api/vaults/${active.id}/lock`, { method: "POST" });
  state.activeVaultId = "geral";
  await refreshVaults();
  await refreshMeetingsList();
  if (state.meetings.length > 0) {
    await selectMeeting(state.meetings[0].id);
  } else {
    await createNewMeeting();
  }
  toast(`Cofre "${active.name}" trancado. Chave AES-256 removida da memória.`, "success");
}

async function openVaultManagerModal() {
  await refreshVaults();
  renderVaultManagerList();
  $("newVaultName").value = "";
  $("newVaultPassword").value = "";
  $("newVaultEncrypted").checked = false;
  $("newVaultPwdWrap").classList.add("hidden");
  $("vaultManagerModal").classList.remove("hidden");
}

function renderVaultManagerList() {
  const box = $("vaultManagerList");
  if (!box) return;
  box.innerHTML = "";

  for (const v of state.vaults) {
    const row = document.createElement("div");
    row.className = "vault-row";
    const pill = v.locked
      ? `<span class="vault-pill locked">AES-256 · Trancado</span>`
      : v.encrypted
      ? `<span class="vault-pill enc">AES-256 · Destrancado</span>`
      : `<span class="vault-pill">Aberto</span>`;

    row.innerHTML = `
      <div class="vault-row-info">
        <div class="vault-row-title">${escapeHtml(v.name)} ${pill}</div>
        <div class="vault-row-desc">${escapeHtml(v.description || "Cofre isolado")} · ${v.meeting_count} reunião(ões)</div>
      </div>
      <div class="vault-row-actions"></div>
    `;
    const actions = row.querySelector(".vault-row-actions");

    if (!v.encrypted && !v.system) {
      const btnEnc = document.createElement("button");
      btnEnc.className = "btn btn-subtle";
      btnEnc.textContent = "Ativar AES-256";
      btnEnc.addEventListener("click", async () => {
        const pwd = prompt(`Defina uma senha (mín. 4 caracteres) para criptografar o cofre "${v.name}" com AES-256-GCM:`);
        if (!pwd) return;
        try {
          const res = await api(`/api/vaults/${v.id}/encrypt`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ password: pwd }),
          });
          await refreshVaults();
          renderVaultManagerList();
          if (state.currentMeeting?.vault_id === v.id) {
            state.currentMeeting.encrypted = true;
            renderLensChip();
          }
          toast(`Cofre "${v.name}" criptografado (AES-256-GCM)! ${res.encrypted_meetings} reunião(ões) protegida(s).`, "success");
        } catch (err) {
          toast(err.message, "error");
        }
      });
      actions.appendChild(btnEnc);
    }

    if (v.encrypted && !v.locked) {
      const btnLock = document.createElement("button");
      btnLock.className = "btn btn-subtle";
      btnLock.textContent = "Trancar";
      btnLock.addEventListener("click", async () => {
        await api(`/api/vaults/${v.id}/lock`, { method: "POST" });
        if (state.activeVaultId === v.id) {
          state.activeVaultId = "geral";
          await refreshVaults();
          await refreshMeetingsList();
          if (state.meetings.length) await selectMeeting(state.meetings[0].id);
        } else {
          await refreshVaults();
        }
        renderVaultManagerList();
        toast(`Cofre "${v.name}" trancado.`, "info");
      });
      actions.appendChild(btnLock);
    }

    if (v.locked) {
      const btnUnl = document.createElement("button");
      btnUnl.className = "btn btn-primary";
      btnUnl.textContent = "Destrancar";
      btnUnl.addEventListener("click", () => {
        $("vaultManagerModal").classList.add("hidden");
        openVaultUnlockModal(v);
      });
      actions.appendChild(btnUnl);
    }

    if (!v.system && v.meeting_count === 0) {
      const btnDel = document.createElement("button");
      btnDel.className = "btn btn-subtle";
      btnDel.textContent = "Excluir";
      btnDel.addEventListener("click", async () => {
        if (!confirm(`Remover o cofre "${v.name}"?`)) return;
        try {
          await api(`/api/vaults/${v.id}`, { method: "DELETE" });
          if (state.activeVaultId === v.id) state.activeVaultId = "geral";
          await refreshVaults();
          renderVaultManagerList();
          await refreshMeetingsList();
          toast(`Cofre "${v.name}" removido.`, "info");
        } catch (err) {
          toast(err.message, "error");
        }
      });
      actions.appendChild(btnDel);
    }

    box.appendChild(row);
  }
}

async function inspectCurrentMeetingEncryption() {
  if (!state.currentMeeting) return;
  try {
    const info = await api(`/api/meetings/${state.currentMeeting.id}/disk-preview`);
    const body = $("diskAuditBody");
    if (info.encrypted) {
      body.innerHTML = `
        <p class="meta-subtle">Este registro está gravado no servidor com <strong>${escapeHtml(info.alg)}</strong> (chave derivada por PBKDF2-HMAC-SHA256 com 200.000 iterações). Quem abrir o arquivo no disco vê apenas texto cifrado:</p>
        <div class="disk-audit-code">
          <div><strong>Arquivo:</strong> data/meetings/${escapeHtml(info.filename)} (${info.bytes_on_disk} bytes)</div>
          <div><strong>Algoritmo:</strong> ${escapeHtml(info.alg)}</div>
          <div><strong>Nonce (96-bit):</strong> ${escapeHtml(info.nonce_preview)}</div>
          <div><strong>Ciphertext:</strong> ${escapeHtml(info.ciphertext_preview)}</div>
        </div>
      `;
    } else {
      body.innerHTML = `<p class="meta-subtle">Esta reunião está em um cofre aberto (${escapeHtml(info.filename)}). Mova para um cofre protegido ou ative AES-256 em Gerenciar Cofres.</p>`;
    }
    $("diskAuditModal").classList.remove("hidden");
  } catch (err) {
    toast(err.message, "error");
  }
}

// ─── Reuniões ────────────────────────────────────────────────────────────────

async function refreshMeetingsList() {
  const vid = state.activeVaultId || "geral";
  state.meetings = await api(`/api/meetings?vault_id=${encodeURIComponent(vid)}`);
  const container = $("meetingList");
  container.innerHTML = "";

  if (!state.meetings.length) {
    const empty = document.createElement("div");
    empty.className = "meeting-empty-vault";
    empty.innerHTML = `<span>Nenhuma reunião neste cofre.</span>`;
    container.appendChild(empty);
    return;
  }

  for (const m of state.meetings) {
    const item = document.createElement("div");
    item.className = "meeting-item" + (state.currentMeeting?.id === m.id ? " active" : "");
    const dateLabel = (m.created_at || "").slice(0, 10).split("-").reverse().join("/");
    item.innerHTML = `
      <div class="meeting-item-title">${escapeHtml(m.title)}</div>
      <div class="meeting-item-meta">${dateLabel || "Hoje"}${m.has_minutes ? " · Ata" : ""}${m.encrypted ? " · AES-256" : ""}${m.local_only ? " · Local" : ""}</div>
      <button class="meeting-delete-btn" title="Excluir">✕</button>
    `;
    item.addEventListener("click", (e) => {
      if (e.target.classList.contains("meeting-delete-btn")) return;
      selectMeeting(m.id);
    });
    item.querySelector(".meeting-delete-btn").addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!confirm(`Excluir "${m.title}"?`)) return;
      await api(`/api/meetings/${m.id}`, { method: "DELETE" });
      if (state.currentMeeting?.id === m.id) state.currentMeeting = null;
      await refreshVaults();
      await refreshMeetingsList();
      if (!state.currentMeeting) {
        if (state.meetings.length) await selectMeeting(state.meetings[0].id);
        else await createNewMeeting();
      }
    });
    container.appendChild(item);
  }
}

async function createNewMeeting(title = "") {
  if (state.isListening) stopListening();
  const activeVault = getActiveVault();
  const created = await api("/api/meetings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title,
      mode: "presencial",
      participants: "",
      vault_id: activeVault.id,
      lens: activeVault.default_lens || undefined,
    }),
  });
  state.currentMeeting = created;
  state.segmentsAtLastAnalysis = 0;
  state.forceFullMeetingView = false;
  if (state.activeView !== "meetings") switchMainView("meetings");
  await refreshVaults();
  await refreshMeetingsList();
  renderCurrentMeeting();
}

async function selectMeeting(meetingId) {
  if (state.isListening) stopListening();
  state.currentMeeting = await api(`/api/meetings/${meetingId}`);
  state.segmentsAtLastAnalysis = (state.currentMeeting.transcript || []).length;
  state.forceFullMeetingView = false;
  closeMinutesEditor();
  if (state.activeView !== "meetings") switchMainView("meetings");
  renderCurrentMeeting();
  await refreshMeetingsList();
}

async function patchCurrentMeeting(payload) {
  if (!state.currentMeeting) return;
  const updated = await api(`/api/meetings/${state.currentMeeting.id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  state.currentMeeting = updated;
  renderLensChip();
  await refreshMeetingsList();
}

// ─── Renderização ────────────────────────────────────────────────────────────

function renderLensChip() {
  const m = state.currentMeeting;
  if (!m) return;
  const lens = m.lens || "solucoes_digitais";
  $("lensLabel").textContent = (m.local_only ? "100% Local · " : "") + (LENS_SHORT_NAMES[lens] || lens);
  $("btnLensMenu").classList.toggle("local-locked", Boolean(m.local_only));
  $("chkLocalOnly").checked = Boolean(m.local_only);
  $("lensMenu").querySelectorAll("[data-lens]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.lens === lens);
  });
  const activeV = state.vaults.find((v) => v.id === (m.vault_id || state.activeVaultId));
  const isEnc = Boolean(m.encrypted || activeV?.encrypted);
  $("btnInspectEncryption")?.classList.toggle("hidden", !isEnc);
  renderMoveVaultSelect();
}

function getAvailableLensesList() {
  const fromPrefs = state.preferences?.lenses;
  if (Array.isArray(fromPrefs) && fromPrefs.length) return fromPrefs;
  return Object.entries(LENS_SHORT_NAMES).map(([id, label]) => ({ id, label }));
}

function renderPrepView() {
  const m = state.currentMeeting;
  if (!m) return;
  const titleInp = $("prepMeetingTitle");
  if (titleInp && document.activeElement !== titleInp) {
    titleInp.value = m.title || "";
  }
  const locChk = $("prepLocalOnly");
  if (locChk) locChk.checked = Boolean(m.local_only);

  const pillsHost = $("prepLensPills");
  if (pillsHost) {
    const activeLens = m.lens || "solucoes_digitais";
    const lenses = getAvailableLensesList();
    pillsHost.innerHTML = lenses
      .map(
        (l) =>
          `<button type="button" class="prep-lens-pill ${l.id === activeLens ? "active" : ""}" data-prep-lens="${escapeHtml(l.id)}">${escapeHtml(LENS_SHORT_NAMES[l.id] || l.label)}</button>`
      )
      .join("");
    pillsHost.querySelectorAll("[data-prep-lens]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await patchCurrentMeeting({ lens: btn.dataset.prepLens });
        renderPrepView();
        toast(`Lente: ${btn.textContent}`, "info");
      });
    });
  }

  document.querySelectorAll("[data-prep-source]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.prepSource === state.audioSource);
  });
}

function updateMeetingStage() {
  const m = state.currentMeeting;
  const prepView = $("meetingPrepView");
  const cols = $("meetingColumns");
  const liveBar = $("liveFocusBar");
  const btnAnalyze = $("btnAnalyzeNow");
  const btnMinutes = $("btnGenerateMinutes");
  if (!prepView || !cols) return;

  const hasContent = Boolean(
    m &&
      ((m.transcript || []).length > 0 ||
        m.live_analysis?.summary ||
        m.final_minutes?.markdown ||
        Object.keys(m.deliverables || {}).length > 0 ||
        (m.attachments || []).length > 0)
  );

  const showPrep = Boolean(m && !hasContent && !state.isListening && !state.forceFullMeetingView);
  prepView.classList.toggle("hidden", !showPrep);
  cols.classList.toggle("hidden", showPrep);
  if (liveBar) liveBar.classList.toggle("hidden", !state.isListening);

  // Esconde botões prematuros na barra superior enquanto está na etapa de preparação
  if (btnAnalyze) btnAnalyze.classList.toggle("hidden", showPrep);
  if (btnMinutes) btnMinutes.classList.toggle("hidden", showPrep);

  if (showPrep) {
    renderPrepView();
  }
}

function startLiveRecTimer() {
  stopLiveRecTimer();
  state.liveRecStartedAt = Date.now();
  const el = $("liveRecTimer");
  if (el) el.textContent = "00:00";
  state.liveRecTimerHandle = setInterval(() => {
    if (!state.liveRecStartedAt) return;
    const sec = Math.floor((Date.now() - state.liveRecStartedAt) / 1000);
    const mm = String(Math.floor(sec / 60)).padStart(2, "0");
    const ss = String(sec % 60).padStart(2, "0");
    if ($("liveRecTimer")) $("liveRecTimer").textContent = `${mm}:${ss}`;
  }, 1000);
}

function stopLiveRecTimer() {
  if (state.liveRecTimerHandle) {
    clearInterval(state.liveRecTimerHandle);
    state.liveRecTimerHandle = null;
  }
  state.liveRecStartedAt = null;
}

function renderCurrentMeeting() {
  const m = state.currentMeeting;
  if (!m) return;
  $("meetingTitle").value = m.title || "";
  renderLensChip();
  renderAttachments(m.attachments || []);
  renderTranscript(m.transcript || []);
  renderAnalysis(m.live_analysis || {});
  renderChat(m.chat_history || []);
  renderMinutes(m.final_minutes);
  renderDeliverables(m.deliverables || {});
  renderForMe(m.private_for_me || null);
  updateMeetingStage();
}

function renderAttachments(attachments) {
  const bar = $("attachmentsBar");
  if (!attachments.length) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    return;
  }
  bar.classList.remove("hidden");
  bar.innerHTML = attachments
    .map(
      (a) => `
      <span class="att-chip" title="${a.chars || 0} caracteres indexados no contexto">
        <span>${escapeHtml(a.filename)}</span>
        <button data-del-att="${escapeHtml(a.id)}" title="Remover anexo">✕</button>
      </span>`
    )
    .join("");
  bar.querySelectorAll("[data-del-att]").forEach((btn) => {
    btn.addEventListener("click", () => handleDeleteAttachment(btn.dataset.delAtt));
  });
}

function renderTranscript(segments) {
  const feed = $("transcriptFeed");
  $("segmentCount").textContent = segments.length;
  $("transcriptTools").classList.toggle("hidden", segments.length === 0);

  if (!segments.length) {
    feed.innerHTML = `
      <div class="empty">
        <div class="empty-title">Nenhuma fala registrada</div>
        Clique em <strong>Gravar</strong> para iniciar a escuta ou escreva uma nota abaixo.
      </div>`;
    return;
  }

  const q = state.transcriptFilter.trim().toLowerCase();
  const visible = q
    ? segments.filter(
        (s) =>
          (s.text || "").toLowerCase().includes(q) ||
          (s.speaker || "").toLowerCase().includes(q)
      )
    : segments;

  feed.innerHTML = visible
    .map((s) => {
      const layer = s.match_layer || "";
      let layerBadge = "";
      if (layer === "channel_mic" || s.channel === "mic") {
        layerBadge = `<span class="spk-layer-badge layer-mic" title="Identificado pelo seu canal de microfone">Mic</span>`;
      } else if (layer === "voiceprint_local") {
        const pct = s.confidence ? ` ${Math.round(s.confidence * 100)}%` : "";
        layerBadge = `<span class="spk-layer-badge layer-vp" title="Reconhecido localmente por perfil vocal LGPD">Voz ✓${pct}</span>`;
      } else if (layer === "visitor_cluster" || layer === "visitor_new" || s.channel === "system") {
        layerBadge = `<span class="spk-layer-badge layer-visitor" title="Áudio do PC · clique no nome para renomear">PC</span>`;
      }
      const tsLabel = s.offset_mmss ? `[${s.offset_mmss}]` : (s.time || "");
      const clipBtn = s.clip_file
        ? `<button type="button" class="clip-play-btn" data-play-clip="${escapeHtml(s.clip_file)}" title="Ouvir 3 segundos desta voz para identificar e renomear">▶ 3s</button>`
        : "";
      return `
      <div class="transcript-row ${s.source === "marker" ? "is-highlight" : ""}" data-seg-id="${escapeHtml(s.id)}" data-offset-mmss="${escapeHtml(s.offset_mmss || "")}" data-offset-sec="${s.offset_sec ?? ""}">
        <div class="transcript-meta">
          <button class="speaker-btn" data-speaker="${escapeHtml(s.speaker || "Sala")}" title="Clique para renomear este participante em toda a reunião">${escapeHtml(s.speaker || "Sala")}</button>
          ${layerBadge}
          <span>${escapeHtml(tsLabel)}</span>
          ${clipBtn}
          <button class="seg-del-btn" data-del-seg="${escapeHtml(s.id)}" title="Remover fala">✕</button>
        </div>
        <div class="transcript-body">${escapeHtml(s.text)}</div>
      </div>`;
    })
    .join("");

  feed.querySelectorAll(".speaker-btn").forEach((btn) => {
    btn.addEventListener("click", () => handleRenameSpeaker(btn.dataset.speaker));
  });
  feed.querySelectorAll(".clip-play-btn").forEach((btn) => {
    btn.addEventListener("click", () => playSegmentClip(btn.dataset.playClip, btn));
  });
  feed.querySelectorAll(".seg-del-btn").forEach((btn) => {
    btn.addEventListener("click", () => handleDeleteSegment(btn.dataset.delSeg));
  });

  if (!q) feed.scrollTop = feed.scrollHeight;
}

function renderAnalysis(analysis) {
  const org = $("orgContent");
  const radar = $("radarContent");

  $("lastUpdateText").textContent = analysis?.updated_at ? `Atualizado ${analysis.updated_at}` : "";

  const redacted = analysis?.redacted_count || 0;
  const shieldEl = $("shieldBadge");
  if (redacted > 0) {
    shieldEl.textContent = `LGPD · ${redacted} protegido(s)`;
    shieldEl.classList.remove("hidden");
  } else {
    shieldEl.classList.add("hidden");
  }

  if (!analysis || !analysis.summary) {
    const segCount = (state.currentMeeting?.transcript || []).length;
    if (segCount > 0) {
      org.innerHTML = `
        <div class="empty">
          <div class="empty-icon">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z" />
            </svg>
          </div>
          <div class="empty-title">${segCount} fala(s) pronta(s) para análise</div>
          Clique abaixo para a AURA organizar automaticamente o resumo, resoluções, tópicos, encaminhamentos e insights desta reunião.
          <br /><br />
          <button class="btn btn-primary" id="btnInlineAnalyzeNow">✦ Analisar reunião agora</button>
        </div>`;
      $("btnInlineAnalyzeNow")?.addEventListener("click", () => runLiveAnalysis(false));
    } else {
      org.innerHTML = `
        <div class="empty">
          <div class="empty-icon">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
              <rect x="9" y="2" width="6" height="12" rx="3" />
              <path d="M5 10a7 7 0 0 0 14 0" />
              <line x1="12" y1="19" x2="12" y2="22" />
            </svg>
          </div>
          <div class="empty-title">Pronto para acompanhar a reunião</div>
          Clique em <strong>Gravar</strong> para escutar a sala, anexe documentos de pauta ou importe um áudio.
          <br />
          <button class="empty-action" id="btnInlineDemo">Testar com uma reunião de exemplo</button>
        </div>`;
      const demoBtn = $("btnInlineDemo");
      if (demoBtn) demoBtn.addEventListener("click", loadDemoMeeting);
    }

    radar.innerHTML = `
      <div class="copilot-guide">
        <div class="copilot-guide-head">
          <div class="empty-icon">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z" />
            </svg>
          </div>
          <div>
            <div class="copilot-guide-title">Possibilidades & Insights</div>
            <div class="copilot-guide-sub">O painel estratégico automático da reunião. Ele se preenche sozinho enquanto a sala conversa ou ao clicar em <strong>Analisar</strong>.</div>
          </div>
        </div>
        <div class="copilot-guide-list">
          <div class="copilot-guide-item">
            <span class="copilot-guide-dot"></span>
            <div><strong>Oportunidades & Pilotos</strong><span>Identifica soluções digitais, melhorias de processo e ideias de negócio citadas na fala.</span></div>
          </div>
          <div class="copilot-guide-item">
            <span class="copilot-guide-dot violet"></span>
            <div><strong>Perguntas Estratégicas</strong><span>Sugere perguntas inteligentes para você destravar decisões durante a reunião.</span></div>
          </div>
          <div class="copilot-guide-item">
            <span class="copilot-guide-dot warn"></span>
            <div><strong>Riscos & Continuidade</strong><span>Cruza com reuniões anteriores do mesmo cofre e aponta pendências ou gargalos.</span></div>
          </div>
        </div>
      </div>`;
    return;
  }

  // Esquerda: KPIs visuais + Resumo + Resoluções + Tópicos + Ideias + Encaminhamentos
  const totalSegs = (state.currentMeeting?.transcript || []).length;
  const totalRes = (analysis.resolutions || []).length;
  const approvedRes = (analysis.resolutions || []).filter((r) => r.status === "aprovada").length;
  const resPct = totalRes ? Math.round((approvedRes / totalRes) * 100) : 0;
  const totalIdeas = (analysis.ideas || []).length;
  const totalActions = (analysis.action_items || []).length;

  let orgHtml = `
    <div class="kpi-strip">
      <div class="kpi-tile"><span class="kpi-val">${totalSegs}</span><span class="kpi-lbl">Falas</span></div>
      <div class="kpi-tile">
        <span class="kpi-val">${approvedRes}/${totalRes}</span>
        <span class="kpi-lbl">Resoluções</span>
        <div class="kpi-bar"><i style="width:${resPct}%"></i></div>
      </div>
      <div class="kpi-tile"><span class="kpi-val">${totalIdeas}</span><span class="kpi-lbl">Ideias</span></div>
      <div class="kpi-tile"><span class="kpi-val">${totalActions}</span><span class="kpi-lbl">Ações</span></div>
    </div>
    <div class="doc-section"><div class="summary-lead">${escapeHtml(analysis.summary)}</div></div>`;

  if (analysis.resolutions?.length) {
    orgHtml += `<div class="doc-section"><div class="doc-label">Resoluções (clique no status para alternar)</div>`;
    for (const r of analysis.resolutions) {
      const cls = r.status === "aprovada" ? "pill-high" : r.status === "revisitar" ? "pill-warn" : "";
      const cardAccent = r.status === "aprovada" ? "accent-ok" : r.status === "revisitar" ? "accent-warn" : "accent-brand";
      orgHtml += `
        <div class="clean-item ${cardAccent}">
          <div class="clean-item-head">
            <span class="clean-item-title">${escapeHtml(r.title)}</span>
            <button class="pill pill-btn ${cls}" data-res-id="${escapeHtml(r.id)}" data-res-status="${escapeHtml(r.status)}">${escapeHtml(r.status)}</button>
          </div>
          ${r.rationale ? `<div class="clean-item-desc">${escapeHtml(r.rationale)}</div>` : ""}
          ${(r.owner || r.deadline) ? `<div class="clean-item-sub">${escapeHtml(r.owner || "")}${r.deadline ? ` · ${escapeHtml(r.deadline)}` : ""}</div>` : ""}
        </div>`;
    }
    orgHtml += `</div>`;
  }

  if (analysis.topics?.length) {
    orgHtml += `<div class="doc-section"><div class="doc-label">Tópicos</div>`;
    for (const t of analysis.topics) {
      const pts = (t.key_points || []).map((p) => `<li>${escapeHtml(p)}</li>`).join("");
      const st = (t.status || "").replace("_", " ");
      orgHtml += `
        <div class="clean-item">
          <div class="clean-item-head">
            <span class="clean-item-title">${escapeHtml(t.title)}</span>
            <span class="pill ${t.status === "decidido" ? "pill-high" : ""}">${escapeHtml(st)}</span>
          </div>
          ${pts ? `<ul>${pts}</ul>` : ""}
        </div>`;
    }
    orgHtml += `</div>`;
  }

  if (analysis.ideas?.length) {
    orgHtml += `<div class="doc-section"><div class="doc-label">Ideias capturadas</div>`;
    for (const idea of analysis.ideas) {
      orgHtml += `
        <div class="clean-item">
          <div class="clean-item-head">
            <span class="clean-item-title">${escapeHtml(idea.title)}</span>
            <span class="pill">${escapeHtml(idea.category || "Geral")}</span>
          </div>
          <div class="clean-item-desc">${escapeHtml(idea.description)}</div>
        </div>`;
    }
    orgHtml += `</div>`;
  }

  if (analysis.action_items?.length) {
    orgHtml += `<div class="doc-section"><div class="doc-label">Encaminhamentos</div>`;
    for (let i = 0; i < analysis.action_items.length; i++) {
      const act = analysis.action_items[i];
      const prio = (act.priority || "média").toLowerCase();
      const prioAccent = prio === "alta" ? "accent-danger" : prio === "baixa" ? "accent-brand" : "accent-warn";
      orgHtml += `
        <div class="clean-item ${prioAccent}">
          <div class="clean-item-head">
            <span class="clean-item-title">${escapeHtml(act.task)}</span>
            <div style="display:flex;align-items:center;gap:6px;">
              <button class="pill pill-btn" data-add-agenda-idx="${i}" title="Agendar prazo ou acompanhamento">+ Agenda</button>
              <span class="pill ${act.priority === "alta" ? "pill-warn" : ""}">${escapeHtml(act.priority || "média")}</span>
            </div>
          </div>
          <div class="clean-item-desc">${escapeHtml(act.owner || "A definir")}${act.deadline ? ` · ${escapeHtml(act.deadline)}` : ""}</div>
        </div>`;
    }
    orgHtml += `</div>`;
  }
  org.innerHTML = orgHtml;

  org.querySelectorAll("[data-res-id]").forEach((btn) => {
    btn.addEventListener("click", () => handleCycleResolution(btn.dataset.resId, btn.dataset.resStatus));
  });
  org.querySelectorAll("[data-add-agenda-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const act = (analysis.action_items || [])[Number(btn.dataset.addAgendaIdx)];
      if (!act) return;
      openAgendaModal({
        title: act.task,
        kind: "prazo",
        participants: act.owner || "",
        notes: `Origem: ${state.currentMeeting?.title || "Reunião"}${act.deadline ? ` · Prazo mencionado: ${act.deadline}` : ""}`,
        meeting_id: state.currentMeeting?.id || null,
      });
    });
  });

  // Direita: Possibilidades, Perguntas, Pontos de atenção
  let radarHtml = "";
  if (analysis.memory_followups?.length) {
    radarHtml += `<div class="doc-section"><div class="doc-label">Continuidade de reuniões anteriores</div><ul class="simple-list list-accent">`;
    for (const mf of analysis.memory_followups) radarHtml += `<li>${escapeHtml(mf)}</li>`;
    radarHtml += `</ul></div>`;
  }

  if (analysis.possibilities?.length) {
    radarHtml += `<div class="doc-section"><div class="doc-label">Possibilidades identificadas</div>`;
    for (const pos of analysis.possibilities) {
      const imp = (pos.impact || "medio").toLowerCase();
      radarHtml += `
        <div class="clean-item accent-brand">
          <div class="clean-item-head">
            <span class="clean-item-title">${escapeHtml(pos.title)}</span>
            <span class="impact-meter">
              <span>${escapeHtml(pos.impact || "médio")}</span>
              <span class="impact-dots ${escapeHtml(imp)}"><i></i><i></i><i></i></span>
            </span>
          </div>
          <div class="clean-item-desc">${escapeHtml(pos.why_it_fits)}</div>
          <div class="clean-item-sub"><strong>Piloto:</strong> ${escapeHtml(pos.suggested_pilot)}</div>
        </div>`;
    }
    radarHtml += `</div>`;
  }

  if (analysis.suggested_questions?.length) {
    radarHtml += `<div class="doc-section"><div class="doc-label">Perguntas sugeridas</div><ul class="simple-list list-accent">`;
    for (const q of analysis.suggested_questions) radarHtml += `<li>${escapeHtml(q)}</li>`;
    radarHtml += `</ul></div>`;
  }

  if (analysis.risks_and_watchouts?.length) {
    radarHtml += `<div class="doc-section"><div class="doc-label">Pontos de atenção</div><ul class="simple-list list-warn">`;
    for (const r of analysis.risks_and_watchouts) radarHtml += `<li>${escapeHtml(r)}</li>`;
    radarHtml += `</ul></div>`;
  }

  radar.innerHTML = radarHtml || `<div class="empty">Nenhuma possibilidade identificada ainda.</div>`;
}

function renderChat(history) {
  const feed = $("chatFeed");
  if (!history.length) {
    feed.innerHTML = `
      <div class="copilot-guide">
        <div class="copilot-guide-head">
          <div class="empty-icon">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
            </svg>
          </div>
          <div>
            <div class="copilot-guide-title">Conversa Silenciosa & Comandos</div>
            <div class="copilot-guide-sub">Seu chat privado com a AURA usando o contexto desta reunião, anexos e histórico do cofre. Também cria compromissos direto na Agenda.</div>
          </div>
        </div>
        <div class="copilot-prompt-chips">
          <button type="button" class="copilot-prompt-btn" data-chat-quick="Resuma o que foi discutido e decidido até agora">Resuma o que foi decidido até agora</button>
          <button type="button" class="copilot-prompt-btn" data-chat-quick="Sugira 3 perguntas estratégicas que eu deveria fazer agora nesta reunião">Sugira 3 perguntas estratégicas pra agora</button>
          <button type="button" class="copilot-prompt-btn" data-chat-quick="Agende uma reunião de follow-up amanhã às 10h com a equipe">Agendar follow-up amanhã às 10h</button>
        </div>
      </div>`;
    feed.querySelectorAll("[data-chat-quick]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const inp = $("chatInput");
        if (inp) {
          inp.value = btn.dataset.chatQuick;
          inp.focus();
        }
      });
    });
    return;
  }
  const kindLabel = { reuniao: "Reunião", prazo: "Prazo", lembrete: "Lembrete", tarefa: "Tarefa" };
  feed.innerHTML = history
    .map((msg) => {
      const actions = msg.actions || [];
      const chipsHtml = actions.length
        ? `<div class="action-chips">${actions
            .map((a) => {
              const dt = a.date ? ` · ${a.date.split("-").reverse().slice(0, 2).join("/")}${a.time ? ` ${a.time}` : ""}` : "";
              return `<button class="action-chip" data-open-agenda="1">✓ ${escapeHtml(kindLabel[a.kind] || a.kind)} · ${escapeHtml(a.title)}${escapeHtml(dt)}</button>`;
            })
            .join("")}</div>`
        : "";
      return `
      <div class="chat-msg ${msg.role}">
        <div>${escapeHtml(msg.text)}</div>
        ${chipsHtml}
        <div class="chat-time" style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
          <span>${escapeHtml(msg.time || "")}</span>
          ${msg.role === "assistant" && msg.text ? `<button type="button" class="tts-speak-btn" data-tts-text="${escapeHtml(msg.text)}">🔊 Ouvir</button>` : ""}
        </div>
      </div>`;
    })
    .join("");
  feed.querySelectorAll("[data-open-agenda]").forEach((btn) => {
    btn.addEventListener("click", () => switchMainView("agenda"));
  });
  feed.querySelectorAll("[data-tts-text]").forEach((btn) => {
    btn.addEventListener("click", () => speakAuraText(btn.dataset.ttsText, btn));
  });
  feed.scrollTop = feed.scrollHeight;
}

function renderMinutes(minutes) {
  const container = $("minutesContent");
  const hasMinutes = Boolean(minutes?.markdown);
  if (!hasMinutes) {
    container.innerHTML = `
      <div class="empty">
        <div class="empty-title">Ata ainda não gerada</div>
        Ao encerrar a reunião, clique em <strong>Gerar Ata</strong> no topo.
      </div>`;
    updateMinutesToolbar();
    return;
  }
  container.innerHTML = renderMarkdown(minutes.markdown);
  updateMinutesToolbar();
}

function updateMinutesToolbar() {
  const isMinutesTab = $("tabLeftMinutes").classList.contains("active");
  const hasMinutes = Boolean(state.currentMeeting?.final_minutes?.markdown);
  $("minutesToolbar").classList.toggle("hidden", !(isMinutesTab && hasMinutes));
}

function openMinutesEditor() {
  const md = state.currentMeeting?.final_minutes?.markdown || "";
  $("minutesEditorArea").value = md;
  $("minutesContent").classList.add("hidden");
  $("minutesEditorWrap").classList.remove("hidden");
}

function closeMinutesEditor() {
  $("minutesEditorWrap").classList.add("hidden");
  $("minutesContent").classList.remove("hidden");
}

function switchLeftTab(tab) {
  const map = {
    notes: ["tabLeftNotes", "viewNotes"],
    transcript: ["tabLeftTranscript", "viewTranscript"],
    minutes: ["tabLeftMinutes", "viewMinutes"],
    deliverables: ["tabLeftDeliverables", "viewDeliverables"],
    forme: ["tabLeftForMe", "viewForMe"],
  };
  for (const [k, [btnId, viewId]] of Object.entries(map)) {
    $(btnId)?.classList.toggle("active", k === tab);
    $(viewId)?.classList.toggle("active", k === tab);
  }
  updateMinutesToolbar();
}

// ─── Fases 6–8: Aba Privada "Para Mim", AURA Meet & A2A Free/Busy ────────────

function renderForMe(briefing) {
  const host = $("forMeContent");
  if (!host) return;
  if (!briefing) {
    host.innerHTML = `
      <div class="empty">
        <div class="empty-icon">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
        </div>
        <div class="empty-title">Sua visão privada da reunião</div>
        A AURA filtra apenas o que interessa para você: <strong>suas ações, decisões que te afetam, riscos e o próximo passo de hoje</strong> — salvo só no seu PC, nunca compartilhado no MeetingBundle.
        <br /><br />
        <button type="button" class="btn btn-primary" id="btnInlineGenForMe">✦ Gerar minha visão privada</button>
      </div>`;
    $("btnInlineGenForMe")?.addEventListener("click", runGenerateForMe);
    return;
  }

  let html = `<div class="doc-section"><div class="summary-lead">${escapeHtml(briefing.summary_for_me || "")}</div></div>`;
  if (briefing.suggested_next_step) {
    html += `
      <div class="doc-section">
        <div class="doc-label">Próximo passo sugerido hoje</div>
        <div class="clean-item accent-ok">
          <div class="clean-item-title">${escapeHtml(briefing.suggested_next_step)}</div>
        </div>
      </div>`;
  }
  if (briefing.my_actions?.length) {
    html += `<div class="doc-section"><div class="doc-label">Minhas ações &amp; prazos (${escapeHtml(briefing.owner_name || "Você")})</div>`;
    briefing.my_actions.forEach((act, idx) => {
      const prio = (act.priority || "média").toLowerCase();
      const acc = prio === "alta" ? "accent-danger" : prio === "baixa" ? "accent-brand" : "accent-warn";
      html += `
        <div class="clean-item ${acc}">
          <div class="clean-item-head">
            <span class="clean-item-title">${escapeHtml(act.task)}</span>
            <div style="display:flex;gap:6px;align-items:center;">
              <button type="button" class="pill pill-btn" data-fm-agenda="${idx}">+ Agenda</button>
              <span class="pill ${prio === "alta" ? "pill-warn" : ""}">${escapeHtml(act.priority || "média")}</span>
            </div>
          </div>
          <div class="clean-item-desc">${escapeHtml(act.deadline || "A definir")}${act.reason ? ` · ${escapeHtml(act.reason)}` : ""}</div>
        </div>`;
    });
    html += `</div>`;
  }
  if (briefing.decisions_affecting_me?.length) {
    html += `<div class="doc-section"><div class="doc-label">Decisões que impactam seu trabalho</div><ul class="simple-list list-accent">`;
    for (const d of briefing.decisions_affecting_me) html += `<li>${escapeHtml(d)}</li>`;
    html += `</ul></div>`;
  }
  if (briefing.watchouts_for_me?.length) {
    html += `<div class="doc-section"><div class="doc-label">Pontos de atenção para você</div><ul class="simple-list list-warn">`;
    for (const w of briefing.watchouts_for_me) html += `<li>${escapeHtml(w)}</li>`;
    html += `</ul></div>`;
  }
  host.innerHTML = html;

  host.querySelectorAll("[data-fm-agenda]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const act = (briefing.my_actions || [])[Number(btn.dataset.fmAgenda)];
      if (!act) return;
      openAgendaModal({
        title: act.task,
        kind: "prazo",
        participants: briefing.owner_name || "",
        notes: `Para Mim · ${state.currentMeeting?.title || "Reunião"}${act.deadline ? ` · Prazo: ${act.deadline}` : ""}`,
        meeting_id: state.currentMeeting?.id || null,
      });
    });
  });
}

async function runGenerateForMe() {
  if (!state.currentMeeting) return;
  const btn = $("btnGenerateForMe");
  if (btn) btn.disabled = true;
  setStatus("Gerando Para Mim…", "busy");
  try {
    const res = await api(`/api/meetings/${state.currentMeeting.id}/for-me`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    state.currentMeeting.private_for_me = res;
    renderForMe(res);
    switchLeftTab("forme");
    setStatus("Pronto", "idle");
    toast("Visão privada 'Para Mim' atualizada!", "success");
  } catch (err) {
    setStatus("Erro", "error");
    toast(err.message, "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

const auraMeet = { room: null, ws: null };

function renderMeetRoomState(room, qrSvg = "") {
  auraMeet.room = room;
  const active = Boolean(room && room.active);
  $("meetInactiveBox")?.classList.toggle("hidden", active);
  $("meetActiveBox")?.classList.toggle("hidden", !active);
  if (!active) return;

  if ($("meetRoomCode")) $("meetRoomCode").textContent = room.code;
  if (qrSvg && $("meetQrContainer")) $("meetQrContainer").innerHTML = qrSvg;

  const lock = room.speaker_lock || {};
  if ($("meetLockStatus")) {
    $("meetLockStatus").textContent = lock.holder_name
      ? `Speaker Lock ativo: ${lock.holder_name} (${lock.holder_db} dB · janela ${lock.window_ms}ms)`
      : `Speaker Lock (150ms / +${lock.delta_db || 4} dB): aguardando voz na sala…`;
  }

  const list = $("meetPeersList");
  if (list) {
    list.innerHTML = (room.participants || [])
      .map((p) => {
        const isHolder = lock.holder_peer_id && lock.holder_peer_id === p.peer_id;
        return `
        <div class="meet-peer-row ${isHolder ? "has-lock" : ""}">
          <span><strong>${escapeHtml(p.name)}</strong>${p.is_host ? " (Anfitrião)" : ""}${p.role ? ` · ${escapeHtml(p.role)}` : ""}</span>
          <span class="meta-subtle">${escapeHtml(p.device || "PC")}${isHolder ? " · 🎙 Falando" : ""}</span>
        </div>`;
      })
      .join("");
  }
}

function connectMeetWs(code) {
  if (auraMeet.ws) { try { auraMeet.ws.close(); } catch (_) {} auraMeet.ws = null; }
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws/meet/${encodeURIComponent(code)}`);
  auraMeet.ws = ws;
  ws.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.room) renderMeetRoomState(msg.room);
      if (msg.type === "speaker_lock" && auraMeet.room) {
        auraMeet.room.speaker_lock = msg.speaker_lock;
        renderMeetRoomState(auraMeet.room);
      } else if (msg.type === "transcript_segment" && msg.segment && state.currentMeeting) {
        state.currentMeeting.transcript.push(msg.segment);
        renderTranscript(state.currentMeeting.transcript);
        updateMeetingStage();
      }
    } catch (_) {}
  };
}

async function openAuraMeetModal() {
  if (!state.currentMeeting) return;
  $("auraMeetModal")?.classList.remove("hidden");
  try {
    const res = await api("/api/meet/rooms");
    const found = (res.rooms || []).find((r) => r.meeting_id === state.currentMeeting.id);
    if (found) {
      renderMeetRoomState(found);
      connectMeetWs(found.code);
    } else {
      renderMeetRoomState(null);
    }
  } catch (_) {}
}

async function startMeetRoom() {
  if (!state.currentMeeting) return;
  try {
    const res = await api("/api/meet/rooms", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ meeting_id: state.currentMeeting.id }),
    });
    renderMeetRoomState(res.room, res.qr_svg || "");
    connectMeetWs(res.room.code);
    toast(`Sala AURA Meet aberta: ${res.room.code}`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function downloadCurrentMeetingBundle() {
  if (!state.currentMeeting) return;
  try {
    const bundle = await api(`/api/meetings/${state.currentMeeting.id}/bundle`);
    const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `aura_bundle_${state.currentMeeting.id}.json`;
    a.click();
    URL.revokeObjectURL(url);
    toast("MeetingBundle (.json) baixado (sem dados privados).", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function importMeetingBundleFile(file) {
  if (!file) return;
  try {
    const txt = await file.text();
    const parsed = JSON.parse(txt);
    const res = await api("/api/meetings/import-bundle", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(parsed),
    });
    $("auraMeetModal")?.classList.add("hidden");
    await refreshMeetingsList();
    await selectMeeting(res.meeting.id);
    switchLeftTab("forme");
    toast("MeetingBundle importado! Gere sua visão privada em 'Para Mim'.", "success");
  } catch (err) {
    toast(err.message || "Arquivo MeetingBundle inválido.", "error");
  }
}

async function openA2aModal() {
  $("a2aModal")?.classList.remove("hidden");
  $("a2aSlotsResult").innerHTML = "";
  try {
    const fb = await api("/api/a2a/free-busy?days=5");
    $("a2aLocalPreview").textContent = `${fb.busy_blocks.length} bloco(s) ocupado(s) nos próximos 5 dias (0 títulos expostos).`;
  } catch (_) {}
}

async function copyMyFreeBusy() {
  try {
    const fb = await api("/api/a2a/free-busy?days=5");
    await navigator.clipboard.writeText(JSON.stringify(fb));
    $("a2aLocalPreview").textContent = `Copiado! ${fb.busy_blocks.length} bloco(s) anônimo(s) (hash ${fb.integrity_hash}).`;
    toast("Seu Free/Busy cego foi copiado (nenhum título de compromisso incluído).", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function runA2aNegotiate() {
  const raw = ($("a2aPeerJson")?.value || "").trim();
  const duration = parseInt($("a2aDuration")?.value || "60", 10) || 60;
  let peers = [];
  if (raw) {
    try {
      const parsed = JSON.parse(raw);
      peers = Array.isArray(parsed) ? parsed : [parsed];
    } catch (_) {
      toast("JSON Free/Busy do colega inválido. Cole exatamente o pacote copiado da AURA dele.", "error");
      return;
    }
  }
  try {
    const res = await api("/api/a2a/negotiate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ peer_bundles: peers, duration_minutes: duration, days: 5 }),
    });
    const host = $("a2aSlotsResult");
    const slots = res.common_slots || [];
    if (!slots.length) {
      host.innerHTML = `<div class="meta-subtle">Nenhum horário livre em comum encontrado nos próximos 5 dias úteis.</div>`;
      return;
    }
    const parts = (res.participants || []).join(", ");
    host.innerHTML = slots
      .map(
        (s, idx) => `
        <div class="a2a-slot-card">
          <div>
            <div class="a2a-slot-day">${escapeHtml(s.weekday)} · ${escapeHtml(s.date_br)}</div>
            <div class="a2a-slot-time">${escapeHtml(s.start)} – ${escapeHtml(s.end)} (${s.duration_minutes} min)</div>
          </div>
          <button type="button" class="btn btn-primary btn-compact" data-book-slot="${idx}">+ Agendar</button>
        </div>`
      )
      .join("");
    host.querySelectorAll("[data-book-slot]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const slot = slots[Number(btn.dataset.bookSlot)];
        if (!slot) return;
        const title = ($("a2aMeetTitle")?.value || "").trim() || "Reunião AURA Meet";
        await api("/api/a2a/book", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title, date: slot.date, time: slot.start, participants: parts }),
        });
        $("a2aModal")?.classList.add("hidden");
        await refreshAgenda();
        toast(`Agendado: ${title} em ${slot.date_br} às ${slot.start}!`, "success");
      });
    });
  } catch (err) {
    toast(err.message, "error");
  }
}

async function renderDeliverables(deliverables) {
  const container = $("deliverablesContent");
  const keys = ["flowchart", "raci", "followup"].filter((k) => deliverables && deliverables[k]);

  if (!keys.length) {
    container.innerHTML = `
      <div class="empty">
        <div class="empty-title">Entregáveis prontos em 1 clique</div>
        Gere um <strong>Fluxograma visual</strong> do processo discutido, uma <strong>Matriz RACI</strong> (quem faz o quê) ou um <strong>Follow-up</strong> pronto para WhatsApp e e-mail.
      </div>`;
    return;
  }

  let html = "";
  for (const k of keys) {
    const d = deliverables[k];
    if (k === "flowchart") {
      const bots = (d.bottlenecks || []).map((b) => `<li>${escapeHtml(b)}</li>`).join("");
      const imps = (d.improvements || []).map((b) => `<li>${escapeHtml(b)}</li>`).join("");
      html += `
        <div class="deliverable-card">
          <div class="deliverable-head">
            <span class="deliverable-title">${escapeHtml(d.title || "Fluxograma de Processo")}</span>
            <div class="deliverable-actions">
              <button class="btn-link" data-sp-deliv="flowchart" data-tip="Salva o Fluxograma (.md + .svg) em 03_Entregaveis no SharePoint">Salvar SharePoint</button>
              <button class="btn-link" id="btnDownloadSvg">Baixar SVG</button>
              <button class="btn-link" data-copy-deliv="flowchart">Copiar código</button>
            </div>
          </div>
          ${d.summary ? `<p class="clean-item-desc">${escapeHtml(d.summary)}</p>` : ""}
          <div class="mermaid-stage" id="mermaidStage"><pre class="mermaid-fallback">${escapeHtml(d.mermaid_code || "")}</pre></div>
          ${bots ? `<div class="doc-section"><div class="doc-label">Gargalos identificados</div><ul class="simple-list list-warn">${bots}</ul></div>` : ""}
          ${imps ? `<div class="doc-section"><div class="doc-label">Melhorias sugeridas</div><ul class="simple-list list-accent">${imps}</ul></div>` : ""}
        </div>`;
    } else {
      html += `
        <div class="deliverable-card">
          <div class="deliverable-head">
            <span class="deliverable-title">${escapeHtml(d.title || k)}</span>
            <div class="deliverable-actions">
              <button class="btn-link" data-sp-deliv="${k}" data-tip="Salva este entregável em 03_Entregaveis no SharePoint">Salvar SharePoint</button>
              <button class="btn-link" data-copy-deliv="${k}">Copiar</button>
            </div>
          </div>
          <div class="minutes-doc">${renderMarkdown(d.markdown || "")}</div>
        </div>`;
    }
  }

  container.innerHTML = html;

  // Renderiza o Fluxograma Mermaid em SVG real (Tema Obsidian & Glass)
  if (deliverables.flowchart?.mermaid_code && window.mermaid) {
    try {
      window.mermaid.initialize({
        startOnLoad: false,
        theme: "dark",
        themeVariables: {
          darkMode: true,
          background: "#0c1018",
          primaryColor: "#151b29",
          primaryTextColor: "#f8fafc",
          primaryBorderColor: "#38bdf8",
          lineColor: "#8695ad",
          fontFamily: "Segoe UI Variable, Segoe UI, sans-serif",
        },
      });
      const renderId = "flow_" + Date.now();
      const { svg } = await window.mermaid.render(renderId, deliverables.flowchart.mermaid_code);
      const stage = $("mermaidStage");
      if (stage) stage.innerHTML = svg;
    } catch (_) {
      // Mantém o código limpo no fallback se houver sintaxe inesperada ou modo offline
    }
  }

  container.querySelectorAll("[data-copy-deliv]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const item = deliverables[btn.dataset.copyDeliv];
      const txt = item?.mermaid_code || item?.markdown || "";
      if (!txt) return;
      await navigator.clipboard.writeText(txt);
      toast("Copiado para a área de transferência.", "success");
    });
  });

  container.querySelectorAll("[data-sp-deliv]").forEach((btn) => {
    btn.addEventListener("click", () => saveDeliverableToSharePoint(btn.dataset.spDeliv));
  });

  const dlSvg = $("btnDownloadSvg");
  if (dlSvg) {
    dlSvg.addEventListener("click", () => {
      const svgEl = $("mermaidStage")?.querySelector("svg");
      if (!svgEl) {
        toast("Diagrama SVG ainda não renderizado.", "error");
        return;
      }
      const blob = new Blob([svgEl.outerHTML], { type: "image/svg+xml;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "fluxograma_cpa.svg";
      a.click();
      URL.revokeObjectURL(url);
    });
  }
}

async function handleAttachDocument(file) {
  if (!file || !state.currentMeeting) return;
  setStatus(`Lendo ${file.name}…`, "busy");
  const form = new FormData();
  form.append("file", file);
  try {
    const res = await api(`/api/meetings/${state.currentMeeting.id}/attachments`, { method: "POST", body: form });
    state.currentMeeting.attachments = state.currentMeeting.attachments || [];
    state.currentMeeting.attachments.push(res.attachment);
    renderAttachments(state.currentMeeting.attachments);
    updateMeetingStage();
    setStatus("Pronto", "idle");
    toast(`Documento anexado: ${res.attachment.filename}`, "success");
  } catch (err) {
    setStatus("Erro", "error");
    toast(err.message, "error");
  }
}

async function handleDeleteAttachment(attId) {
  if (!state.currentMeeting || !attId) return;
  try {
    await api(`/api/meetings/${state.currentMeeting.id}/attachments/${attId}`, { method: "DELETE" });
    state.currentMeeting.attachments = (state.currentMeeting.attachments || []).filter((a) => a.id !== attId);
    renderAttachments(state.currentMeeting.attachments);
  } catch (err) {
    toast(err.message, "error");
  }
}

async function runDeliverable(kind) {
  if (!state.currentMeeting) return;
  const labelMap = { flowchart: "Fluxograma", raci: "Matriz RACI", followup: "Follow-up" };
  setStatus(`Gerando ${labelMap[kind] || kind}…`, "busy");
  document.querySelectorAll("[data-deliv]").forEach((b) => { b.disabled = true; });
  try {
    const res = await api(`/api/meetings/${state.currentMeeting.id}/deliverable`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind }),
    });
    state.currentMeeting.deliverables = state.currentMeeting.deliverables || {};
    state.currentMeeting.deliverables[kind] = res;
    switchLeftTab("deliverables");
    await renderDeliverables(state.currentMeeting.deliverables);
    setStatus("Pronto", "idle");
    toast(`${labelMap[kind]} pronto!`, "success");
  } catch (err) {
    setStatus("Erro", "error");
    toast(err.message, "error");
  } finally {
    document.querySelectorAll("[data-deliv]").forEach((b) => { b.disabled = false; });
  }
}

function switchRightTab(tab) {
  const isRadar = tab === "radar";
  $("tabRightRadar").classList.toggle("active", isRadar);
  $("tabRightChat").classList.toggle("active", !isRadar);
  $("viewRadar").classList.toggle("active", isRadar);
  $("viewChat").classList.toggle("active", !isRadar);
}

// ─── Hardware de Microfone & Teste ───────────────────────────────────────────

async function detectMicrophones() {
  try {
    const tmp = await navigator.mediaDevices.getUserMedia({ audio: true });
    tmp.getTracks().forEach((t) => t.stop());
    const devices = await navigator.mediaDevices.enumerateDevices();
    const mics = devices.filter((d) => d.kind === "audioinput");
    const sel = $("micDeviceSelect");
    sel.innerHTML = `<option value="">Padrão do sistema</option>`;
    for (const d of mics) {
      const opt = document.createElement("option");
      opt.value = d.deviceId;
      opt.textContent = d.label || `Microfone ${sel.options.length}`;
      if (d.deviceId === state.selectedMicId) opt.selected = true;
      sel.appendChild(opt);
    }
    toast(`${mics.length} microfone(s) detectado(s).`, "info");
  } catch (err) {
    toast("Permita o acesso ao microfone no navegador.", "error");
  }
}

async function toggleMicTest() {
  if (state.micTestStream) {
    stopMicTest();
    return;
  }
  try {
    const constraints = state.selectedMicId ? { audio: { deviceId: { exact: state.selectedMicId } } } : { audio: true };
    const stream = await navigator.mediaDevices.getUserMedia(constraints);
    state.micTestStream = stream;
    $("btnTestMic").textContent = "Parar teste";
    if ($("btnPrepTestMic")) $("btnPrepTestMic").textContent = "Parar teste";

    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 256;
    src.connect(analyser);
    const data = new Uint8Array(analyser.frequencyBinCount);

    const tick = () => {
      if (!state.micTestStream) {
        ctx.close().catch(() => {});
        return;
      }
      analyser.getByteFrequencyData(data);
      const avg = data.reduce((a, b) => a + b, 0) / data.length;
      const pct = `${Math.min(100, Math.round(avg * 1.8))}%`;
      $("micTestBar").style.width = pct;
      if ($("prepMicBar")) $("prepMicBar").style.width = pct;
      state.micTestRaf = requestAnimationFrame(tick);
    };
    tick();
  } catch (err) {
    toast("Não foi possível testar o microfone.", "error");
  }
}

function stopMicTest() {
  if (state.micTestRaf) cancelAnimationFrame(state.micTestRaf);
  state.micTestRaf = null;
  if (state.micTestStream) {
    state.micTestStream.getTracks().forEach((t) => t.stop());
    state.micTestStream = null;
  }
  $("micTestBar").style.width = "0%";
  if ($("prepMicBar")) $("prepMicBar").style.width = "0%";
  $("btnTestMic").textContent = "Testar mic";
  if ($("btnPrepTestMic")) $("btnPrepTestMic").textContent = "Testar microfone";
}

// ─── Escuta & Gravação Integral ──────────────────────────────────────────────

function downsampleTo16kPCM(float32Array, inputSampleRate) {
  const targetRate = 16000;
  let samples = float32Array;
  if (inputSampleRate !== targetRate) {
    const ratio = inputSampleRate / targetRate;
    const newLength = Math.round(float32Array.length / ratio);
    samples = new Float32Array(newLength);
    let offsetResult = 0;
    let offsetBuffer = 0;
    while (offsetResult < samples.length) {
      const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
      let accum = 0;
      let count = 0;
      for (let i = offsetBuffer; i < nextOffsetBuffer && i < float32Array.length; i++) {
        accum += float32Array[i];
        count++;
      }
      samples[offsetResult] = count ? accum / count : 0;
      offsetResult++;
      offsetBuffer = nextOffsetBuffer;
    }
  }
  const pcm16 = new Int16Array(samples.length);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return pcm16.buffer;
}

function startFullAudioRecorder(stream) {
  try {
    state.recordedChunks = [];
    const options = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
      ? { mimeType: "audio/webm;codecs=opus", audioBitsPerSecond: 32000 }
      : { audioBitsPerSecond: 32000 };
    const mr = new MediaRecorder(stream, options);
    mr.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) state.recordedChunks.push(e.data);
    };
    mr.start(3000);
    state.mediaRecorder = mr;
  } catch (_) {
    state.mediaRecorder = null;
  }
}

async function stopAndSaveFullAudio(meetingId) {
  const mr = state.mediaRecorder;
  state.mediaRecorder = null;
  if (!mr || mr.state === "inactive") return;

  await new Promise((resolve) => {
    mr.onstop = resolve;
    try { mr.stop(); } catch (_) { resolve(); }
  });

  if (!state.recordedChunks.length || !meetingId) return;
  const blob = new Blob(state.recordedChunks, { type: "audio/webm" });
  state.recordedChunks = [];
  if (blob.size < 2000) return;

  try {
    const form = new FormData();
    form.append("file", blob, "recording.webm");
    await api(`/api/meetings/${meetingId}/save-audio`, { method: "POST", body: form });
    if (state.currentMeeting?.id === meetingId) {
      state.currentMeeting.has_audio = true;
    }
  } catch (_) {}
}

function encodeWav16kMono(int16Samples) {
  const sampleRate = 16000;
  const numChannels = 1;
  const bytesPerSample = 2;
  const dataSize = int16Samples.length * bytesPerSample;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);
  const writeStr = (off, s) => {
    for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i));
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + dataSize, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, numChannels, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * numChannels * bytesPerSample, true);
  view.setUint16(32, numChannels * bytesPerSample, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, dataSize, true);
  let offset = 44;
  for (let i = 0; i < int16Samples.length; i++) {
    view.setInt16(offset, int16Samples[i], true);
    offset += 2;
  }
  return new Blob([buffer], { type: "audio/wav" });
}

function concatInt16Arrays(chunks) {
  let total = 0;
  for (const c of chunks) total += c.length;
  const out = new Int16Array(total);
  let pos = 0;
  for (const c of chunks) {
    out.set(c, pos);
    pos += c.length;
  }
  return out;
}

function updateLiveAudioMeter(rms) {
  const fill = $("liveAudioMeterFill");
  if (!fill) return;
  const pct = Math.min(100, Math.round(rms * 420));
  fill.style.width = `${pct}%`;
}

function createChannelVadCapture(audioCtx, mediaStream, channelName, onFlushWav) {
  const SAMPLE_RATE = 16000;
  const OVERLAP_SAMPLES = Math.round(1.5 * SAMPLE_RATE); // 1,5 s de sobreposição
  const MIN_SPEECH_SAMPLES = Math.round(2.2 * SAMPLE_RATE);
  const MAX_CHUNK_SAMPLES = Math.round(12.0 * SAMPLE_RATE);
  const SILENCE_HANGOVER_MS = 1150;
  const VAD_RMS_THRESHOLD = 0.011;

  const src = audioCtx.createMediaStreamSource(mediaStream);
  const processor = audioCtx.createScriptProcessor(4096, 1, 1);
  // Conecta com ganho 0 ao destino para o ScriptProcessor rodar sem dar eco/retorno de áudio
  const silentSink = audioCtx.createGain();
  silentSink.gain.value = 0;
  src.connect(processor);
  processor.connect(silentSink);
  silentSink.connect(audioCtx.destination);

  let bufChunks = [];
  let bufSamples = 0;
  let overlapTail = new Int16Array(0);
  let hasSpeech = false;
  let lastSpeechAt = 0;
  let stopped = false;

  const flush = (force = false) => {
    if (!bufSamples) return;
    const raw = concatInt16Arrays(bufChunks);
    bufChunks = [];
    bufSamples = 0;

    const shouldSend = hasSpeech && (raw.length >= Math.round(0.6 * SAMPLE_RATE) || force);
    hasSpeech = false;

    if (!shouldSend) {
      // Guarda apenas uma cauda curta se for silêncio
      overlapTail = raw.length > OVERLAP_SAMPLES ? raw.slice(raw.length - OVERLAP_SAMPLES) : raw;
      return;
    }

    // Pré-anexa 1,5 s de overlap do bloco anterior para nunca cortar palavras na fronteira
    const combined = overlapTail.length > 0 ? concatInt16Arrays([overlapTail, raw]) : raw;
    overlapTail = raw.length > OVERLAP_SAMPLES ? raw.slice(raw.length - OVERLAP_SAMPLES) : raw;

    const wavBlob = encodeWav16kMono(combined);
    onFlushWav(wavBlob, channelName);
  };

  processor.onaudioprocess = (e) => {
    if (stopped) return;
    const input = e.inputBuffer.getChannelData(0);
    // RMS leve em CPU
    let sumSq = 0;
    for (let i = 0; i < input.length; i += 2) {
      const s = input[i];
      sumSq += s * s;
    }
    const rms = Math.sqrt(sumSq / Math.max(1, input.length / 2));
    updateLiveAudioMeter(rms);

    const pcmBuf = downsampleTo16kPCM(input, audioCtx.sampleRate);
    const pcm16 = new Int16Array(pcmBuf);
    const now = Date.now();

    if (rms >= VAD_RMS_THRESHOLD) {
      hasSpeech = true;
      lastSpeechAt = now;
    }

    // Só acumula quando já há fala ou mantém pré-buffer curto (0,75 s) antes da fala começar
    bufChunks.push(pcm16);
    bufSamples += pcm16.length;

    if (!hasSpeech && bufSamples > Math.round(0.9 * SAMPLE_RATE)) {
      const flat = concatInt16Arrays(bufChunks);
      const keep = flat.slice(Math.max(0, flat.length - Math.round(0.6 * SAMPLE_RATE)));
      bufChunks = [keep];
      bufSamples = keep.length;
      return;
    }

    if (hasSpeech) {
      const silenceElapsed = now - lastSpeechAt;
      const reachedPause = bufSamples >= MIN_SPEECH_SAMPLES && silenceElapsed >= SILENCE_HANGOVER_MS;
      const reachedMax = bufSamples >= MAX_CHUNK_SAMPLES;
      if (reachedPause || reachedMax) {
        flush(false);
      }
    }
  };

  return {
    flush: () => flush(true),
    stop: () => {
      stopped = true;
      flush(true);
      try { processor.disconnect(); } catch (_) {}
      try { src.disconnect(); } catch (_) {}
      try { silentSink.disconnect(); } catch (_) {}
    },
  };
}

function enqueueChunkTranscription(meetingId, wavBlob, channelName) {
  if (!meetingId || !wavBlob || wavBlob.size < 600) return;
  const elapsedSec = state.liveRecStartedAt
    ? Math.max(0, (Date.now() - state.liveRecStartedAt) / 1000 - 2.0)
    : -1;
  state.chunkUploadQueue = state.chunkUploadQueue
    .then(async () => {
      if (!state.currentMeeting || state.currentMeeting.id !== meetingId) return;
      const form = new FormData();
      form.append("file", wavBlob, `chunk_${channelName}.wav`);
      form.append("channel", channelName);
      form.append("previous_tail", state.channelTails[channelName] || "");
      if (elapsedSec >= 0) form.append("offset_sec", elapsedSec.toFixed(1));

      const ib = $("interimBox");
      const it = $("interimText");
      if (ib && it && state.isListening) {
        ib.classList.remove("hidden");
        it.textContent = channelName === "system" ? "Transcrevendo áudio do PC…" : "Transcrevendo fala…";
      }

      const res = await api(`/api/meetings/${meetingId}/transcribe-chunk`, { method: "POST", body: form });
      if (ib && it) {
        ib.classList.add("hidden");
        it.textContent = "";
      }
      if (!res.skipped && res.segment && state.currentMeeting?.id === meetingId) {
        state.currentMeeting.transcript.push(res.segment);
        state.channelTails[channelName] = res.text || res.segment.text || "";
        renderTranscript(state.currentMeeting.transcript);
        updateMeetingStage();
      }
    })
    .catch((err) => {
      if ($("interimBox")) $("interimBox").classList.add("hidden");
      toast(err.message || "Erro ao transcrever bloco de áudio.", "error");
    });
}

async function acquireAudioStreamsBySource(source) {
  const streams = [];
  let micStream = null;
  let sysStream = null;

  if (source === "mic" || source === "both") {
    // Microfone (sala/voz própria): filtros ATIVOS (eco, ruído e ganho)
    const audioConstraint = state.selectedMicId
      ? { deviceId: { exact: state.selectedMicId }, echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 }
      : { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 };
    micStream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraint });
    streams.push(micStream);
  }
  if (source === "system" || source === "both") {
    // Áudio do PC/Aba (Teams/Meet/Zoom): filtros DESATIVADOS para preservar nitidez da voz remota
    try {
      sysStream = await navigator.mediaDevices.getDisplayMedia({
        video: true,
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
      });
    } catch (_) {
      sysStream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
    }
    sysStream.getVideoTracks().forEach((t) => t.stop());
    if (!sysStream.getAudioTracks().length) {
      throw new Error("Marque 'Compartilhar áudio' ao selecionar a janela ou guia.");
    }
    streams.push(sysStream);
  }
  return { streams, micStream, sysStream };
}

async function startListening() {
  if (!state.currentMeeting) return;
  pauseWakeWordTemporarily();
  stopMicTest();
  const engine = state.config?.live_transcription_mode || "slot_stt";
  const sttSlot = state.preferences?.ai?.stt_provider || "groq_whisper";
  const isLocalOnly = Boolean(state.currentMeeting.local_only || state.preferences?.ai?.preset === "local_only");
  const source = state.audioSource;

  if (isLocalOnly || engine === "browser" || sttSlot === "local_whisper") {
    startBrowserSpeech();
    return;
  }

  const useGeminiLiveWs = engine === "gemini_live" && sttSlot === "gemini_live";

  try {
    setStatus("Conectando…", "busy");
    const { streams, micStream, sysStream } = await acquireAudioStreamsBySource(source);

    state.mediaStreams = streams;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    const audioCtx = new AudioCtx();
    state.audioCtx = audioCtx;

    // Gravação integral contínua em disco local (.webm) para auditoria e reprocessamento
    const merger = audioCtx.createGain();
    const recordDest = audioCtx.createMediaStreamDestination();
    for (const st of streams) audioCtx.createMediaStreamSource(st).connect(merger);
    merger.connect(recordDest);
    startFullAudioRecorder(recordDest.stream);

    if (!useGeminiLiveWs) {
      // Rodada 2: Pipeline Profissional VAD + 16 kHz Mono + Overlap 1,5s + Glossário + Separação Mic vs PC
      const meetingId = state.currentMeeting.id;
      state.vadCaptures = [];
      state.channelTails = {};
      state.chunkUploadQueue = Promise.resolve();

      const onFlush = (wavBlob, chName) => enqueueChunkTranscription(meetingId, wavBlob, chName);
      if (micStream) {
        state.vadCaptures.push(createChannelVadCapture(audioCtx, micStream, "mic", onFlush));
      }
      if (sysStream) {
        state.vadCaptures.push(createChannelVadCapture(audioCtx, sysStream, "system", onFlush));
      }

      state.isListening = true;
      updateListenButton(true);
      const hint = $("liveEngineHint");
      if (hint) {
        const chTxt = source === "both" ? "Mic + PC separados" : source === "system" ? "Áudio PC (filtros OFF)" : "Microfone (filtros ON)";
        hint.textContent = `${chTxt} · VAD + 16 kHz + Overlap 1,5s · Glossário CPA ativo`;
      }
      setStatus("Ouvindo", "live");
      startAutoAnalyzeLoop();
      return;
    }

    // Modo WebSocket Gemini Live Streaming
    const processor = audioCtx.createScriptProcessor(4096, 1, 1);
    state.processorNode = processor;
    const silentSink = audioCtx.createGain();
    silentSink.gain.value = 0;
    merger.connect(processor);
    processor.connect(silentSink);
    silentSink.connect(audioCtx.destination);

    const wsProto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${wsProto}://${location.host}/ws/live-transcribe/${state.currentMeeting.id}`);
    ws.binaryType = "arraybuffer";
    state.ws = ws;

    ws.onopen = () => {
      state.isListening = true;
      updateListenButton(true);
      startAutoAnalyzeLoop();
    };

    ws.onmessage = (evt) => {
      const data = JSON.parse(evt.data);
      if (data.type === "status") {
        setStatus(data.status === "connected" ? "Ouvindo" : data.message, data.status === "connected" ? "live" : "busy");
      } else if (data.type === "interim") {
        $("interimBox").classList.remove("hidden");
        $("interimText").textContent = data.text;
      } else if (data.type === "final") {
        $("interimBox").classList.add("hidden");
        $("interimText").textContent = "";
        if (data.segment && state.currentMeeting) {
          state.currentMeeting.transcript.push(data.segment);
          renderTranscript(state.currentMeeting.transcript);
          updateMeetingStage();
        }
      } else if (data.type === "error") {
        setStatus("Erro", "error");
        toast(data.message, "error");
        stopListening();
      }
    };

    ws.onerror = () => {
      toast("Falha na conexão de áudio ao vivo.", "error");
      stopListening();
    };
    ws.onclose = () => { if (state.isListening) stopListening(); };

    processor.onaudioprocess = (e) => {
      const input = e.inputBuffer.getChannelData(0);
      let sumSq = 0;
      for (let i = 0; i < input.length; i += 4) sumSq += input[i] * input[i];
      updateLiveAudioMeter(Math.sqrt(sumSq / Math.max(1, input.length / 4)));
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(downsampleTo16kPCM(input, audioCtx.sampleRate));
      }
    };
  } catch (err) {
    toast(err.message || "Não foi possível iniciar o áudio.", "error");
    stopListening();
  }
}

async function startBrowserSpeech() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    toast("Navegador sem suporte a reconhecimento de voz. Use Chrome/Edge ou Gemini Live.", "error");
    return;
  }

  // Também grava o áudio localmente para permitir reprocessar em alta precisão depois
  try {
    const audioConstraint = state.selectedMicId ? { deviceId: { exact: state.selectedMicId } } : true;
    const micStream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraint });
    state.mediaStreams = [micStream];
    startFullAudioRecorder(micStream);
  } catch (_) {}

  const rec = new SpeechRecognition();
  rec.lang = "pt-BR";
  rec.continuous = true;
  rec.interimResults = true;
  state.speechRec = rec;

  rec.onstart = () => {
    state.isListening = true;
    updateListenButton(true);
    setStatus("Ouvindo", "live");
    startAutoAnalyzeLoop();
  };

  rec.onresult = async (event) => {
    let interimStr = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const res = event.results[i];
      const txt = res[0].transcript.trim();
      if (res.isFinal && txt) {
        $("interimBox").classList.add("hidden");
        await appendTranscriptSegment(txt, "Sala", "browser");
      } else {
        interimStr += txt + " ";
      }
    }
    if (interimStr.trim()) {
      $("interimBox").classList.remove("hidden");
      $("interimText").textContent = interimStr.trim();
    }
  };

  rec.onend = () => {
    if (state.isListening && state.speechRec === rec) {
      try { rec.start(); } catch (_) {}
    }
  };

  rec.start();
}

async function stopListening() {
  const activeMeetingId = state.currentMeeting?.id;
  state.isListening = false;
  updateListenButton(false);
  stopAutoAnalyzeLoop();
  resumeWakeWordIfArmed();
  $("interimBox").classList.add("hidden");

  if (state.vadCaptures?.length) {
    const caps = state.vadCaptures;
    state.vadCaptures = [];
    for (const c of caps) {
      try { c.stop(); } catch (_) {}
    }
  }
  updateLiveAudioMeter(0);

  if (state.speechRec) {
    const rec = state.speechRec;
    state.speechRec = null;
    try { rec.stop(); } catch (_) {}
  }
  if (state.ws) {
    try {
      if (state.ws.readyState === WebSocket.OPEN) state.ws.send("STOP");
      state.ws.close();
    } catch (_) {}
    state.ws = null;
  }

  await stopAndSaveFullAudio(activeMeetingId);
  await state.chunkUploadQueue.catch(() => {});

  if (state.processorNode) {
    try { state.processorNode.disconnect(); } catch (_) {}
    state.processorNode = null;
  }
  if (state.audioCtx) {
    try { state.audioCtx.close(); } catch (_) {}
    state.audioCtx = null;
  }
  for (const st of state.mediaStreams) st.getTracks().forEach((t) => t.stop());
  state.mediaStreams = [];
  setStatus("Pronto", "idle");
}

function updateListenButton(active) {
  $("btnToggleListen").classList.toggle("recording", active);
  $("listenLabel").textContent = active ? "Parar" : "Gravar";
  // Reuniões longas (1h+): impede a tela/notebook de entrar em repouso enquanto grava
  if (active) {
    acquireScreenWakeLock();
    startLiveRecTimer();
    if (!state.currentMeeting?.live_analysis?.summary) {
      switchLeftTab("transcript");
    }
  } else {
    stopLiveRecTimer();
    if (!wakeWord.armed) releaseScreenWakeLock();
  }
  updateMeetingStage();
}

// Evita perder o áudio da reunião se a aba for fechada por engano durante a gravação
window.addEventListener("beforeunload", (e) => {
  if (state.isListening) {
    e.preventDefault();
    e.returnValue = "A gravação da reunião ainda está em andamento.";
  }
});

function startAutoAnalyzeLoop() {
  stopAutoAnalyzeLoop();
  const sec = state.config?.auto_analyze_interval_sec ?? 60;
  if (sec <= 0) return;
  state.autoAnalyzeTimer = setInterval(() => {
    if (state.analyzing || !state.currentMeeting) return;
    if ((state.currentMeeting.transcript || []).length > state.segmentsAtLastAnalysis) {
      runLiveAnalysis(true);
    }
  }, Math.max(20, sec) * 1000);
}

function stopAutoAnalyzeLoop() {
  if (state.autoAnalyzeTimer) {
    clearInterval(state.autoAnalyzeTimer);
    state.autoAnalyzeTimer = null;
  }
}

// ─── Ações de Pós-Reunião & IA ───────────────────────────────────────────────

async function appendTranscriptSegment(text, speaker = "Sala", source = "manual") {
  if (!state.currentMeeting || !text.trim()) return;
  const res = await api(`/api/meetings/${state.currentMeeting.id}/transcript`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ speaker, text, source }),
  });
  state.currentMeeting.transcript.push(res.segment);
  renderTranscript(state.currentMeeting.transcript);
  updateMeetingStage();
}

async function handleRenameSpeaker(oldName) {
  if (!state.currentMeeting || !oldName) return;
  const newName = prompt(`Renomear "${oldName}" em toda a reunião para:`, oldName);
  if (!newName || newName.trim() === oldName) return;
  try {
    const res = await api(`/api/meetings/${state.currentMeeting.id}/rename-speaker`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ old_name: oldName, new_name: newName.trim() }),
    });
    state.currentMeeting = res.meeting;
    renderCurrentMeeting();
    toast(`${res.changed} fala(s) atualizada(s) para "${newName.trim()}".`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function handleDeleteSegment(segId) {
  if (!state.currentMeeting || !segId) return;
  try {
    await api(`/api/meetings/${state.currentMeeting.id}/transcript/${segId}`, { method: "DELETE" });
    state.currentMeeting.transcript = state.currentMeeting.transcript.filter((s) => s.id !== segId);
    renderTranscript(state.currentMeeting.transcript);
  } catch (err) {
    toast(err.message, "error");
  }
}

async function handleCycleResolution(resId, currentStatus) {
  if (!state.currentMeeting || !resId) return;
  const nextStatus = RESOLUTION_CYCLE[currentStatus] || "aprovada";
  try {
    await api(`/api/meetings/${state.currentMeeting.id}/resolutions/${resId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: nextStatus }),
    });
    for (const r of state.currentMeeting.live_analysis?.resolutions || []) {
      if (r.id === resId) r.status = nextStatus;
    }
    renderAnalysis(state.currentMeeting.live_analysis);
  } catch (err) {
    toast(err.message, "error");
  }
}

async function handleAudioUpload(file) {
  if (!file || !state.currentMeeting) return;
  setStatus("Transcrevendo…", "busy");
  const form = new FormData();
  form.append("file", file);

  try {
    const res = await api(`/api/meetings/${state.currentMeeting.id}/upload-audio`, { method: "POST", body: form });
    state.currentMeeting = await api(`/api/meetings/${state.currentMeeting.id}`);
    renderCurrentMeeting();
    await refreshMeetingsList();
    switchLeftTab("transcript");
    setStatus("Pronto", "idle");
    toast(`Áudio transcrito (${res.added_count} falas).`, "success");
  } catch (err) {
    setStatus("Erro", "error");
    toast(err.message, "error");
  }
}

async function runLiveAnalysis(silent = false) {
  if (!state.currentMeeting || state.analyzing) return;
  state.analyzing = true;
  $("btnAnalyzeNow").disabled = true;
  if (!silent) setStatus("Analisando…", "busy");

  try {
    const analysis = await api(`/api/meetings/${state.currentMeeting.id}/analyze`, { method: "POST" });
    state.currentMeeting.live_analysis = analysis;
    state.segmentsAtLastAnalysis = (state.currentMeeting.transcript || []).length;
    renderAnalysis(analysis);
    setStatus(state.isListening ? "Ouvindo" : "Pronto", state.isListening ? "live" : "idle");
  } catch (err) {
    setStatus("Erro", "error");
    toast(err.message, "error");
  } finally {
    state.analyzing = false;
    $("btnAnalyzeNow").disabled = false;
  }
}

async function runFinalMinutes() {
  if (!state.currentMeeting) return;
  $("btnGenerateMinutes").disabled = true;
  setStatus("Gerando ata…", "busy");

  try {
    const minutes = await api(`/api/meetings/${state.currentMeeting.id}/minutes`, { method: "POST" });
    state.currentMeeting.final_minutes = minutes;
    closeMinutesEditor();
    renderMinutes(minutes);
    switchLeftTab("minutes");
    await refreshMeetingsList();
    setStatus("Pronto", "idle");
    toast("Ata executiva pronta.", "success");
    if (state.currentMeeting.closing?.status !== "confirmed") openClosing();
  } catch (err) {
    setStatus("Erro", "error");
    toast(err.message, "error");
  } finally {
    $("btnGenerateMinutes").disabled = false;
  }
}

async function saveEditedMinutes() {
  if (!state.currentMeeting) return;
  const md = $("minutesEditorArea").value;
  try {
    const updated = await api(`/api/meetings/${state.currentMeeting.id}/minutes`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ markdown: md }),
    });
    state.currentMeeting.final_minutes = updated;
    closeMinutesEditor();
    renderMinutes(updated);
    toast("Ata salva.", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function runReprocess() {
  if (!state.currentMeeting) return;
  const focus = $("reprocessFocusInput").value.trim();
  const retranscribe = $("reprocessRetranscribeChk").checked;
  $("reprocessModal").classList.add("hidden");
  setStatus("Reprocessando…", "busy");

  try {
    const res = await api(`/api/meetings/${state.currentMeeting.id}/reprocess`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ focus, retranscribe_audio: retranscribe }),
    });
    state.currentMeeting = res.meeting;
    renderCurrentMeeting();
    switchLeftTab("minutes");
    setStatus("Pronto", "idle");
    toast("Reunião reprocessada com sucesso.", "success");
  } catch (err) {
    setStatus("Erro", "error");
    toast(err.message, "error");
  }
}

async function sendChatQuestion(question) {
  if (!state.currentMeeting || !question.trim()) return;
  switchRightTab("chat");
  $("btnSendChat").disabled = true;
  const tempHistory = [...(state.currentMeeting.chat_history || []), { role: "user", text: question, time: "agora" }];
  renderChat(tempHistory);

  try {
    const res = await api(`/api/meetings/${state.currentMeeting.id}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
    state.currentMeeting.chat_history = res.chat_history;
    renderChat(res.chat_history);
    if (res.executed_actions?.length) {
      await refreshAgenda();
      toast(`${res.executed_actions.length} item(ns) criado(s) automaticamente na Agenda.`, "success");
    }
  } catch (err) {
    renderChat(state.currentMeeting.chat_history || []);
    toast(err.message, "error");
  } finally {
    $("btnSendChat").disabled = false;
  }
}

async function sendAgendaNaturalCommand(text) {
  if (!text.trim()) return;
  const btn = $("btnSendAgendaCommand");
  const replyBox = $("agendaCommandReply");
  btn.disabled = true;
  replyBox.textContent = "Processando comando…";
  replyBox.classList.remove("hidden");

  try {
    const res = await api("/api/assistant/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: text }),
    });
    replyBox.textContent = res.answer || "Concluído.";
    await refreshAgenda();
    if (res.executed_actions?.length) {
      toast(`${res.executed_actions.length} item(ns) atualizado(s) na Agenda!`, "success");
    }
  } catch (err) {
    replyBox.textContent = err.message;
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
}

// ─── Comandos Rápidos por Voz no Chat/Agenda (Contínuo, sem corte no meio da frase) ─
let voiceCmdRec = null;
let voiceCmdActive = false;

function toggleVoiceCommand(targetMode) {
  const isAgenda = targetMode === "agenda";
  const btn = isAgenda ? $("btnVoiceAgenda") : $("btnVoiceChat");
  const input = isAgenda ? $("agendaCommandInput") : $("chatInput");

  // Se já está ouvindo -> usuário decidiu parar e enviar agora!
  if (voiceCmdActive && voiceCmdRec) {
    voiceCmdActive = false;
    try { voiceCmdRec.stop(); } catch (_) {}
    voiceCmdRec = null;
    $("btnVoiceChat")?.classList.remove("listening");
    $("btnVoiceAgenda")?.classList.remove("listening");
    input.placeholder = isAgenda
      ? "Fale ou digite… ex.: 'reunião de alinhamento amanhã às 10h; prazo entrega proposta sexta'"
      : "Pergunte ou peça algo (ex.: agendar reunião, criar lembrete)…";
    const spoken = input.value.trim();
    if (spoken) {
      input.value = "";
      if (isAgenda) sendAgendaNaturalCommand(spoken);
      else sendChatQuestion(spoken);
    }
    return;
  }

  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    openVoiceLiveModal();
    return;
  }

  voiceCmdActive = true;
  let accumulatedFinal = input.value.trim() ? input.value.trim() + " " : "";

  const startChunk = () => {
    if (!voiceCmdActive) return;
    const rec = new SpeechRecognition();
    rec.lang = "pt-BR";
    rec.continuous = true;
    rec.interimResults = true;
    voiceCmdRec = rec;

    btn.classList.add("listening");
    input.placeholder = "Ouvindo… fale com calma e toque no mic de novo para enviar";

    let sessionFinal = "";
    rec.onresult = (event) => {
      let interim = "";
      sessionFinal = "";
      for (let i = 0; i < event.results.length; i++) {
        const t = event.results[i][0].transcript;
        if (event.results[i].isFinal) sessionFinal += t + " ";
        else interim += t;
      }
      input.value = (accumulatedFinal + sessionFinal + interim).trim();
    };

    rec.onerror = (e) => {
      if (e.error === "not-allowed" || e.error === "service-not-allowed") {
        voiceCmdActive = false;
        btn.classList.remove("listening");
        toast("Permita o microfone no navegador.", "error");
      }
    };

    rec.onend = () => {
      // No celular o SpeechRecognition fecha sozinho em pausas curtas:
      // NÃO envia no meio da fala — guarda o texto e continua ouvindo até o usuário tocar para enviar!
      if (sessionFinal.trim()) {
        accumulatedFinal = (accumulatedFinal + sessionFinal).trim() + " ";
      }
      if (voiceCmdActive) {
        setTimeout(startChunk, 120);
      } else {
        voiceCmdRec = null;
        btn.classList.remove("listening");
      }
    };

    try { rec.start(); } catch (_) {}
  };

  startChunk();
}

// ─── Assistente de Voz Bidirecional ao Vivo (Gemini 3.8 Live) ────────────────

const voiceLive = {
  ws: null,
  audioCtx: null,
  playCtx: null,
  stream: null,
  processor: null,
  connected: false,
  vadMode: "auto", // "auto" (1.6s pausa longa) | "manual" (tocar p/ falar, zero corte)
  muted: false,
  manualTalking: false,
  nextPlayTime: 0,
  activeSources: [],
  speakTimer: null,
  currentUserBubble: null,
  currentAuraBubble: null,
};

function setVoiceOrbState(mode, label) {
  const orb = $("voiceOrb");
  if (orb) {
    orb.classList.remove("listening", "speaking");
    if (mode === "listening") orb.classList.add("listening");
    if (mode === "speaking") orb.classList.add("speaking");
  }
  if ($("voiceStateLabel") && label) $("voiceStateLabel").textContent = label;
}

function appendVoiceMessage(role, text, appendToCurrent = false) {
  const feed = $("voiceTranscriptFeed");
  if (!feed || !text) return;
  const hint = feed.querySelector(".voice-hint");
  if (hint) hint.remove();

  if (appendToCurrent) {
    const key = role === "user" ? "currentUserBubble" : "currentAuraBubble";
    if (!voiceLive[key]) {
      const el = document.createElement("div");
      el.className = `voice-msg ${role}`;
      el.textContent = text;
      feed.appendChild(el);
      voiceLive[key] = el;
    } else {
      voiceLive[key].textContent += text;
    }
  } else {
    const el = document.createElement("div");
    el.className = `voice-msg ${role}`;
    el.textContent = text;
    feed.appendChild(el);
  }
  feed.scrollTop = feed.scrollHeight;
}

function stopAuraAudioPlayback() {
  for (const src of voiceLive.activeSources) {
    try { src.stop(); } catch (_) {}
  }
  voiceLive.activeSources = [];
  voiceLive.nextPlayTime = 0;
  clearTimeout(voiceLive.speakTimer);
}

function playPcm24kChunk(arrayBuffer) {
  if (!voiceLive.playCtx) {
    const AC = window.AudioContext || window.webkitAudioContext;
    voiceLive.playCtx = new AC({ sampleRate: 24000 });
  }
  const ctx = voiceLive.playCtx;
  if (ctx.state === "suspended") ctx.resume().catch(() => {});

  const pcm16 = new Int16Array(arrayBuffer);
  if (!pcm16.length) return;

  const float32 = new Float32Array(pcm16.length);
  for (let i = 0; i < pcm16.length; i++) {
    float32[i] = pcm16[i] / 32768.0;
  }

  const audioBuffer = ctx.createBuffer(1, float32.length, 24000);
  audioBuffer.getChannelData(0).set(float32);

  const src = ctx.createBufferSource();
  src.buffer = audioBuffer;
  src.connect(ctx.destination);

  const now = ctx.currentTime;
  const startAt = Math.max(now + 0.015, voiceLive.nextPlayTime);
  src.start(startAt);
  voiceLive.nextPlayTime = startAt + audioBuffer.duration;
  voiceLive.activeSources.push(src);

  src.onended = () => {
    const idx = voiceLive.activeSources.indexOf(src);
    if (idx >= 0) voiceLive.activeSources.splice(idx, 1);
  };

  setVoiceOrbState("speaking", "AURA falando…");
  clearTimeout(voiceLive.speakTimer);
  const msRemaining = Math.max(200, (voiceLive.nextPlayTime - ctx.currentTime) * 1000 + 180);
  voiceLive.speakTimer = setTimeout(() => {
    if (!voiceLive.connected) return;
    if (voiceLive.vadMode === "manual") {
      setVoiceOrbState("idle", voiceLive.manualTalking ? "Ouvindo você… toque em Enviar quando terminar" : "Toque em Falar quando quiser responder");
    } else {
      setVoiceOrbState(voiceLive.muted ? "idle" : "listening", voiceLive.muted ? "Microfone mutado" : "Ouvindo você…");
    }
  }, msRemaining);
}

function updateVoiceButtons() {
  const mainBtn = $("btnVoicePrimaryAction");
  const muteBtn = $("btnVoiceMute");
  const hangBtn = $("btnVoiceHangup");
  if (!mainBtn) return;

  if (!voiceLive.connected) {
    mainBtn.textContent = "Iniciar conversa";
    mainBtn.classList.remove("talking");
    mainBtn.classList.remove("hidden");
    muteBtn?.classList.add("hidden");
    hangBtn?.classList.add("hidden");
    return;
  }

  hangBtn?.classList.remove("hidden");
  if (voiceLive.vadMode === "manual") {
    muteBtn?.classList.add("hidden");
    mainBtn.classList.remove("hidden");
    if (voiceLive.manualTalking) {
      mainBtn.textContent = "Terminar fala e enviar";
      mainBtn.classList.add("talking");
    } else {
      mainBtn.textContent = "Toque para falar";
      mainBtn.classList.remove("talking");
    }
  } else {
    mainBtn.classList.add("hidden");
    muteBtn?.classList.remove("hidden");
    if (muteBtn) muteBtn.textContent = voiceLive.muted ? "Retomar mic" : "Mutar mic";
  }
}

async function startVoiceLiveSession() {
  await stopVoiceLiveSession(false);

  // Cria AudioContexts diretamente no clique do usuário (obrigatório em iOS/Android)
  const AC = window.AudioContext || window.webkitAudioContext;
  voiceLive.playCtx = new AC({ sampleRate: 24000 });
  voiceLive.audioCtx = new AC();
  await Promise.all([
    voiceLive.playCtx.resume().catch(() => {}),
    voiceLive.audioCtx.resume().catch(() => {}),
  ]);

  setVoiceOrbState("idle", "Autorizando microfone…");
  try {
    voiceLive.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        channelCount: 1,
      },
    });
  } catch (err) {
    setVoiceOrbState("idle", "Microfone bloqueado — permita o acesso e tente de novo");
    toast("Não foi possível abrir o microfone: " + err.message, "error");
    return;
  }

  setVoiceOrbState("idle", "Conectando à AURA ao vivo…");
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const params = new URLSearchParams({
    meeting_id: state.currentMeeting?.id || "",
    vault_id: state.activeVaultId || "geral",
    vad_mode: voiceLive.vadMode,
  });
  const ws = new WebSocket(`${proto}://${location.host}/ws/voice-assistant?${params.toString()}`);
  ws.binaryType = "arraybuffer";
  voiceLive.ws = ws;

  ws.onopen = () => {
    const srcNode = voiceLive.audioCtx.createMediaStreamSource(voiceLive.stream);
    const proc = voiceLive.audioCtx.createScriptProcessor(4096, 1, 1);
    const nativeRate = voiceLive.audioCtx.sampleRate;
    proc.onaudioprocess = (ev) => {
      if (!voiceLive.ws || voiceLive.ws.readyState !== WebSocket.OPEN) return;
      if (!voiceLive.connected || voiceLive.muted) return;
      if (voiceLive.vadMode === "manual" && !voiceLive.manualTalking) return;
      const pcmBuf = downsampleTo16kPCM(ev.inputBuffer.getChannelData(0), nativeRate);
      voiceLive.ws.send(pcmBuf);
    };
    srcNode.connect(proc);
    proc.connect(voiceLive.audioCtx.destination);
    voiceLive.processor = proc;
  };

  ws.onmessage = async (ev) => {
    if (ev.data instanceof ArrayBuffer) {
      playPcm24kChunk(ev.data);
      return;
    }
    let data = {};
    try { data = JSON.parse(ev.data); } catch { return; }

    if (data.type === "status") {
      if (data.status === "connected") {
        voiceLive.connected = true;
        voiceLive.muted = false;
        voiceLive.manualTalking = false;
        updateVoiceButtons();
        if (voiceLive.vadMode === "manual") {
          setVoiceOrbState("idle", "Conectada! Toque em 'Toque para falar' abaixo");
        } else {
          setVoiceOrbState("listening", "Ouvindo você… pode falar com calma");
        }
      } else {
        setVoiceOrbState("idle", data.message || "Conectando…");
      }
    } else if (data.type === "input_transcript" && data.text) {
      voiceLive.currentAuraBubble = null;
      appendVoiceMessage("user", data.text, true);
    } else if (data.type === "output_transcript" && data.text) {
      voiceLive.currentUserBubble = null;
      appendVoiceMessage("aura", data.text, true);
    } else if (data.type === "interrupted") {
      stopAuraAudioPlayback();
      voiceLive.currentAuraBubble = null;
      setVoiceOrbState("listening", "Ouvindo você…");
    } else if (data.type === "turn_complete") {
      voiceLive.currentUserBubble = null;
      voiceLive.currentAuraBubble = null;
    } else if (data.type === "action") {
      appendVoiceMessage("action", `✓ ${data.label || "Ação executada"}`, false);
      if (data.area === "agenda") refreshAgenda();
      if (data.area === "sharepoint") refreshSharePoint(true);
      if (data.area === "meeting" && state.currentMeeting) {
        selectMeeting(state.currentMeeting.id).catch(() => {});
      }
    } else if (data.type === "error") {
      toast(data.message || "Erro na conversa por voz.", "error");
      stopVoiceLiveSession(false);
    }
  };

  ws.onclose = () => {
    if (voiceLive.connected) {
      stopVoiceLiveSession(false);
    }
  };
}

async function stopVoiceLiveSession(closeModal = false) {
  voiceLive.connected = false;
  voiceLive.manualTalking = false;
  voiceLive.muted = false;
  voiceLive.currentUserBubble = null;
  voiceLive.currentAuraBubble = null;
  stopAuraAudioPlayback();

  if (voiceLive.ws) {
    try {
      if (voiceLive.ws.readyState === WebSocket.OPEN) voiceLive.ws.send("STOP");
      voiceLive.ws.close();
    } catch (_) {}
    voiceLive.ws = null;
  }
  if (voiceLive.processor) {
    try { voiceLive.processor.disconnect(); } catch (_) {}
    voiceLive.processor = null;
  }
  if (voiceLive.stream) {
    voiceLive.stream.getTracks().forEach((t) => t.stop());
    voiceLive.stream = null;
  }
  if (voiceLive.audioCtx) {
    try { await voiceLive.audioCtx.close(); } catch (_) {}
    voiceLive.audioCtx = null;
  }
  if (voiceLive.playCtx) {
    try { await voiceLive.playCtx.close(); } catch (_) {}
    voiceLive.playCtx = null;
  }

  updateVoiceButtons();
  setVoiceOrbState("idle", "Conversa encerrada — toque em Iniciar para retomar");
  if (closeModal) {
    $("voiceLiveModal")?.classList.add("hidden");
    resumeWakeWordIfArmed();
  }
}

function openVoiceLiveModal() {
  pauseWakeWordTemporarily();
  $("voiceLiveModal")?.classList.remove("hidden");
  updateVoiceButtons();
  if (!voiceLive.connected) {
    startVoiceLiveSession();
  }
}

// ─── Tradução Simultânea ao Vivo (Gemini Live Translate / 3.8 Live) ──────────

const translateLive = {
  ws: null,
  audioCtx: null,
  playCtx: null,
  processor: null,
  streams: [],
  nextPlayTime: 0,
  activeSources: [],
  connected: false,
  mode: "direct", // "direct" (Tudo -> Idioma) | "bilateral" (PT <-> Idioma)
  speakAudio: true,
  currentEntryEl: null,
  entries: [], // { orig, trans }
};

function stopTranslateAudioPlayback() {
  translateLive.activeSources.forEach((s) => {
    try { s.stop(); } catch (_) {}
  });
  translateLive.activeSources = [];
  if (translateLive.playCtx) {
    translateLive.nextPlayTime = translateLive.playCtx.currentTime;
  }
}

function playTranslatePcm24k(arrayBuffer) {
  if (!translateLive.speakAudio || !translateLive.playCtx) return;
  const int16 = new Int16Array(arrayBuffer);
  if (!int16.length) return;
  const float32 = new Float32Array(int16.length);
  for (let i = 0; i < int16.length; i++) {
    float32[i] = int16[i] / 32768;
  }
  const buf = translateLive.playCtx.createBuffer(1, float32.length, 24000);
  buf.getChannelData(0).set(float32);
  const src = translateLive.playCtx.createBufferSource();
  src.buffer = buf;
  src.connect(translateLive.playCtx.destination);
  const now = translateLive.playCtx.currentTime;
  const startAt = Math.max(now + 0.015, translateLive.nextPlayTime);
  src.start(startAt);
  translateLive.nextPlayTime = startAt + buf.duration;
  translateLive.activeSources.push(src);
  src.onended = () => {
    const idx = translateLive.activeSources.indexOf(src);
    if (idx >= 0) translateLive.activeSources.splice(idx, 1);
  };
}

function setTranslateStatus(active, text) {
  const dot = $("trLiveDot");
  const lbl = $("trStatusText");
  const btn = $("btnTrToggle");
  if (dot) dot.classList.toggle("active", Boolean(active));
  if (lbl) lbl.textContent = text;
  if (btn) {
    btn.textContent = active ? "Encerrar tradução" : "Iniciar tradução";
    btn.classList.toggle("btn-danger-live", Boolean(active));
    btn.classList.toggle("btn-primary", !active);
  }
}

function ensureTranslateEntry() {
  const feed = $("trSubtitleFeed");
  if (!feed) return null;
  const empty = feed.querySelector(".tr-empty");
  if (empty) empty.remove();
  if (!translateLive.currentEntryEl) {
    const item = { orig: "", trans: "" };
    translateLive.entries.push(item);
    const el = document.createElement("div");
    el.className = "tr-entry";
    el.innerHTML = `<div class="tr-orig"></div><div class="tr-trans"></div>`;
    el._data = item;
    feed.appendChild(el);
    translateLive.currentEntryEl = el;
  }
  return translateLive.currentEntryEl;
}

function appendTranslateSubtitle(kind, deltaText) {
  if (!deltaText) return;
  const el = ensureTranslateEntry();
  if (!el) return;
  if (kind === "orig") {
    el._data.orig += deltaText;
    el.querySelector(".tr-orig").textContent = el._data.orig.trim();
  } else {
    el._data.trans += deltaText;
    el.querySelector(".tr-trans").textContent = el._data.trans.trim();
  }
  const feed = $("trSubtitleFeed");
  if (feed) feed.scrollTop = feed.scrollHeight;
}

function updateTranslateModeUi() {
  const isBi = translateLive.mode === "bilateral";
  document.querySelectorAll("[data-trmode]").forEach((b) => {
    b.classList.toggle("active", b.dataset.trmode === translateLive.mode);
  });
  const lbl = $("trTargetLangLabel");
  if (lbl) lbl.textContent = isBi ? "Outro idioma (com Português)" : "Traduzir para";
  const sel = $("trTargetLang");
  if (sel && isBi && sel.value === "pt") {
    sel.value = "en";
  }
}

async function startTranslateLiveSession() {
  await stopTranslateLiveSession(false);

  const targetLang = $("trTargetLang")?.value || "pt";
  const audioSource = $("trAudioSource")?.value || "mic";
  translateLive.speakAudio = Boolean($("trSpeakAudio")?.checked);

  const AC = window.AudioContext || window.webkitAudioContext;
  translateLive.playCtx = new AC({ sampleRate: 24000 });
  translateLive.audioCtx = new AC();
  await Promise.all([
    translateLive.playCtx.resume().catch(() => {}),
    translateLive.audioCtx.resume().catch(() => {}),
  ]);

  setTranslateStatus(false, audioSource === "system" ? "Selecione a aba/janela e marque Compartilhar áudio…" : "Autorizando microfone…");

  let streams = [];
  try {
    const acquired = await acquireAudioStreamsBySource(audioSource);
    streams = acquired.streams || [];
    translateLive.streams = streams;
  } catch (err) {
    setTranslateStatus(false, "Captura de áudio cancelada ou bloqueada");
    toast(err.message || "Não foi possível capturar o áudio.", "error");
    await stopTranslateLiveSession(false);
    return;
  }

  setTranslateStatus(false, "Conectando intérprete simultâneo…");
  acquireScreenWakeLock().catch(() => {});

  const proto = location.protocol === "https:" ? "wss" : "ws";
  const params = new URLSearchParams({
    mode: translateLive.mode,
    target_lang: targetLang,
    source_lang: "pt",
  });
  const ws = new WebSocket(`${proto}://${location.host}/ws/live-translate?${params.toString()}`);
  ws.binaryType = "arraybuffer";
  translateLive.ws = ws;

  ws.onopen = () => {
    const srcStream = streams[0];
    const srcNode = translateLive.audioCtx.createMediaStreamSource(srcStream);
    const proc = translateLive.audioCtx.createScriptProcessor(4096, 1, 1);
    const nativeRate = translateLive.audioCtx.sampleRate;
    proc.onaudioprocess = (ev) => {
      if (!translateLive.ws || translateLive.ws.readyState !== WebSocket.OPEN) return;
      if (!translateLive.connected) return;
      const pcmBuf = downsampleTo16kPCM(ev.inputBuffer.getChannelData(0), nativeRate);
      translateLive.ws.send(pcmBuf);
    };
    srcNode.connect(proc);
    proc.connect(translateLive.audioCtx.destination);
    translateLive.processor = proc;
  };

  ws.onmessage = (ev) => {
    if (ev.data instanceof ArrayBuffer) {
      playTranslatePcm24k(ev.data);
      return;
    }
    let data = {};
    try { data = JSON.parse(ev.data); } catch { return; }

    if (data.type === "status") {
      if (data.status === "connected") {
        translateLive.connected = true;
        setTranslateStatus(true, data.message || "Tradução simultânea ativa");
      } else {
        setTranslateStatus(false, data.message || "Conectando…");
      }
    } else if (data.type === "input_transcript" && data.text) {
      appendTranslateSubtitle("orig", data.text);
    } else if (data.type === "output_transcript" && data.text) {
      appendTranslateSubtitle("trans", data.text);
    } else if (data.type === "interrupted") {
      stopTranslateAudioPlayback();
    } else if (data.type === "turn_complete") {
      translateLive.currentEntryEl = null;
    } else if (data.type === "error") {
      toast(data.message || "Erro na tradução simultânea.", "error");
      stopTranslateLiveSession(false);
    }
  };

  ws.onclose = () => {
    if (translateLive.connected) {
      stopTranslateLiveSession(false);
    }
  };
}

async function stopTranslateLiveSession(closeModal = false) {
  translateLive.connected = false;
  translateLive.currentEntryEl = null;
  stopTranslateAudioPlayback();

  if (translateLive.ws) {
    try {
      if (translateLive.ws.readyState === WebSocket.OPEN) translateLive.ws.send("STOP");
      translateLive.ws.close();
    } catch (_) {}
    translateLive.ws = null;
  }
  if (translateLive.processor) {
    try { translateLive.processor.disconnect(); } catch (_) {}
    translateLive.processor = null;
  }
  if (translateLive.streams.length) {
    translateLive.streams.forEach((s) => s.getTracks().forEach((t) => t.stop()));
    translateLive.streams = [];
  }
  if (translateLive.audioCtx) {
    try { await translateLive.audioCtx.close(); } catch (_) {}
    translateLive.audioCtx = null;
  }
  if (translateLive.playCtx) {
    try { await translateLive.playCtx.close(); } catch (_) {}
    translateLive.playCtx = null;
  }

  releaseScreenWakeLock().catch(() => {});
  setTranslateStatus(false, "Tradução pausada — clique em Iniciar para retomar");

  if (closeModal) {
    $("translateLiveModal")?.classList.add("hidden");
    resumeWakeWordIfArmed();
  }
}

function openTranslateLiveModal() {
  pauseWakeWordTemporarily();
  updateTranslateModeUi();
  $("translateLiveModal")?.classList.remove("hidden");
}

// ─── Modo Sentinela "Ei, AURA" (Wake Word local estilo Alexa · custo zero) ───

const wakeWord = {
  armed: false,
  paused: false,
  rec: null,
  restartTimer: null,
  wakeLock: null,
  lastTriggerAt: 0,
};

const WAKE_REGEX = /\b(aura|áura|áurea)\b|\b(ei|oi|ok|olá|ola|fala|chama)\s+(laura|aurora|aura|áura)\b/i;

function playWakeChime() {
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    const ctx = new AC();
    const now = ctx.currentTime;
    const playTone = (freq, start, dur) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, start);
      gain.gain.setValueAtTime(0.001, start);
      gain.gain.exponentialRampToValueAtTime(0.16, start + 0.025);
      gain.gain.exponentialRampToValueAtTime(0.001, start + dur);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(start);
      osc.stop(start + dur + 0.02);
    };
    playTone(587.33, now, 0.12); // D5
    playTone(880.0, now + 0.1, 0.18); // A5
    setTimeout(() => ctx.close().catch(() => {}), 500);
  } catch (_) {}
}

async function acquireScreenWakeLock() {
  if (!("wakeLock" in navigator) || wakeWord.wakeLock) return;
  try {
    wakeWord.wakeLock = await navigator.wakeLock.request("screen");
    wakeWord.wakeLock.addEventListener("release", () => {
      wakeWord.wakeLock = null;
    });
  } catch (_) {}
}

function releaseScreenWakeLock() {
  if (wakeWord.wakeLock) {
    wakeWord.wakeLock.release().catch(() => {});
    wakeWord.wakeLock = null;
  }
}

function updateWakeWordUI() {
  const btn = $("btnToggleWakeWord");
  const lbl = $("wakeLabel");
  if (!btn || !lbl) return;
  btn.classList.toggle("armed", wakeWord.armed);
  if (!wakeWord.armed) {
    lbl.textContent = 'Chamar "AURA"';
  } else if (wakeWord.paused) {
    lbl.textContent = '"AURA" em pausa';
  } else {
    lbl.textContent = 'Ouvindo "AURA"…';
  }
}

function stopWakeRecognizer() {
  clearTimeout(wakeWord.restartTimer);
  if (wakeWord.rec) {
    const r = wakeWord.rec;
    wakeWord.rec = null;
    try { r.onend = null; r.onerror = null; r.stop(); } catch (_) {}
  }
}

function pauseWakeWordTemporarily() {
  if (!wakeWord.armed) return;
  wakeWord.paused = true;
  stopWakeRecognizer();
  updateWakeWordUI();
}

function resumeWakeWordIfArmed() {
  if (!wakeWord.armed) return;
  if (voiceLive.connected || state.isListening || voiceCmdActive) return;
  wakeWord.paused = false;
  updateWakeWordUI();
  clearTimeout(wakeWord.restartTimer);
  wakeWord.restartTimer = setTimeout(startWakeRecognizer, 550);
}

function handleWakeTriggered(fullHeard) {
  const now = Date.now();
  if (now - wakeWord.lastTriggerAt < 2500) return;
  wakeWord.lastTriggerAt = now;

  pauseWakeWordTemporarily();
  playWakeChime();

  const lower = (fullHeard || "").toLowerCase();
  if (/\b(inicia|iniciar|começa|começar|gravar|grava)\b.*\b(reuni[aã]o|sala)\b/.test(lower)) {
    toast('AURA acordou: abrindo nova reunião…', "success");
    createNewMeeting();
    return;
  }

  toast('AURA ativada por voz!', "success");
  openVoiceLiveModal();
}

function startWakeRecognizer() {
  if (!wakeWord.armed || wakeWord.paused) return;
  if (voiceLive.connected || state.isListening || voiceCmdActive) return;

  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    wakeWord.armed = false;
    updateWakeWordUI();
    toast("Seu navegador não suporta escuta local 'Ei, AURA'. Use Chrome no Android/PC.", "error");
    return;
  }

  stopWakeRecognizer();
  const rec = new SR();
  rec.lang = "pt-BR";
  rec.continuous = true;
  rec.interimResults = true;
  wakeWord.rec = rec;

  rec.onresult = (event) => {
    if (!wakeWord.armed || wakeWord.paused) return;
    let combined = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      combined += " " + event.results[i][0].transcript;
    }
    if (WAKE_REGEX.test(combined)) {
      handleWakeTriggered(combined);
    }
  };

  rec.onerror = (e) => {
    if (e.error === "not-allowed" || e.error === "service-not-allowed") {
      wakeWord.armed = false;
      wakeWord.paused = false;
      releaseScreenWakeLock();
      updateWakeWordUI();
      toast("Permita o microfone no navegador para usar 'Chamar AURA'.", "error");
    }
  };

  rec.onend = () => {
    if (wakeWord.rec === rec) wakeWord.rec = null;
    if (wakeWord.armed && !wakeWord.paused && !voiceLive.connected && !state.isListening && !voiceCmdActive) {
      clearTimeout(wakeWord.restartTimer);
      wakeWord.restartTimer = setTimeout(startWakeRecognizer, 350);
    }
  };

  try {
    rec.start();
  } catch (_) {
    clearTimeout(wakeWord.restartTimer);
    wakeWord.restartTimer = setTimeout(startWakeRecognizer, 800);
  }
}

async function toggleWakeWordMode() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    toast("Escuta 'Ei, AURA' requer Chrome/Edge. No iPhone, use o botão 'Falar ao vivo'.", "info");
    return;
  }
  if (wakeWord.armed) {
    wakeWord.armed = false;
    wakeWord.paused = false;
    stopWakeRecognizer();
    releaseScreenWakeLock();
    updateWakeWordUI();
    toast('Modo "Chamar AURA" desativado.', "info");
    return;
  }

  wakeWord.armed = true;
  wakeWord.paused = false;
  await acquireScreenWakeLock();
  playWakeChime();
  updateWakeWordUI();
  startWakeRecognizer();
  toast('Modo "Chamar AURA" ativo! Pode dizer "AURA" ou "Ei, AURA" a qualquer momento.', "success");
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && wakeWord.armed) {
    acquireScreenWakeLock();
    resumeWakeWordIfArmed();
  }
});

async function exportMinutes() {
  if (!state.currentMeeting) return;
  try {
    const res = await api(`/api/meetings/${state.currentMeeting.id}/export`, { method: "POST" });
    toast(`Salvo em ${res.path}`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function loadDemoMeeting() {
  await createNewMeeting("Reunião — Qualidade & Soluções Digitais CPA");
  const demoLines = [
    ["Diretoria", "Hoje grande parte da nossa receita ainda vem de impressão. Precisamos organizar nossos processos internos — fluxogramas, setores e qualidade — e avançar em soluções digitais recorrentes."],
    ["TI", "O Trello funciona bem no fluxo de máquinas, mas com peças ninguém aderiu porque faltou processo definido. Além disso, clínicas da nossa base sofrem controlando geladeiras de vacina na mão."],
    ["Técnico", "Já criamos ferramentas internas como o Printer Assistant, gerador de etiquetas e banco de part numbers. Podemos mapear o fluxo real de bancada/peças e testar um piloto de monitoramento IoT."],
    ["Diretoria", "Aprovado! Vamos formalizar o fluxo piloto de bancada e peças em 30 dias e preparar o protótipo de telemetria para apresentar para dois clientes da casa."],
  ];
  for (const [spk, txt] of demoLines) {
    await appendTranscriptSegment(txt, spk, "demo");
  }
  await refreshMeetingsList();
  switchLeftTab("transcript");
  toast("Exemplo carregado. Clique em 'Analisar' no topo.", "success");
}

// ─── Motor de Voz Natural da AURA (TTS com streaming por frase & Testar Voz) ──

const auraTts = {
  token: 0,
  audioEl: null,
  objectUrl: null,
  activeBtn: null,
};

function stopAuraTts() {
  auraTts.token += 1;
  if (auraTts.audioEl) {
    try {
      auraTts.audioEl.pause();
      auraTts.audioEl.src = "";
    } catch (_) {}
    auraTts.audioEl = null;
  }
  if (auraTts.objectUrl) {
    try { URL.revokeObjectURL(auraTts.objectUrl); } catch (_) {}
    auraTts.objectUrl = null;
  }
  try { window.speechSynthesis?.cancel(); } catch (_) {}
  if (auraTts.activeBtn) {
    auraTts.activeBtn.classList.remove("speaking");
    if (auraTts.activeBtn.dataset.origLabel) {
      auraTts.activeBtn.textContent = auraTts.activeBtn.dataset.origLabel;
    }
    auraTts.activeBtn = null;
  }
}

async function fetchTtsSentence(sentence, overrides = {}) {
  const resp = await fetch("/api/tts/synthesize", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text: sentence,
      voice: overrides.voice || undefined,
      speed: overrides.speed !== undefined ? overrides.speed : undefined,
      provider: overrides.provider || undefined,
      local_only: Boolean(state.currentMeeting?.local_only || state.preferences?.ai?.preset === "local_only"),
    }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(err.detail || `Erro TTS HTTP ${resp.status}`);
  }
  const ct = (resp.headers.get("content-type") || "").toLowerCase();
  if (ct.includes("application/json")) {
    return { browser: true, data: await resp.json() };
  }
  return { browser: false, blob: await resp.blob() };
}

function playTtsBlob(blob, myToken) {
  return new Promise((resolve) => {
    if (auraTts.token !== myToken) { resolve(); return; }
    if (auraTts.objectUrl) {
      try { URL.revokeObjectURL(auraTts.objectUrl); } catch (_) {}
    }
    const url = URL.createObjectURL(blob);
    auraTts.objectUrl = url;
    const audio = new Audio(url);
    auraTts.audioEl = audio;
    audio.onended = () => resolve();
    audio.onerror = () => resolve();
    audio.play().catch(() => resolve());
  });
}

function playBrowserSpeech(cleanText, speed, myToken) {
  return new Promise((resolve) => {
    if (auraTts.token !== myToken || !("speechSynthesis" in window)) { resolve(); return; }
    const utt = new SpeechSynthesisUtterance(cleanText);
    utt.lang = "pt-BR";
    utt.rate = Math.max(0.75, Math.min(1.5, Number(speed || 1.0)));
    utt.onend = () => resolve();
    utt.onerror = () => resolve();
    window.speechSynthesis.speak(utt);
  });
}

async function speakAuraText(rawText, triggerBtn = null, overrides = {}) {
  const wasSameBtn = Boolean(triggerBtn && auraTts.activeBtn === triggerBtn);
  stopAuraTts();
  if (wasSameBtn) return;

  const text = (rawText || "").trim();
  if (!text) return;

  const myToken = ++auraTts.token;
  if (triggerBtn) {
    triggerBtn.dataset.origLabel = triggerBtn.dataset.origLabel || triggerBtn.textContent;
    triggerBtn.classList.add("speaking");
    triggerBtn.textContent = "■ Parar";
    auraTts.activeBtn = triggerBtn;
  }

  try {
    let sentences = [];
    try {
      const sp = await api("/api/tts/split", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      sentences = sp.sentences || [];
    } catch (_) {
      sentences = [text];
    }
    if (!sentences.length || auraTts.token !== myToken) return;

    // Streaming por frase: pré-carrega a próxima frase enquanto a atual toca
    let nextPromise = fetchTtsSentence(sentences[0], overrides);
    for (let i = 0; i < sentences.length; i++) {
      if (auraTts.token !== myToken) break;
      const current = await nextPromise;
      if (auraTts.token !== myToken) break;
      if (i + 1 < sentences.length) {
        nextPromise = fetchTtsSentence(sentences[i + 1], overrides).catch(() => null);
      }
      if (!current) continue;
      if (current.browser) {
        await playBrowserSpeech(current.data?.clean_text || sentences[i], current.data?.speed || 1.0, myToken);
      } else if (current.blob) {
        await playTtsBlob(current.blob, myToken);
      }
    }
  } catch (err) {
    toast(err.message || "Falha ao reproduzir voz.", "error");
  } finally {
    if (auraTts.token === myToken) {
      stopAuraTts();
    }
  }
}

async function testTtsVoiceFromModal() {
  const btn = $("btnTestTtsVoice");
  const status = $("ttsTestStatus");
  if (!btn) return;
  if (auraTts.activeBtn === btn) {
    stopAuraTts();
    if (status) status.textContent = "Teste interrompido.";
    return;
  }

  const voice = $("prefTtsVoice")?.value || "pt-BR-ThalitaMultilingualNeural";
  const speed = parseFloat($("prefTtsSpeed")?.value || "1.0") || 1.0;
  const provider = $("prefSlotTts")?.value || "edge_tts";
  const auraName = ($("prefIdentityName")?.value || "AURA").trim() || "AURA";
  const userName = ($("prefIdentityUser")?.value || "").trim();
  const sample = `Olá${userName ? `, ${userName}` : ""}! Eu sou a ${auraName} do Grupo CPA. Minha voz natural está configurada e pronta para acompanhar suas reuniões.`;

  if (status) status.textContent = "Sintetizando voz natural…";
  await speakAuraText(sample, btn, { voice, speed, provider });
  if (status) status.textContent = `Voz testada (${voice.replace("pt-BR-", "")} · ${speed.toFixed(2).replace(/0$/, "")}x).`;
}

// ─── Fase 3: Clipe 3s de Visitantes, Timestamps Clicáveis & Perfis Vocais LGPD ─

let activeClipAudio = null;
let activeClipBtn = null;

function stopSegmentClip() {
  if (activeClipAudio) {
    try { activeClipAudio.pause(); activeClipAudio.src = ""; } catch (_) {}
    activeClipAudio = null;
  }
  if (activeClipBtn) {
    activeClipBtn.classList.remove("playing");
    activeClipBtn.textContent = "▶ 3s";
    activeClipBtn = null;
  }
}

function playSegmentClip(clipFile, btnEl) {
  const wasSame = activeClipBtn === btnEl;
  stopSegmentClip();
  if (wasSame || !clipFile || !state.currentMeeting) return;
  const url = `/api/meetings/${encodeURIComponent(state.currentMeeting.id)}/clips/${encodeURIComponent(clipFile)}`;
  const audio = new Audio(url);
  activeClipAudio = audio;
  activeClipBtn = btnEl;
  if (btnEl) {
    btnEl.classList.add("playing");
    btnEl.textContent = "■ 3s";
  }
  audio.onended = stopSegmentClip;
  audio.onerror = () => {
    stopSegmentClip();
    toast("Clipe de áudio indisponível.", "error");
  };
  audio.play().catch(() => stopSegmentClip());
}

function parseMmssToSec(mmss) {
  const m = String(mmss || "").match(/^(\d{2}):(\d{2})$/);
  return m ? parseInt(m[1], 10) * 60 + parseInt(m[2], 10) : -1;
}

function jumpToTranscriptTimestamp(mmss) {
  if (!state.currentMeeting || !mmss) return;
  if (state.transcriptFilter) {
    state.transcriptFilter = "";
    if ($("transcriptFilter")) $("transcriptFilter").value = "";
    renderTranscript(state.currentMeeting.transcript || []);
  }
  switchLeftTab("transcript");
  const rows = Array.from(document.querySelectorAll("#transcriptFeed .transcript-row"));
  if (!rows.length) return;

  let target = rows.find((r) => r.dataset.offsetMmss === mmss);
  if (!target) {
    const targetSec = parseMmssToSec(mmss);
    if (targetSec >= 0) {
      let bestDiff = Infinity;
      for (const r of rows) {
        const s = parseFloat(r.dataset.offsetSec);
        if (Number.isNaN(s)) continue;
        const diff = Math.abs(s - targetSec);
        if (diff < bestDiff) {
          bestDiff = diff;
          target = r;
        }
      }
    }
  }
  if (!target) target = rows[0];

  target.scrollIntoView({ behavior: "smooth", block: "center" });
  target.classList.remove("ts-flash");
  void target.offsetWidth;
  target.classList.add("ts-flash");
  setTimeout(() => target.classList.remove("ts-flash"), 2600);
}

const vpRecorder = {
  active: false,
  audioCtx: null,
  stream: null,
  processor: null,
  chunks: [],
  timer: null,
  startedAt: 0,
};

async function refreshVoiceprintsList() {
  const host = $("voiceprintsList");
  if (!host) return;
  try {
    const res = await api("/api/voiceprints");
    const items = res.voiceprints || [];
    if (!items.length) {
      host.innerHTML = `<div class="meta-subtle" style="padding:4px 0;">Nenhum perfil vocal cadastrado ainda. O cadastro é 100% opcional (opt-in LGPD).</div>`;
      return;
    }
    host.innerHTML = items
      .map((vp) => {
        const dt = (vp.consent_at || "").slice(0, 10).split("-").reverse().join("/");
        return `
        <div class="vp-row">
          <div>
            <div class="vp-row-name">${escapeHtml(vp.name)}${vp.role ? ` <span class="meta-subtle">· ${escapeHtml(vp.role)}</span>` : ""}</div>
            <div class="vp-row-meta">Consentimento LGPD em ${escapeHtml(dt || "hoje")} · ${Number(vp.sample_seconds || 0).toFixed(1)}s · Local</div>
          </div>
          <button type="button" class="btn-link" data-del-vp="${escapeHtml(vp.id)}">Remover (LGPD)</button>
        </div>`;
      })
      .join("");
    host.querySelectorAll("[data-del-vp]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Remover permanentemente este perfil vocal local (LGPD)?")) return;
        await api(`/api/voiceprints/${encodeURIComponent(btn.dataset.delVp)}`, { method: "DELETE" });
        await refreshVoiceprintsList();
        toast("Perfil vocal removido localmente.", "info");
      });
    });
  } catch (_) {}
}

async function finishVoiceprintRecording(saveNow) {
  if (!vpRecorder.active) return;
  vpRecorder.active = false;
  clearInterval(vpRecorder.timer);
  vpRecorder.timer = null;

  const btn = $("btnRecordVoiceprint");
  const status = $("vpEnrollStatus");
  const bar = $("vpRecProgress");

  const captured = vpRecorder.chunks;
  vpRecorder.chunks = [];
  if (vpRecorder.processor) { try { vpRecorder.processor.disconnect(); } catch (_) {} vpRecorder.processor = null; }
  if (vpRecorder.audioCtx) { try { vpRecorder.audioCtx.close(); } catch (_) {} vpRecorder.audioCtx = null; }
  if (vpRecorder.stream) { vpRecorder.stream.getTracks().forEach((t) => t.stop()); vpRecorder.stream = null; }

  if (btn) btn.textContent = "🎙 Gravar amostra (15s)";
  if (bar) bar.style.width = "0%";

  if (!saveNow || !captured.length) {
    if (status) status.textContent = "Gravação cancelada.";
    return;
  }

  const pcm = concatInt16Arrays(captured);
  const wavBlob = encodeWav16kMono(pcm);
  const name = ($("vpEnrollName")?.value || "").trim();
  const role = ($("vpEnrollRole")?.value || "").trim();
  const consent = Boolean($("vpConsentChk")?.checked);

  if (status) status.textContent = "Extraindo assinatura vocal local…";
  try {
    const fd = new FormData();
    fd.append("name", name);
    fd.append("role", role);
    fd.append("consent_given", consent ? "true" : "false");
    fd.append("file", wavBlob, "voiceprint_15s.wav");
    const res = await api("/api/voiceprints/enroll", { method: "POST", body: fd });
    if ($("vpEnrollName")) $("vpEnrollName").value = "";
    if ($("vpEnrollRole")) $("vpEnrollRole").value = "";
    if ($("vpConsentChk")) $("vpConsentChk").checked = false;
    await refreshVoiceprintsList();
    if (status) status.textContent = `Perfil "${res.voiceprint.name}" salvo localmente!`;
    toast(`Perfil vocal "${res.voiceprint.name}" cadastrado localmente (LGPD).`, "success");
  } catch (err) {
    if (status) status.textContent = err.message;
    toast(err.message, "error");
  }
}

async function toggleVoiceprintRecording() {
  if (vpRecorder.active) {
    const elapsed = (Date.now() - vpRecorder.startedAt) / 1000;
    await finishVoiceprintRecording(elapsed >= 3.0);
    return;
  }

  const name = ($("vpEnrollName")?.value || "").trim();
  const consent = Boolean($("vpConsentChk")?.checked);
  if (!name) {
    toast("Informe o nome do participante antes de gravar.", "error");
    return;
  }
  if (!consent) {
    toast("Marque o consentimento LGPD antes de cadastrar a voz.", "error");
    return;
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

    vpRecorder.active = true;
    vpRecorder.stream = stream;
    vpRecorder.audioCtx = ctx;
    vpRecorder.processor = proc;
    vpRecorder.chunks = [];
    vpRecorder.startedAt = Date.now();

    proc.onaudioprocess = (e) => {
      if (!vpRecorder.active) return;
      const pcmBuf = downsampleTo16kPCM(e.inputBuffer.getChannelData(0), ctx.sampleRate);
      vpRecorder.chunks.push(new Int16Array(pcmBuf));
    };

    const btn = $("btnRecordVoiceprint");
    const status = $("vpEnrollStatus");
    const bar = $("vpRecProgress");
    if (btn) btn.textContent = "■ Concluir gravação";

    vpRecorder.timer = setInterval(() => {
      const elapsed = (Date.now() - vpRecorder.startedAt) / 1000;
      const rem = Math.max(0, Math.ceil(15 - elapsed));
      if (bar) bar.style.width = `${Math.min(100, Math.round((elapsed / 15) * 100))}%`;
      if (status) status.textContent = `Gravando voz local… ${rem}s restantes`;
      if (elapsed >= 15) {
        finishVoiceprintRecording(true);
      }
    }, 200);
  } catch (err) {
    toast("Permita o acesso ao microfone para gravar a amostra vocal.", "error");
  }
}

// ─── Modais (Minha AURA / Preferências, Celular QR Code, Reprocessar) ───────

let prefDraftLenses = [];
let prefActivePreset = "free_optimized";

function switchPrefTab(tabId) {
  document.querySelectorAll("#prefTabs .pref-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.prefTab === tabId);
  });
  const map = {
    ai: "prefPaneAi",
    assistant: "prefPaneAssistant",
    privacy: "prefPanePrivacy",
    voice: "prefPaneVoice",
  };
  Object.entries(map).forEach(([k, id]) => {
    const el = $(id);
    if (el) el.classList.toggle("hidden", k !== tabId);
  });
}

function renderPresetCards(presets, activeId) {
  const grid = $("prefPresetGrid");
  if (!grid) return;
  prefActivePreset = activeId || "free_optimized";
  grid.innerHTML = (presets || [])
    .map(
      (p) => `
      <button type="button" class="preset-card ${p.id === prefActivePreset ? "active" : ""}" data-preset-id="${escapeHtml(p.id)}">
        <div class="preset-card-top">
          <span class="preset-card-title">${escapeHtml(p.label)}</span>
          <span class="preset-card-badge">${escapeHtml(p.badge || "")}</span>
        </div>
        <div class="preset-card-desc">${escapeHtml(p.description || "")}</div>
      </button>`
    )
    .join("");

  grid.querySelectorAll(".preset-card").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pid = btn.dataset.presetId;
      try {
        const updated = await api("/api/preferences/apply-preset", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ preset: pid }),
        });
        state.preferences = updated;
        populatePreferencesFields(updated);
        await loadAppConfig();
        toast(`Preset "${btn.querySelector(".preset-card-title")?.textContent}" aplicado!`, "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });
}

function renderLensesEditor() {
  const host = $("prefLensesList");
  if (!host) return;
  host.innerHTML = prefDraftLenses
    .map(
      (l, idx) => `
      <div class="lens-edit-card" data-lens-idx="${idx}">
        <div class="lens-edit-head">
          <input type="text" class="lens-ed-label" value="${escapeHtml(l.label || "")}" placeholder="Nome da lente" />
          <input type="text" class="lens-ed-desc" value="${escapeHtml(l.description || "")}" placeholder="Descrição curta" />
          ${
            prefDraftLenses.length > 1
              ? `<button type="button" class="btn btn-subtle lens-ed-del" data-del-lens="${idx}" title="Remover lente">✕</button>`
              : ""
          }
        </div>
        <textarea class="lens-ed-guidance" rows="2" placeholder="Instruções em português simples do que a IA deve priorizar nesta lente...">${escapeHtml(l.guidance || "")}</textarea>
      </div>`
    )
    .join("");

  host.querySelectorAll(".lens-ed-del").forEach((btn) => {
    btn.addEventListener("click", () => {
      collectLensesFromDom();
      const idx = parseInt(btn.dataset.delLens, 10);
      if (!Number.isNaN(idx)) {
        prefDraftLenses.splice(idx, 1);
        renderLensesEditor();
      }
    });
  });
}

function collectLensesFromDom() {
  const host = $("prefLensesList");
  if (!host) return prefDraftLenses;
  const cards = Array.from(host.querySelectorAll(".lens-edit-card"));
  if (!cards.length) return prefDraftLenses;
  prefDraftLenses = cards.map((card, i) => {
    const prev = prefDraftLenses[i] || {};
    const label = card.querySelector(".lens-ed-label")?.value.trim() || prev.label || "Lente";
    const description = card.querySelector(".lens-ed-desc")?.value.trim() || "";
    const guidance = card.querySelector(".lens-ed-guidance")?.value.trim() || "";
    return {
      id: prev.id || "",
      label,
      description,
      guidance,
      is_default: Boolean(prev.is_default),
    };
  });
  return prefDraftLenses;
}

function populatePreferencesFields(prefs) {
  if (!prefs) return;
  const ai = prefs.ai || {};
  const keys = prefs.keys || {};
  const ident = prefs.identity || {};

  renderPresetCards(prefs.presets || [], ai.preset || "free_optimized");

  const notice = $("prefFreeNotice");
  if (notice) {
    if (prefs.using_free_external_api && prefs.free_api_notice) {
      notice.textContent = prefs.free_api_notice;
      notice.classList.remove("hidden");
    } else {
      notice.classList.add("hidden");
    }
  }

  // Chaves (sempre limpa campos de senha e mostra status mascarado)
  const keyMap = [
    ["prefKeyGroq", "keyStatus_groq", "groq_api_key"],
    ["prefKeyGemini", "keyStatus_gemini", "gemini_api_key"],
    ["prefKeyClaude", "keyStatus_claude", "claude_api_key"],
    ["prefKeyOpenAI", "keyStatus_openai", "openai_api_key"],
    ["prefKeyOpenRouter", "keyStatus_openrouter", "openrouter_api_key"],
    ["prefKeyDeepgram", "keyStatus_deepgram", "deepgram_api_key"],
    ["prefKeyElevenLabs", "keyStatus_elevenlabs", "elevenlabs_api_key"],
  ];
  for (const [inputId, statusId, field] of keyMap) {
    const inp = $(inputId);
    if (inp) inp.value = "";
    const st = $(statusId);
    if (st) {
      st.textContent = keys[`has_${field}`]
        ? `(salva: ${keys[`${field}_masked`] || "••••"})`
        : "(não definida)";
    }
  }
  if ($("prefOllamaUrl")) $("prefOllamaUrl").value = keys.ollama_base_url || "http://localhost:11434/v1";
  if ($("prefOllamaModel")) $("prefOllamaModel").value = keys.ollama_model || "qwen2.5:14b";

  // 4 Slots avançados
  if ($("prefSlotStt")) $("prefSlotStt").value = ai.stt_provider || "groq_whisper";
  if ($("prefSlotSttModel")) $("prefSlotSttModel").value = ai.stt_model || "whisper-large-v3-turbo";
  if ($("prefSlotFast")) $("prefSlotFast").value = ai.fast_llm || "groq";
  if ($("prefSlotFastModel")) $("prefSlotFastModel").value = ai.fast_model || "openai/gpt-oss-120b";
  if ($("prefSlotDeep")) $("prefSlotDeep").value = ai.deep_llm || "gemini_hydrogen";
  if ($("prefSlotDeepModel")) $("prefSlotDeepModel").value = ai.deep_model || "gemini-4-hydrogen";
  if ($("prefSlotDeepReasoning")) $("prefSlotDeepReasoning").value = ai.deep_reasoning || "high";
  if ($("prefSlotTts")) $("prefSlotTts").value = ai.tts_provider || "edge_tts";

  // Identidade & Lentes
  if ($("prefIdentityName")) $("prefIdentityName").value = ident.name || "AURA";
  if ($("prefIdentityUser")) $("prefIdentityUser").value = ident.user_name || "";
  if ($("prefIdentityTone")) $("prefIdentityTone").value = ident.tone || "executiva";
  if ($("prefMinutesDetail")) $("prefMinutesDetail").value = ident.minutes_detail || "padrao";
  prefDraftLenses = (prefs.lenses || []).map((x) => ({ ...x }));
  renderLensesEditor();
  fillRoutinePrefs(prefs.routine);

  // Glossário & Voz
  if ($("prefGlossary")) $("prefGlossary").value = (prefs.glossary || []).join(", ");
  if ($("prefTtsVoice")) $("prefTtsVoice").value = ai.tts_voice || "pt-BR-ThalitaMultilingualNeural";
  const speed = Number(ai.tts_speed || 1.0);
  if ($("prefTtsSpeed")) $("prefTtsSpeed").value = String(speed);
  if ($("prefTtsSpeedLabel")) $("prefTtsSpeedLabel").textContent = `${speed.toFixed(2).replace(/0$/, "")}x`;
}

async function refreshApiUsagePanel() {
  const body = $("cfgUsageBody");
  if (!body) return;
  try {
    const u = await api("/api/usage");
    const m = u.month || {};
    const a = u.all_time || {};
    const feats = Object.entries(m.by_feature || {});
    const featHtml = feats.length
      ? `<div class="usage-feat-list">${feats
          .map(([k, v]) => {
            const brl = ((v.cost_usd || 0) * (u.usd_to_brl || 5.8)).toFixed(2).replace(".", ",");
            return `<div class="usage-feat-row"><span>${escapeHtml(k)} (${v.calls || 0}×)</span><strong>~R$ ${brl}</strong></div>`;
          })
          .join("")}</div>`
      : `<div class="meta-subtle">Nenhuma chamada registrada ainda neste mês.</div>`;

    const fmtBrl = (val) => Number(val || 0).toFixed(2).replace(".", ",");
    const fmtTok = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n || 0));

    body.innerHTML = `
      <div class="meta-subtle">
        No <strong>Free Tier</strong> (Groq / Google AI Studio sem cartão) o valor cobrado é <strong>R$ 0,00</strong>.
        Os números abaixo simulam o custo no <em>Paid Tier</em> corporativo (US$ 1 ≈ R$ ${(u.usd_to_brl || 5.8).toFixed(2)}).
      </div>
      <div class="usage-grid">
        <div class="usage-stat">
          <div class="usage-stat-val">R$ ${fmtBrl(m.cost_brl)}</div>
          <div class="usage-stat-lbl">Mês (${escapeHtml(u.month_label || "")}) · US$ ${(m.cost_usd || 0).toFixed(4)}</div>
        </div>
        <div class="usage-stat">
          <div class="usage-stat-val">${m.calls || 0}</div>
          <div class="usage-stat-lbl">Chamadas · ${fmtTok((m.input_tokens || 0) + (m.output_tokens || 0))} tokens</div>
        </div>
        <div class="usage-stat">
          <div class="usage-stat-val">${m.audio_min || 0} min</div>
          <div class="usage-stat-lbl">Áudio/Voz · Total geral R$ ${fmtBrl(a.cost_brl)}</div>
        </div>
      </div>
      ${featHtml}
      <div style="display:flex;justify-content:flex-end;gap:8px;">
        <button type="button" class="btn-link" id="btnRefreshUsage">Atualizar</button>
        <button type="button" class="btn-link" id="btnResetUsage">Zerar contador</button>
      </div>
    `;
    $("btnRefreshUsage")?.addEventListener("click", refreshApiUsagePanel);
    $("btnResetUsage")?.addEventListener("click", async () => {
      if (!confirm("Zerar o histórico local de consumo estimado da API?")) return;
      await api("/api/usage/reset", { method: "POST" });
      await refreshApiUsagePanel();
      toast("Contador de consumo zerado.", "info");
    });
  } catch (err) {
    body.innerHTML = `<span class="meta-subtle">${escapeHtml(err.message)}</span>`;
  }
}

async function openSettingsModal() {
  const details = $("cfgUsageDetails");
  if (details) details.open = false;
  switchPrefTab("ai");

  const [cfg, prefs] = await Promise.all([api("/api/config"), api("/api/preferences")]);
  state.config = cfg;
  state.preferences = prefs;

  populatePreferencesFields(prefs);

  $("cfgPrivacyShield").checked = cfg.privacy_shield_enabled !== false;
  const mergedTerms = Array.from(
    new Set([...(cfg.custom_confidential_terms || []), ...(prefs.extra_confidential_terms || [])])
  );
  $("cfgCustomTerms").value = mergedTerms.join(", ");

  $("cfgTranscribeMode").value = cfg.live_transcription_mode || "slot_stt";
  $("cfgAutoInterval").value = cfg.auto_analyze_interval_sec ?? 60;
  $("cfgParticipants").value = state.currentMeeting?.participants || "";
  $("cfgExportFolder").value = cfg.export_folder || "";
  $("cfgCompanyContext").value = cfg.company_context || "";
  $("testConnStatus").textContent = "";

  $("settingsModal").classList.remove("hidden");
  refreshVoiceprintsList();
}

function buildPreferencesPayload() {
  const splitCsv = (id) =>
    ($(id)?.value || "")
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);

  const keys = {
    ollama_base_url: $("prefOllamaUrl")?.value.trim() || "http://localhost:11434/v1",
    ollama_model: $("prefOllamaModel")?.value.trim() || "qwen2.5:14b",
  };
  const secretMap = [
    ["prefKeyGroq", "groq_api_key"],
    ["prefKeyGemini", "gemini_api_key"],
    ["prefKeyClaude", "claude_api_key"],
    ["prefKeyOpenAI", "openai_api_key"],
    ["prefKeyOpenRouter", "openrouter_api_key"],
    ["prefKeyDeepgram", "deepgram_api_key"],
    ["prefKeyElevenLabs", "elevenlabs_api_key"],
  ];
  for (const [id, field] of secretMap) {
    const val = $(id)?.value.trim();
    if (val) keys[field] = val;
  }

  return {
    identity: {
      name: $("prefIdentityName")?.value.trim() || "AURA",
      user_name: $("prefIdentityUser")?.value.trim() || "",
      tone: $("prefIdentityTone")?.value || "executiva",
      minutes_detail: $("prefMinutesDetail")?.value || "padrao",
    },
    routine: collectRoutinePrefs(),
    glossary: splitCsv("prefGlossary"),
    extra_confidential_terms: splitCsv("cfgCustomTerms"),
    lenses: collectLensesFromDom(),
    ai: {
      preset: prefActivePreset,
      stt_provider: $("prefSlotStt")?.value || "groq_whisper",
      stt_model: $("prefSlotSttModel")?.value.trim() || "whisper-large-v3-turbo",
      fast_llm: $("prefSlotFast")?.value || "groq",
      fast_model: $("prefSlotFastModel")?.value.trim() || "openai/gpt-oss-120b",
      deep_llm: $("prefSlotDeep")?.value || "gemini_hydrogen",
      deep_model: $("prefSlotDeepModel")?.value.trim() || "gemini-4-hydrogen",
      deep_reasoning: $("prefSlotDeepReasoning")?.value || "high",
      tts_provider: $("prefSlotTts")?.value || "edge_tts",
      tts_voice: $("prefTtsVoice")?.value || "pt-BR-ThalitaMultilingualNeural",
      tts_speed: parseFloat($("prefTtsSpeed")?.value || "1.0") || 1.0,
    },
    keys,
  };
}

function buildConfigPayload() {
  const customTerms = ($("cfgCustomTerms")?.value || "")
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);

  const payload = {
    privacy_shield_enabled: $("cfgPrivacyShield").checked,
    custom_confidential_terms: customTerms,
    live_transcription_mode: $("cfgTranscribeMode").value,
    auto_analyze_interval_sec: parseInt($("cfgAutoInterval").value, 10) || 0,
    export_folder: $("cfgExportFolder").value.trim(),
    company_context: $("cfgCompanyContext").value.trim(),
    openai_compat_base_url: $("prefOllamaUrl")?.value.trim() || "http://localhost:11434/v1",
    openai_compat_model: $("prefOllamaModel")?.value.trim() || "qwen2.5:14b",
  };
  const gKey = $("prefKeyGemini")?.value.trim();
  const cKey = $("prefKeyClaude")?.value.trim();
  if (gKey) payload.gemini_api_key = gKey;
  if (cKey) payload.claude_api_key = cKey;
  return payload;
}

async function saveSettingsModal(closeAfter = true) {
  const updatedPrefs = await api("/api/preferences", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(buildPreferencesPayload()),
  });
  state.preferences = updatedPrefs;

  await api("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(buildConfigPayload()),
  });

  if (state.currentMeeting) {
    await patchCurrentMeeting({ participants: $("cfgParticipants").value.trim() });
  }

  await loadAppConfig();
  if (closeAfter) {
    $("settingsModal").classList.add("hidden");
    toast("Preferências da AURA salvas.", "success");
  } else {
    populatePreferencesFields(updatedPrefs);
  }
}

async function testSingleProvider(providerId, btnEl) {
  const orig = btnEl?.textContent || "Testar";
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = "…";
  }
  try {
    await saveSettingsModal(false);
    const res = await api(`/api/providers/test/${encodeURIComponent(providerId)}`, { method: "POST" });
    toast(`${providerId.toUpperCase()} conectado (${res.reply || "OK"})!`, "success");
    if (btnEl) btnEl.textContent = "OK ✓";
  } catch (err) {
    toast(err.message, "error");
    if (btnEl) btnEl.textContent = "Erro";
  } finally {
    setTimeout(() => {
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = orig;
      }
    }, 1800);
  }
}

async function testConnection() {
  $("testConnStatus").textContent = "Testando roteador…";
  try {
    await saveSettingsModal(false);
    const res = await api("/api/providers/test", { method: "POST" });
    $("testConnStatus").textContent = `Roteador OK (${res.provider})`;
    toast(`Conexão com ${res.provider} OK!`, "success");
  } catch (err) {
    $("testConnStatus").textContent = "Falhou";
    toast(err.message, "error");
  }
}

async function fetchModels() {
  $("testConnStatus").textContent = "Buscando modelos…";
  try {
    await saveSettingsModal(false);
    const res = await api("/api/providers/models");
    const dl = $("availableModelsList");
    dl.innerHTML = (res.models || []).map((m) => `<option value="${escapeHtml(m)}"></option>`).join("");
    $("testConnStatus").textContent = `${res.models.length} modelos carregados`;
    toast(`${res.models.length} modelos disponíveis carregados nos campos de modelo.`, "success");
  } catch (err) {
    $("testConnStatus").textContent = "";
    toast(err.message, "error");
  }
}

async function openMobileModal() {
  try {
    const info = await api("/api/network/mobile");
    $("mobileQrContainer").innerHTML = info.qr_svg || "<p>QR indisponível</p>";
    $("mobileUrlText").textContent = info.url;
    const hint = $("mobileHintText");
    if (hint) {
      if (info.server_mode) {
        hint.innerHTML =
          "1. Aponte a câmera do celular para o QR Code acima (funciona no <strong>4G ou qualquer Wi-Fi</strong>).<br />" +
          "2. No Chrome/Safari, toque em <strong>Adicionar à tela inicial</strong> para instalar como app (PWA) com microfone direto.";
      } else {
        hint.innerHTML =
          "1. Conecte o celular no <strong>mesmo Wi-Fi</strong> do PC.<br />" +
          "2. Leia o QR Code acima. Na 1ª vez, aceite o certificado local (<em>Avançado → Continuar</em>).<br />" +
          "3. Se ficar carregando, rode 1 vez <code>liberar_celular.bat</code> como Administrador.";
      }
    }
    $("mobileModal").classList.remove("hidden");
  } catch (err) {
    toast(err.message, "error");
  }
}

function openReprocessModal() {
  $("reprocessFocusInput").value = "";
  const hasAudio = Boolean(state.currentMeeting?.has_audio || state.currentMeeting?.audio_file);
  $("reprocessAudioRow").classList.toggle("hidden", !hasAudio);
  $("reprocessRetranscribeChk").checked = false;
  $("reprocessModal").classList.remove("hidden");
}

// ─── Agenda (Calendário, Lista, Lembrete Discreto & Abrir Sala) ──────────────

function todayISO() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function formatDateHeading(iso) {
  const today = todayISO();
  const dTom = new Date();
  dTom.setDate(dTom.getDate() + 1);
  const tom = `${dTom.getFullYear()}-${String(dTom.getMonth() + 1).padStart(2, "0")}-${String(dTom.getDate()).padStart(2, "0")}`;
  if (iso === today) return "Hoje";
  if (iso === tom) return "Amanhã";
  const [y, m, d] = (iso || "").split("-");
  return y && m && d ? `${d}/${m}/${y}` : iso;
}

function switchMainView(view) {
  state.activeView = view;
  const isAura = view === "aura";
  const isMeetings = view === "meetings";
  const isAgenda = view === "agenda";
  const isSp = view === "sharepoint";

  $("navAura")?.classList.toggle("active", isAura);
  $("navMeetings").classList.toggle("active", isMeetings);
  $("navAgenda").classList.toggle("active", isAgenda);
  $("navSharePoint").classList.toggle("active", isSp);
  document.querySelectorAll("[data-mob-view]").forEach((b) => {
    b.classList.toggle("active", b.dataset.mobView === view);
  });

  $("auraWorkspace")?.classList.toggle("hidden", !isAura);
  $("meetingWorkspace").classList.toggle("hidden", !isMeetings);
  $("agendaWorkspace").classList.toggle("hidden", !isAgenda);
  $("sharepointWorkspace").classList.toggle("hidden", !isSp);

  $("topbarAuraActions")?.classList.toggle("hidden", !isAura);
  $("topbarMeetingActions").classList.toggle("hidden", !isMeetings);
  $("topbarAgendaActions").classList.toggle("hidden", !isAgenda);
  $("topbarSpActions").classList.toggle("hidden", !isSp);

  $("meetingTitle").classList.toggle("hidden", !isMeetings);
  $("lensAnchor").classList.toggle("hidden", !isMeetings);
  $("btnInspectEncryption")?.classList.toggle(
    "hidden",
    !isMeetings || !Boolean(state.currentMeeting?.encrypted || getActiveVault()?.encrypted)
  );
  $("agendaHeaderTitle").classList.toggle("hidden", isMeetings);
  if (isAura) $("agendaHeaderTitle").textContent = "AURA · Assistente CPA";
  if (isAgenda) $("agendaHeaderTitle").textContent = "Agenda";
  if (isSp) $("agendaHeaderTitle").textContent = "SharePoint · Pasta Sincronizada";

  if (isAura) {
    refreshAuraHome();
  } else if (isMeetings && !state.currentMeeting) {
    if (state.meetings.length > 0) selectMeeting(state.meetings[0].id);
    else createNewMeeting();
  } else if (isMeetings && state.currentMeeting) {
    updateMeetingStage();
  } else if (isAgenda) {
    renderCalendar();
    renderAgendaList();
  } else if (isSp) {
    refreshSharePoint();
  }
}

// ─── AURA Home (Tela Inicial Viva, Visual e Resolutiva) ──────────────────────

async function refreshAuraHome() {
  try {
    const vid = state.activeVaultId || "geral";
    state.auraHome = await api(`/api/aura/home?vault_id=${encodeURIComponent(vid)}`);
    renderAuraHome();
  } catch (err) {
    // silencia em refresh de fundo
  }
}

function renderAuraHome() {
  const snap = state.auraHome;
  if (!snap) return;

  if ($("auraGreeting")) $("auraGreeting").textContent = `${snap.greeting}! Como posso ajudar?`;
  if ($("auraStatusLine")) $("auraStatusLine").textContent = snap.status_line || "Pronta para trabalhar com você.";

  // Badges ao vivo nos chips de Radar e Cérebro CPA
  const rBadge = $("qaRadarBadge");
  if (rBadge) {
    const openN = snap.radar_open_count || 0;
    rBadge.textContent = openN;
    rBadge.classList.toggle("hidden", openN === 0);
    rBadge.classList.toggle("danger", (snap.radar_overdue_count || 0) > 0);
  }
  const kbBadge = $("qaKbBadge");
  if (kbBadge) {
    const docN = snap.knowledge_doc_count || 0;
    kbBadge.textContent = docN;
    kbBadge.classList.toggle("hidden", docN === 0);
  }

  // 3 Cartões Visuais do Agora
  const grid = $("auraPulseGrid");
  if (grid) {
    const ag = snap.next_agenda;
    const agTitle = ag ? ag.title : "Agenda livre";
    const agSub = ag
      ? `${ag.date ? ag.date.split("-").reverse().join("/") : "Sem data"}${ag.time ? " · " + ag.time : ""}`
      : "Peça para eu agendar algo";

    const lm = snap.latest_meeting;
    const lmTitle = lm ? lm.title : "Nenhuma reunião ainda";
    const lmSub = lm
      ? `${lm.has_minutes ? "Ata pronta" : `${lm.segments_count || 0} falas`} · clique para abrir`
      : "Clique para iniciar sua primeira sala";

    const v = snap.vault || { name: "Geral CPA", encrypted: false };
    const spCount = snap.sharepoint_inbox_count || 0;
    const spTitle = v.name;
    const spSub = `${v.encrypted ? "AES-256 ativo" : "Cofre aberto"} · ${spCount ? `${spCount} na entrada` : "SharePoint em dia"}`;

    grid.innerHTML = `
      <button type="button" class="aura-pulse-card tone-amber" id="pulseAgendaCard">
        <span class="aura-pulse-kicker"><span>Agenda</span><span class="aura-pulse-badge">${snap.agenda_pending_count || 0}</span></span>
        <span class="aura-pulse-title">${escapeHtml(agTitle)}</span>
        <span class="aura-pulse-sub">${escapeHtml(agSub)}</span>
      </button>
      <button type="button" class="aura-pulse-card" id="pulseMeetingCard">
        <span class="aura-pulse-kicker"><span>Última reunião</span><span class="aura-pulse-badge">${snap.meetings_count || 0}</span></span>
        <span class="aura-pulse-title">${escapeHtml(lmTitle)}</span>
        <span class="aura-pulse-sub">${escapeHtml(lmSub)}</span>
      </button>
      <button type="button" class="aura-pulse-card tone-green" id="pulseVaultCard">
        <span class="aura-pulse-kicker"><span>Cofre & SharePoint</span><span class="aura-pulse-badge">${v.encrypted ? "AES-256" : "OK"}</span></span>
        <span class="aura-pulse-title">${escapeHtml(spTitle)}</span>
        <span class="aura-pulse-sub">${escapeHtml(spSub)}</span>
      </button>
    `;

    $("pulseAgendaCard")?.addEventListener("click", () => switchMainView("agenda"));
    $("pulseMeetingCard")?.addEventListener("click", () => {
      if (lm?.id) selectMeeting(lm.id);
      else createNewMeeting();
    });
    $("pulseVaultCard")?.addEventListener("click", () => switchMainView("sharepoint"));
  }

  renderAuraHomeFeed(snap.history || []);
}

function renderAuraHomeFeed(history) {
  const feed = $("auraHomeFeed");
  if (!feed) return;
  const shell = document.querySelector("#auraWorkspace .aura-home-shell");
  if (shell) shell.classList.toggle("has-chat", Boolean(history && history.length > 0));

  if (!history.length) {
    feed.innerHTML = `
      <div class="aura-empty-welcome">
        <div><strong>Pode falar ou escrever naturalmente — eu resolvo pra você.</strong></div>
        <div>Eu crio reuniões, gero atas e fluxogramas, organizo sua agenda, protejo cofres AES-256 e mando fotos direto pro Ctrl+V.</div>
        <div class="aura-empty-examples">
          <button type="button" class="aura-example-pill" data-aura-prompt="Vou entrar em reunião agora sobre Qualidade e Processos CPA">Iniciar reunião de Qualidade</button>
          <button type="button" class="aura-example-pill" data-aura-prompt="Organiza o meu dia e me diz o que está pendente">Organizar meu dia</button>
          <button type="button" class="aura-example-pill" data-aura-prompt="Me lembra amanhã às 14h de revisar o fluxograma com o chefe">Criar lembrete amanhã 14h</button>
          <button type="button" class="aura-example-pill" data-aura-prompt="Gera um fluxograma visual da minha última reunião">Fluxograma da última reunião</button>
        </div>
      </div>
    `;
    feed.querySelectorAll("[data-aura-prompt]").forEach((btn) => {
      btn.addEventListener("click", () => sendAuraHomeMessage(btn.dataset.auraPrompt));
    });
    return;
  }

  feed.innerHTML = "";
  for (const turn of history) {
    const wrap = document.createElement("div");
    wrap.className = `aura-turn ${turn.role === "user" ? "user" : "aura"}`;

    const bubble = document.createElement("div");
    bubble.className = "aura-bubble";
    bubble.innerHTML = turn.role === "user" ? escapeHtml(turn.text) : renderMarkdown(turn.text || "");
    wrap.appendChild(bubble);

    if (turn.role !== "user" && turn.text && turn.text !== "Pensando e executando…") {
      const ttsBtn = document.createElement("button");
      ttsBtn.type = "button";
      ttsBtn.className = "tts-speak-btn";
      ttsBtn.textContent = "🔊 Ouvir";
      ttsBtn.addEventListener("click", () => speakAuraText(turn.text, ttsBtn));
      wrap.appendChild(ttsBtn);
    }

    if (turn.cards && turn.cards.length) {
      const cardsEl = document.createElement("div");
      cardsEl.className = "aura-action-cards";
      for (const c of turn.cards) {
        if ((c.kind || "").startsWith("vision_")) {
          const vCard = document.createElement("div");
          vCard.className = "vision-card";
          const fieldsHtml = (c.fields || [])
            .map((f) => `<span class="vision-field-chip"><strong>${escapeHtml(f.label)}:</strong> ${escapeHtml(f.value)}</span>`)
            .join("");
          const stepsHtml = (c.diagnosis_steps || []).length
            ? `<ol class="vision-steps">${c.diagnosis_steps.map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ol>`
            : "";
          const mermaidId = c.mermaid_code ? `vm_${Math.random().toString(36).slice(2, 9)}` : "";
          vCard.innerHTML = `
            <div class="vision-card-head">
              ${c.image_url ? `<img class="aura-action-card-img" src="${escapeHtml(c.image_url)}" alt="foto" />` : ""}
              <div class="aura-action-card-body">
                <span class="vision-cat-pill">${escapeHtml(c.category_label || "Leitura Visual")}</span>
                <div class="aura-action-card-title">${escapeHtml(c.title || "")}</div>
                <div class="aura-action-card-sub">${escapeHtml(c.subtitle || "")}</div>
              </div>
            </div>
            ${fieldsHtml ? `<div class="vision-fields">${fieldsHtml}</div>` : ""}
            ${stepsHtml}
            ${mermaidId ? `<div class="vision-mermaid-box" id="${mermaidId}"><span class="meta-subtle">Renderizando fluxograma…</span></div>` : ""}
            <div class="vision-card-foot">
              <span class="meta-subtle">${c.mermaid_code ? "Fluxograma extraído da foto" : c.ticket_draft ? "Chamado técnico pronto" : "Foto salva e lida"}</span>
              <div style="display:flex;gap:6px;flex-wrap:wrap;">
                <a class="btn-wa" href="https://wa.me/?text=${encodeURIComponent(c.ticket_draft || `${c.title || 'Análise AURA'}: ${c.extracted_text || c.subtitle || ''}`)}" target="_blank" rel="noopener">WhatsApp</a>
                ${state.config?.has_trello ? `<button type="button" class="btn btn-subtle" data-vision-trello="1">Enviar pro Trello</button>` : ""}
                ${c.cta_label ? `<button type="button" class="btn btn-primary" data-vision-cta="1">${escapeHtml(c.cta_label)}</button>` : ""}
              </div>
            </div>
          `;
          const ctaBtn = vCard.querySelector("[data-vision-cta]");
          if (ctaBtn) {
            ctaBtn.addEventListener("click", () => handleAuraCardAction(c.cta_action, c.cta_target, c));
          }
          const trBtn = vCard.querySelector("[data-vision-trello]");
          if (trBtn) {
            trBtn.addEventListener("click", async () => {
              trBtn.disabled = true;
              try {
                const descLines = [];
                if (c.ticket_draft) descLines.push(c.ticket_draft);
                else if (c.extracted_text) descLines.push(c.extracted_text);
                if (c.fields?.length) {
                  descLines.push("\n" + c.fields.map((f) => `- **${f.label}:** ${f.value}`).join("\n"));
                }
                const created = await api("/api/trello/cards", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({
                    name: c.title || "Registro via AURA",
                    desc: descLines.join("\n").trim(),
                    clip_id: c.clip_id || "",
                  }),
                });
                toast(`Cartão "${created.name}" criado no Trello${created.attached_image ? " com a foto anexada" : ""}!`, "success");
                if (created.url) window.open(created.url, "_blank", "noopener");
              } catch (err) {
                toast(err.message, "error");
              } finally {
                trBtn.disabled = false;
              }
            });
          }
          cardsEl.appendChild(vCard);

          if (mermaidId && c.mermaid_code && window.mermaid) {
            setTimeout(async () => {
              try {
                window.mermaid.initialize({ startOnLoad: false, theme: "dark" });
                const { svg } = await window.mermaid.render(`svg_${mermaidId}`, c.mermaid_code);
                const el = document.getElementById(mermaidId);
                if (el) el.innerHTML = svg;
              } catch (_) {
                const el = document.getElementById(mermaidId);
                if (el) el.innerHTML = `<pre class="meta-subtle">${escapeHtml(c.mermaid_code)}</pre>`;
              }
            }, 60);
          }
          continue;
        }

        const card = document.createElement("div");
        card.className = `aura-action-card kind-${escapeHtml(c.kind || "info")}`;
        card.innerHTML = `
          ${c.image_url ? `<img class="aura-action-card-img" src="${escapeHtml(c.image_url)}" alt="img" />` : ""}
          <div class="aura-action-card-body">
            <div class="aura-action-card-title">${escapeHtml(c.title || "")}</div>
            <div class="aura-action-card-sub">${escapeHtml(c.subtitle || "")}</div>
          </div>
          ${c.cta_label ? `<button type="button" class="btn btn-subtle">${escapeHtml(c.cta_label)}</button>` : ""}
        `;
        const ctaBtn = card.querySelector("button");
        if (ctaBtn && c.cta_action) {
          ctaBtn.addEventListener("click", () => handleAuraCardAction(c.cta_action, c.cta_target, c));
        }
        cardsEl.appendChild(card);
      }
      wrap.appendChild(cardsEl);
    }
    feed.appendChild(wrap);
  }
  feed.scrollTop = feed.scrollHeight;
}

async function handleAuraCardAction(action, target, cardObj = null) {
  if (action === "open_view") {
    if (target === "voice") openVoiceLiveModal();
    else if (target === "radar") openRadarModal();
    else if (target === "knowledge") openKnowledgeModal();
    else if (target === "memory") openMemory();
    else switchMainView(target);
  } else if (action === "restore_agenda" && target) {
    await restoreAgendaItem(target);
  } else if (action === "open_meeting" && target) {
    await selectMeeting(target);
  } else if (action === "open_meeting_minutes" && target) {
    await selectMeeting(target);
    switchLeftTab("minutes");
  } else if (action === "open_meeting_deliverables" && target) {
    await selectMeeting(target);
    switchLeftTab("deliverables");
  } else if (action === "open_url" && target) {
    window.open(target, "_blank", "noopener");
  } else if (action === "copy_text" && target) {
    try {
      await navigator.clipboard.writeText(target);
      toast("Texto copiado pronto para colar no WhatsApp ou chamado!", "success");
    } catch (_) {
      toast(target, "info");
    }
  } else if (action === "save_vision_flowchart" && cardObj) {
    try {
      const res = await api("/api/vision/save-flowchart", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: cardObj.title || "Fluxograma do Quadro Branco",
          summary: cardObj.subtitle || "",
          mermaid_code: cardObj.mermaid_code || "",
          extracted_text: cardObj.extracted_text || "",
          vault_id: state.activeVaultId || "geral",
        }),
      });
      await refreshMeetingsList();
      await selectMeeting(res.meeting.id);
      switchLeftTab("deliverables");
      toast("Fluxograma salvo como reunião e aberto em Entregáveis!", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }
}

// ─── Radar Visual de Pendências & Cérebro CPA ────────────────────────────────

const radarState = { data: null, filter: "open", owner: "" };

async function openRadarModal() {
  $("radarModal")?.classList.remove("hidden");
  await refreshRadarModal();
}

async function refreshRadarModal() {
  try {
    const vid = state.activeVaultId || "geral";
    radarState.data = await api(`/api/radar?vault_id=${encodeURIComponent(vid)}`);
    renderRadarModal();
  } catch (err) {
    toast(err.message, "error");
  }
}

function renderRadarModal() {
  const data = radarState.data;
  if (!data) return;
  const c = data.counts || {};
  $("radarKpiRow").innerHTML = `
    <div class="radar-kpi"><div class="radar-kpi-val">${c.open || 0}</div><div class="radar-kpi-lbl">Abertas</div></div>
    <div class="radar-kpi danger"><div class="radar-kpi-val">${c.overdue || 0}</div><div class="radar-kpi-lbl">Atrasadas</div></div>
    <div class="radar-kpi warn"><div class="radar-kpi-val">${c.today || 0}</div><div class="radar-kpi-lbl">Para hoje</div></div>
    <div class="radar-kpi ok"><div class="radar-kpi-val">${c.done || 0}</div><div class="radar-kpi-lbl">Concluídas</div></div>
  `;

  const sel = $("radarOwnerFilter");
  const curOwner = radarState.owner;
  sel.innerHTML = `<option value="">Todos os responsáveis</option>` +
    (data.owners || []).map((o) => `<option value="${escapeHtml(o)}" ${o === curOwner ? "selected" : ""}>${escapeHtml(o)}</option>`).join("");

  let items = data.items || [];
  if (radarState.filter === "open") items = items.filter((x) => !x.done);
  else if (radarState.filter === "overdue") items = items.filter((x) => x.urgency === "overdue");
  else if (radarState.filter === "done") items = items.filter((x) => x.done);
  if (radarState.owner) items = items.filter((x) => x.owner === radarState.owner);

  const list = $("radarList");
  if (!items.length) {
    list.innerHTML = `<div class="meeting-empty-vault">Nenhuma pendência neste filtro. Tudo em dia!</div>`;
    return;
  }

  list.innerHTML = "";
  for (const item of items) {
    const row = document.createElement("div");
    row.className = `radar-item urg-${item.urgency}`;
    row.innerHTML = `
      <input type="checkbox" ${item.done ? "checked" : ""} style="margin-top:3px;cursor:pointer;" />
      <div class="radar-item-body">
        <div class="radar-item-title">${escapeHtml(item.title)}</div>
        <div class="radar-item-meta">
          <strong>${escapeHtml(item.owner)}</strong> · ${escapeHtml(item.deadline)} · ${escapeHtml(item.source_label)} (${escapeHtml(item.meeting_title)})
        </div>
      </div>
      <div class="radar-item-actions">
        <button type="button" class="btn-link" data-copy-wa="1" title="Copiar mensagem educada de cobrança">Copiar</button>
        <a class="btn-wa" href="${escapeHtml(item.whatsapp_url)}" target="_blank" rel="noopener">WhatsApp</a>
      </div>
    `;
    row.querySelector("input[type=checkbox]").addEventListener("change", async (e) => {
      try {
        await api(`/api/radar/${encodeURIComponent(item.id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ done: e.target.checked }),
        });
        await Promise.all([refreshRadarModal(), refreshAgenda(), refreshAuraHome()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });
    row.querySelector("[data-copy-wa]").addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(item.whatsapp_text);
        toast("Cobrança educada copiada pro Ctrl+V!", "success");
      } catch (_) {}
    });
    list.appendChild(row);
  }
}

async function openKnowledgeModal() {
  $("knowledgeModal")?.classList.remove("hidden");
  await refreshKnowledgeDocs();
  setTimeout(() => $("kbAskInput")?.focus(), 60);
}

async function refreshKnowledgeDocs() {
  try {
    const info = await api("/api/knowledge");
    $("kbModalSub").textContent = `${info.doc_count} documento(s) catalogados (${info.deep_count || 0} lidos em profundidade · ${info.chunk_count} trechos) · citação exata`;

    // Pastas de rede/locais conectadas
    const fBox = $("kbFoldersList");
    if (fBox) {
      const folders = info.folders || [];
      if (!folders.length) {
        fBox.innerHTML = `<span class="meta-subtle">Nenhuma pasta extra conectada (ex.: W:\\TEC\\05_Manuais Tecnicos).</span>`;
      } else {
        fBox.innerHTML = "";
        for (const f of folders) {
          const pill = document.createElement("span");
          pill.className = "vault-pill enc";
          pill.style.cssText = "display:inline-flex;align-items:center;gap:6px;padding:4px 9px;font-size:11.5px;";
          pill.innerHTML = `<span>${escapeHtml(f)}</span><button type="button" style="background:none;border:none;color:inherit;cursor:pointer;padding:0;font-weight:700;" title="Desconectar pasta">✕</button>`;
          pill.querySelector("button").addEventListener("click", async () => {
            if (!confirm(`Remover pasta "${f}" do Cérebro CPA?`)) return;
            await api(`/api/knowledge/folders?folder=${encodeURIComponent(f)}`, { method: "DELETE" });
            await refreshKnowledgeDocs();
            toast("Pasta removida do índice.", "info");
          });
          fBox.appendChild(pill);
        }
      }
    }

    // Progresso da indexação em segundo plano
    const prog = $("kbSyncProgress");
    const st = info.sync_status || {};
    if (prog) {
      if (st.syncing) {
        prog.textContent = st.phase === "cataloging"
          ? `Mapeando pastas de manuais… (${st.cataloged || 0} encontrados)`
          : `Lendo manuais em segundo plano: ${st.deep_indexed || 0}/${st.cataloged || info.doc_count} (${st.current_file || "…"}) — já pode pesquisar!`;
        clearTimeout(window._kbPollTimer);
        window._kbPollTimer = setTimeout(() => {
          if (!$("knowledgeModal")?.classList.contains("hidden")) refreshKnowledgeDocs();
        }, 2500);
      } else if (st.last_sync_at) {
        prog.textContent = `Última sincronização: ${st.last_sync_at}${st.last_error ? ` · aviso: ${st.last_error}` : ""}`;
      } else {
        prog.textContent = "";
      }
    }

    const list = $("kbDocsList");
    if (!info.docs.length) {
      list.innerHTML = `<div class="meeting-empty-vault">Nenhum documento indexado ainda. Conecte uma pasta de manuais acima ou suba um arquivo!</div>`;
      return;
    }
    list.innerHTML = "";
    for (const d of info.docs) {
      const row = document.createElement("div");
      row.className = "kb-doc-row";
      const displayTitle = d.folder ? `${d.folder} / ${d.name}` : d.name;
      const statusBadge = d.deep_indexed ? `${d.chunks} trechos` : "catalogado (lê sob demanda)";
      row.innerHTML = `
        <div style="min-width:0;flex:1;">
          <div style="font-weight:600;color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(displayTitle)}</div>
          <div class="meta-subtle">${escapeHtml(d.origin)} · ${statusBadge} · ${d.size_kb} KB</div>
        </div>
        ${d.can_delete ? `<button type="button" class="btn-link" data-del-kb="${escapeHtml(d.name)}">Remover</button>` : `<span class="vault-pill">${escapeHtml(d.origin)}</span>`}
      `;
      const delBtn = row.querySelector("[data-del-kb]");
      if (delBtn) {
        delBtn.addEventListener("click", async () => {
          if (!confirm(`Remover "${d.name}" do Cérebro CPA?`)) return;
          await api(`/api/knowledge/${encodeURIComponent(d.name)}`, { method: "DELETE" });
          await Promise.all([refreshKnowledgeDocs(), refreshAuraHome()]);
          toast("Documento removido.", "info");
        });
      }
      list.appendChild(row);
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

async function askKnowledgeSubmit(question) {
  const cleaned = (question || "").trim();
  if (!cleaned) return;
  const box = $("kbAnswerBox");
  const btn = $("btnKbAsk");
  btn.disabled = true;
  box.classList.remove("hidden");
  box.innerHTML = `<span class="meta-subtle">Pesquisando nos documentos da CPA…</span>`;
  try {
    const res = await api("/api/knowledge/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: cleaned }),
    });
    const citHtml = (res.citations || []).length
      ? `<div class="kb-citations">${res.citations
          .map((c) => `<div class="kb-cit-item"><strong>${escapeHtml(c.file)} · ${escapeHtml(c.location)}</strong><br/>${escapeHtml(c.excerpt)}</div>`)
          .join("")}</div>`
      : "";
    box.innerHTML = `<div>${renderMarkdown(res.answer || "")}</div>${citHtml}`;
  } catch (err) {
    box.innerHTML = `<span style="color:#fca5a5;">${escapeHtml(err.message)}</span>`;
  } finally {
    btn.disabled = false;
  }
}

async function sendAuraHomeMessage(text) {
  const cleaned = (text || "").trim();
  if (!cleaned) return;
  const sendBtn = $("btnAuraHomeSend");
  if (sendBtn) sendBtn.disabled = true;

  const currentHist = [...(state.auraHome?.history || []), { role: "user", text: cleaned }, { role: "aura", text: "Pensando e executando…" }];
  renderAuraHomeFeed(currentHist);

  try {
    const res = await api("/api/aura/interact", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: cleaned,
        vault_id: state.activeVaultId || "geral",
        meeting_id: state.currentMeeting?.id || "",
      }),
    });
    if (state.auraHome) state.auraHome.history = res.history || [];
    const refreshes = [];
    if (res.refresh_areas?.includes("agenda")) refreshes.push(refreshAgenda());
    if (res.refresh_areas?.includes("meetings")) refreshes.push(refreshMeetingsList());
    if (res.refresh_areas?.includes("sharepoint")) refreshes.push(refreshSharePoint(true));
    if (res.refresh_areas?.includes("vaults")) refreshes.push(refreshVaults());
    refreshes.push(refreshAuraHome());
    await Promise.all(refreshes);

    if (res.auto_nav?.type === "open_view") {
      if (res.auto_nav.view === "voice") openVoiceLiveModal();
      else if (res.auto_nav.view === "radar") openRadarModal();
      else if (res.auto_nav.view === "knowledge") openKnowledgeModal();
      else switchMainView(res.auto_nav.view);
    } else if (res.auto_nav?.type === "open_meeting" && res.auto_nav.id) {
      await selectMeeting(res.auto_nav.id);
    }
  } catch (err) {
    toast(err.message, "error");
    renderAuraHomeFeed(state.auraHome?.history || []);
  } finally {
    if (sendBtn) sendBtn.disabled = false;
  }
}

async function uploadFileToAuraHome(file) {
  if (!file) return;
  const typedHint = ($("auraHomeInput")?.value || "").trim();
  if (typedHint) $("auraHomeInput").value = "";
  const isImg = (file.type || "").startsWith("image/") || /\.(png|jpe?g|webp|bmp|gif)$/i.test(file.name);
  toast(isImg ? `Lendo foto "${file.name}" com Visão AURA…` : `Enviando "${file.name}" para a AURA…`, "info");
  const fd = new FormData();
  fd.append("file", file);
  const qs = new URLSearchParams({
    vault_id: state.activeVaultId || "geral",
    meeting_id: state.currentMeeting?.id || "",
    instruction: typedHint,
  });
  try {
    const res = await api(`/api/aura/upload?${qs.toString()}`, { method: "POST", body: fd });
    state.auraHome = res.snapshot;
    renderAuraHome();
    if (res.refresh_areas?.includes("meetings")) await refreshMeetingsList();
    if (res.refresh_areas?.includes("sharepoint")) await refreshSharePoint(true);
    toast(isImg ? "Foto lida e analisada pela AURA!" : `"${file.name}" processado pela AURA!`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

// ─── SharePoint Hub (Celular → PC, Biblioteca & Acervo Organizado) ───────────

async function refreshSharePoint(silent = false) {
  try {
    const [info, clips] = await Promise.all([api("/api/sharepoint/status"), api("/api/clipboard")]);
    state.sharepoint = info;
    state.clips = clips || [];
    const inboxCount = (info.inbox || []).length;
    const badge = $("spInboxBadge");
    badge.textContent = inboxCount;
    badge.classList.toggle("hidden", inboxCount === 0);
    if (state.activeView === "sharepoint") {
      renderQuickClips();
      renderSharePointView();
    }
  } catch (err) {
    if (!silent) toast(err.message, "error");
  }
}

function renderQuickClips() {
  const strip = $("clipStrip");
  const clips = state.clips || [];
  if (!clips.length) {
    strip.classList.add("hidden");
    strip.innerHTML = "";
    return;
  }
  strip.classList.remove("hidden");
  strip.innerHTML = clips
    .slice(0, 12)
    .map((c) => {
      if (c.kind === "image") {
        return `
          <div class="clip-card">
            <img class="sp-thumb" src="/api/clipboard/${escapeHtml(c.id)}/image" alt="img" />
            <div class="clip-card-text">${escapeHtml(c.filename || "Imagem")}</div>
            <button class="btn-link" data-clip-copy="${escapeHtml(c.id)}" data-tip="Colocar imagem no Ctrl+V do PC">Ctrl+V</button>
            <button class="btn-link" data-clip-del="${escapeHtml(c.id)}" title="Remover">✕</button>
          </div>`;
      }
      return `
        <div class="clip-card">
          <div class="clip-card-text" title="${escapeHtml(c.text)}">${escapeHtml(c.text)}</div>
          <button class="btn-link" data-clip-copy="${escapeHtml(c.id)}" data-tip="Colocar texto no Ctrl+V do PC">Ctrl+V</button>
          <button class="btn-link" data-clip-del="${escapeHtml(c.id)}" title="Remover">✕</button>
        </div>`;
    })
    .join("");

  strip.querySelectorAll("[data-clip-copy]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/clipboard/${btn.dataset.clipCopy}/copy`, { method: "POST" });
        toast("Pronto no Ctrl + V do PC!", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });
  strip.querySelectorAll("[data-clip-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/clipboard/${btn.dataset.clipDel}`, { method: "DELETE" });
      await refreshSharePoint(true);
    });
  });
}

async function sendClipText(text) {
  if (!text.trim()) return;
  try {
    await api("/api/clipboard/text", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, auto_copy: true }),
    });
    await refreshSharePoint(true);
    toast("Texto enviado direto pro Ctrl + V do PC!", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function sendClipImage(file) {
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  toast("Enviando imagem para o Ctrl + V do PC…", "info");
  try {
    await api("/api/clipboard/image", { method: "POST", body: form });
    await refreshSharePoint(true);
    toast("Imagem pronta! Basta apertar Ctrl + V no PC.", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function copySharePointFileToClipboard(relPath) {
  try {
    const res = await api("/api/sharepoint/copy-clipboard", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ rel_path: relPath }),
    });
    toast(`${res.kind === "image" ? "Imagem" : "Texto"} pronto no Ctrl + V do PC!`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

function renderSharePointView() {
  const sp = state.sharepoint || {};
  const left = $("spLeftCol");
  const right = $("spRightCol");

  $("chkSpAutoSave").checked = sp.auto_save !== false;
  $("chkSpAutoFlow").checked = sp.auto_flow !== false;

  // Pipeline visual vivo do Fluxo Automático
  const flowBar = $("spFlowBar");
  if (flowBar) {
    const nIn = (sp.inbox || []).length;
    const nClips = (state.clips || []).length;
    const nAtas = (sp.saved_minutes || []).length;
    const nDeliv = (sp.saved_deliverables || []).length;
    const nDocs = (sp.docs_library || []).length;
    const autoOn = sp.auto_flow !== false;
    flowBar.innerHTML = `
      <span class="flow-node">Entrada <strong>${nIn}</strong></span>
      <span class="flow-arrow">→</span>
      <span class="flow-node ${autoOn ? "flow-active" : ""}">Fluxo Automático <strong>${autoOn ? "Ativo" : "Pausado"}</strong></span>
      <span class="flow-arrow">→</span>
      <span class="flow-node">Ctrl+V <strong>${nClips}</strong></span>
      <span class="flow-node">Atas <strong>${nAtas}</strong></span>
      <span class="flow-node">Entregáveis <strong>${nDeliv}</strong></span>
      <span class="flow-node">Biblioteca <strong>${nDocs}</strong></span>
    `;
  }

  if (!sp.configured || !sp.exists) {
    $("spPathLabel").textContent = sp.configured ? `Pasta não encontrada: ${sp.root}` : "SharePoint / OneDrive não conectado";
    $("spPathHint").textContent = "Clique em 'Escolher pasta…' no topo para conectar sua pasta sincronizada. O AURA organiza as 4 subpastas automaticamente.";
    left.innerHTML = `
      <div class="sp-onboard-card">
        <div class="empty-icon" style="margin:0;">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
        </div>
        <div class="empty-title" style="margin:0;">Conecte seu SharePoint em 1 clique</div>
        <div class="clean-item-desc">Escolha a pasta sincronizada do SharePoint ou OneDrive neste PC. O AURA cria automaticamente as 4 pastas organizadas:</div>
        <div class="sp-folder-grid">
          <div class="sp-folder-pill"><strong>01_Entrada_Celular</strong><span>Áudios, fotos e notas</span></div>
          <div class="sp-folder-pill"><strong>02_Atas</strong><span>Atas por Ano-Mês</span></div>
          <div class="sp-folder-pill"><strong>03_Entregaveis</strong><span>Fluxogramas e RACI</span></div>
          <div class="sp-folder-pill"><strong>04_Documentos_Pauta</strong><span>PDFs e planilhas</span></div>
        </div>
        <div style="margin-top:6px;">
          <button class="btn btn-primary" id="btnSpPickInline">Escolher pasta do SharePoint…</button>
        </div>
      </div>`;
    right.innerHTML = `
      <div class="sp-onboard-card">
        <div class="empty-icon" style="margin:0;">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="2" width="14" height="20" rx="2"/><line x1="12" y1="18" x2="12.01" y2="18"/></svg>
        </div>
        <div class="empty-title" style="margin:0;">Fluxo prático Celular → PC</div>
        <div class="clean-item-desc">Mesmo com o celular na rede <strong>Convidados</strong> ou no <strong>4G</strong>, basta enviar áudios, fotos ou PDFs para <code>01_Entrada_Celular</code> pelo app do SharePoint ou OneDrive.</div>
        <div class="clean-item-desc">Em poucos segundos o <strong>Fluxo Automático</strong> coloca fotos/textos direto no seu <strong>Ctrl+V</strong>, transforma áudios em Ata e envia PDFs para a biblioteca da CPA.</div>
      </div>`;
    const btn = $("btnSpPickInline");
    if (btn) btn.addEventListener("click", pickSharePointFolder);
    return;
  }

  $("spPathLabel").textContent = sp.root;
  $("spPathHint").textContent = "Conectado · Áudios e documentos enviados pelo celular aparecem automaticamente em Entrada do Celular.";

  // Coluna Esquerda: Atividade Automática + 01 Entrada Celular + 04 Documentos de Pauta
  const flowEvents = sp.flow_events || [];
  const inbox = sp.inbox || [];
  let leftHtml = "";

  if (flowEvents.length) {
    leftHtml += `<div class="doc-section"><div class="doc-label">Fluxo Automático · Processados recentemente</div>`;
    for (const ev of flowEvents.slice(0, 6)) {
      leftHtml += `
        <div class="sp-file-row">
          <div class="sp-file-info">
            <div class="sp-file-name">${escapeHtml(ev.filename)}</div>
            <div class="sp-file-meta">${escapeHtml(ev.time)} · ${escapeHtml(ev.summary)}</div>
          </div>
          <span class="pill ${ev.ok ? "pill-high" : "pill-warn"}">${ev.ok ? "Auto" : "Aviso"}</span>
        </div>`;
    }
    leftHtml += `</div>`;
  }

  leftHtml += `
    <div class="doc-section">
      <div class="sp-section-head">
        <span class="doc-label" style="margin:0;">01 · Entrada do Celular (${inbox.length})</span>
        <button class="btn-link" data-sp-open="01_Entrada_Celular">Abrir pasta</button>
      </div>`;

  if (!inbox.length) {
    leftHtml += `<div class="clean-item"><div class="clean-item-desc">Pasta limpa. Com o <strong>Fluxo Automático</strong> ligado, qualquer imagem, texto, PDF ou áudio jogado em <code>01_Entrada_Celular</code> segue sozinho pro Ctrl+V, biblioteca ou Ata em poucos segundos.</div></div>`;
  } else {
    for (const f of inbox) {
      const isAudio = f.kind === "audio";
      const isImage = f.kind === "image";
      const kindTag = isAudio ? "Áudio" : isImage ? "Imagem" : "Documento";
      const thumbHtml = isImage
        ? `<img class="sp-thumb" src="/api/sharepoint/preview?rel_path=${encodeURIComponent(f.rel_path)}" alt="" />`
        : "";
      let actionsHtml = "";
      if (isAudio) {
        actionsHtml = `
          <button class="btn-link" data-sp-import="${escapeHtml(f.rel_path)}" data-sp-new="1" data-tip="Cria uma nova reunião, transcreve o áudio e move para _Processados">Nova reunião</button>
          <button class="btn-link" data-sp-import="${escapeHtml(f.rel_path)}" data-sp-new="0" data-tip="Transcreve e adiciona na reunião aberta atualmente">Nesta reunião</button>`;
      } else if (isImage) {
        actionsHtml = `
          <button class="btn-link" data-sp-clip="${escapeHtml(f.rel_path)}" data-tip="Coloca esta imagem direto no Ctrl + V do PC">Ctrl+V</button>
          <button class="btn-link" data-sp-open="${escapeHtml(f.rel_path)}" data-tip="Abrir imagem">Abrir</button>`;
      } else {
        actionsHtml = `
          <button class="btn-link" data-sp-clip="${escapeHtml(f.rel_path)}" data-tip="Copia o texto deste arquivo direto pro Ctrl + V do PC">Ctrl+V</button>
          <button class="btn-link" data-sp-import="${escapeHtml(f.rel_path)}" data-sp-new="0" data-tip="Anexa este documento como contexto da reunião aberta">Anexar</button>`;
      }
      leftHtml += `
        <div class="sp-file-row">
          ${thumbHtml}
          <div class="sp-file-info">
            <div class="sp-file-name">${escapeHtml(f.name)}</div>
            <div class="sp-file-meta">${kindTag} · ${escapeHtml(f.size)} · ${escapeHtml(f.modified)}</div>
          </div>
          <div class="sp-file-actions">${actionsHtml}</div>
        </div>`;
    }
  }
  leftHtml += `</div>`;

  const docs = sp.docs_library || [];
  leftHtml += `
    <div class="doc-section">
      <div class="sp-section-head">
        <span class="doc-label" style="margin:0;">04 · Biblioteca de Documentos (${docs.length})</span>
        <button class="btn-link" data-sp-open="04_Documentos_Pauta">Abrir pasta</button>
      </div>`;
  if (!docs.length) {
    leftHtml += `<div class="clean-item"><div class="clean-item-desc">Coloque propostas, planilhas (<code>.xlsx</code>) e PDFs recorrentes em <code>04_Documentos_Pauta</code> para anexar em qualquer reunião com 1 clique.</div></div>`;
  } else {
    for (const f of docs) {
      leftHtml += `
        <div class="sp-file-row">
          <div class="sp-file-info">
            <div class="sp-file-name">${escapeHtml(f.name)}</div>
            <div class="sp-file-meta">${escapeHtml(f.size)} · ${escapeHtml(f.modified)}</div>
          </div>
          <div class="sp-file-actions">
            <button class="btn-link" data-sp-import="${escapeHtml(f.rel_path)}" data-sp-new="0" data-sp-keep="1">Anexar</button>
          </div>
        </div>`;
    }
  }
  leftHtml += `</div>`;
  left.innerHTML = leftHtml;

  // Coluna Direita: 02 Atas Salvas + 03 Entregáveis
  const mins = sp.saved_minutes || [];
  let rightHtml = `
    <div class="doc-section">
      <div class="sp-section-head">
        <span class="doc-label" style="margin:0;">02 · Atas Organizadas (${mins.length})</span>
        <button class="btn-link" data-sp-open="02_Atas">Abrir pasta</button>
      </div>`;
  if (!mins.length) {
    rightHtml += `<div class="clean-item"><div class="clean-item-desc">As Atas geradas serão organizadas automaticamente por <code>Ano-Mês</code> aqui.</div></div>`;
  } else {
    for (const f of mins) {
      rightHtml += `
        <div class="sp-file-row">
          <div class="sp-file-info">
            <div class="sp-file-name">${escapeHtml(f.name)}</div>
            <div class="sp-file-meta">${escapeHtml(f.rel_path)} · ${escapeHtml(f.modified)}</div>
          </div>
          <div class="sp-file-actions">
            <button class="btn-link" data-sp-open="${escapeHtml(f.rel_path)}">Abrir</button>
          </div>
        </div>`;
    }
  }
  rightHtml += `</div>`;

  const delivs = sp.saved_deliverables || [];
  rightHtml += `
    <div class="doc-section">
      <div class="sp-section-head">
        <span class="doc-label" style="margin:0;">03 · Entregáveis Salvos (${delivs.length})</span>
        <button class="btn-link" data-sp-open="03_Entregaveis">Abrir pasta</button>
      </div>`;
  if (!delivs.length) {
    rightHtml += `<div class="clean-item"><div class="clean-item-desc">Fluxogramas (<code>.svg</code> e <code>.md</code>), Matrizes RACI e Follow-ups salvos aparecem aqui.</div></div>`;
  } else {
    for (const f of delivs) {
      rightHtml += `
        <div class="sp-file-row">
          <div class="sp-file-info">
            <div class="sp-file-name">${escapeHtml(f.name)}</div>
            <div class="sp-file-meta">${escapeHtml(f.size)} · ${escapeHtml(f.modified)}</div>
          </div>
          <div class="sp-file-actions">
            <button class="btn-link" data-sp-open="${escapeHtml(f.rel_path)}">Abrir</button>
          </div>
        </div>`;
    }
  }
  rightHtml += `</div>`;
  right.innerHTML = rightHtml;

  // Bind ações
  [left, right].forEach((col) => {
    col.querySelectorAll("[data-sp-open]").forEach((btn) => {
      btn.addEventListener("click", () => openSharePointPath(btn.dataset.spOpen));
    });
    col.querySelectorAll("[data-sp-import]").forEach((btn) => {
      btn.addEventListener("click", () =>
        importFromSharePoint(btn.dataset.spImport, btn.dataset.spNew === "1", btn.dataset.spKeep !== "1")
      );
    });
    col.querySelectorAll("[data-sp-clip]").forEach((btn) => {
      btn.addEventListener("click", () => copySharePointFileToClipboard(btn.dataset.spClip));
    });
  });
}

async function pickSharePointFolder() {
  toast("Abrindo seletor de pastas do Windows…", "info");
  try {
    const res = await api("/api/sharepoint/pick-folder", { method: "POST" });
    if (res.cancelled) return;
    state.sharepoint = res;
    renderSharePointView();
    await loadAppConfig();
    toast("Pasta do SharePoint conectada e organizada!", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function openSharePointPath(subfolder = "") {
  try {
    await api("/api/sharepoint/open", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ subfolder }),
    });
  } catch (err) {
    toast(err.message, "error");
  }
}

async function importFromSharePoint(relPath, createNew, moveAfter) {
  toast("Importando arquivo do SharePoint…", "info");
  try {
    const res = await api("/api/sharepoint/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        rel_path: relPath,
        meeting_id: createNew ? null : state.currentMeeting?.id || null,
        create_new_meeting: createNew,
        move_after: moveAfter,
      }),
    });
    state.currentMeeting = res.meeting;
    await Promise.all([refreshMeetingsList(), refreshSharePoint(true)]);
    switchMainView("meetings");
    renderCurrentMeeting();
    if (res.imported_type === "audio") {
      switchLeftTab("transcript");
      toast(`Áudio transcrito (${res.added_count} falas) e movido para _Processados!`, "success");
    } else {
      toast(`Documento anexado: ${res.attachment?.filename}`, "success");
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

async function saveDeliverableToSharePoint(kind) {
  if (!state.currentMeeting) return;
  const svgEl = kind === "flowchart" ? $("mermaidStage")?.querySelector("svg") : null;
  const svgContent = svgEl ? svgEl.outerHTML : "";
  try {
    const res = await api(`/api/meetings/${state.currentMeeting.id}/sharepoint-save-deliverable`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind, svg_content: svgContent }),
    });
    await refreshSharePoint(true);
    toast(`Salvo no SharePoint (${res.paths.length} arquivo(s))!`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function refreshAgenda() {
  state.agenda = await api("/api/agenda");
  const today = todayISO();
  const todayCount = state.agenda.filter((i) => !i.done && i.date === today).length;
  const badge = $("agendaTodayBadge");
  badge.textContent = todayCount;
  badge.classList.toggle("hidden", todayCount === 0);
  updateUpcomingReminder();
  if (state.activeView === "agenda") {
    renderCalendar();
    renderAgendaList();
  }
}

function requestBrowserNotificationsIfNeeded() {
  if (!("Notification" in window)) return;
  if (Notification.permission === "default") {
    Notification.requestPermission().catch(() => {});
  }
}

function fireBrowserAgendaAlert(item, diffMin, stage) {
  const dedupKey = `aura_notified::${item.id}::${item.date}::${item.time}::${stage}`;
  try {
    if (localStorage.getItem(dedupKey)) return;
    localStorage.setItem(dedupKey, String(Date.now()));
  } catch (_) {}

  const title = stage === "now" ? "AURA · Lembrete agora" : `AURA · Em ${Math.max(1, diffMin)} min`;
  const body = item.discreet
    ? `Compromisso agendado (${item.time})`
    : `${item.time} — ${item.title}`;

  if (typeof playWakeChime === "function") playWakeChime();
  toast(`${title}: ${body}`, "info");

  if ("Notification" in window && Notification.permission === "granted") {
    try {
      const n = new Notification(title, {
        body,
        icon: "/static/icon-192.png",
        tag: dedupKey,
      });
      n.onclick = () => {
        window.focus();
        switchMainView("agenda");
      };
    } catch (_) {}
  }
}

function updateUpcomingReminder() {
  const chip = $("reminderChip");
  const now = new Date();
  const today = todayISO();

  let soon = null;
  let soonDiff = Infinity;
  for (const item of state.agenda) {
    if (item.done || item.date !== today || !item.time) continue;
    const [hh, mm] = item.time.split(":").map(Number);
    if (Number.isNaN(hh) || Number.isNaN(mm)) continue;
    const target = new Date(now.getFullYear(), now.getMonth(), now.getDate(), hh, mm);
    const diffMin = Math.round((target - now) / 60000);
    if (diffMin >= -10 && diffMin <= 60 && diffMin < soonDiff) {
      soonDiff = diffMin;
      soon = item;
    }
    if (diffMin >= -5 && diffMin <= 0) {
      fireBrowserAgendaAlert(item, diffMin, "now");
    } else if (diffMin >= 1 && diffMin <= 15) {
      fireBrowserAgendaAlert(item, diffMin, "15min");
    }
  }

  if (!soon) {
    chip.classList.add("hidden");
    return;
  }

  const when = soonDiff <= 0 ? "agora" : `em ${soonDiff} min`;
  chip.textContent = soon.discreet ? `Compromisso ${when}` : `${soon.time} · ${soon.title}`;
  chip.classList.remove("hidden");
}

function renderCalendar() {
  const cur = state.calCursor;
  const year = cur.getFullYear();
  const month = cur.getMonth();
  const rawMonth = cur.toLocaleDateString("pt-BR", { month: "long", year: "numeric" });
  $("calMonthLabel").textContent = rawMonth ? rawMonth.charAt(0).toUpperCase() + rawMonth.slice(1) : "";

  const firstWeekday = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const today = todayISO();
  const datesWithEvents = new Set(state.agenda.filter((i) => !i.done).map((i) => i.date));

  let html = "";
  for (let i = 0; i < firstWeekday; i++) {
    html += `<div class="cal-day empty-day"></div>`;
  }
  for (let d = 1; d <= daysInMonth; d++) {
    const iso = `${year}-${String(month + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
    const cls = [
      "cal-day",
      iso === today ? "today" : "",
      state.agendaFilter === "date" && state.selectedDate === iso ? "selected" : "",
      datesWithEvents.has(iso) ? "has-event" : "",
    ].filter(Boolean).join(" ");
    html += `<button class="${cls}" data-cal-date="${iso}">${d}</button>`;
  }

  const grid = $("calGrid");
  grid.innerHTML = html;
  grid.querySelectorAll("[data-cal-date]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedDate = btn.dataset.calDate;
      state.agendaFilter = "date";
      document.querySelectorAll(".agenda-filter").forEach((f) => f.classList.remove("active"));
      renderCalendar();
      renderAgendaList();
    });
  });
}

function renderAgendaList() {
  const container = $("agendaListContainer");
  const today = todayISO();

  let items = [...state.agenda];
  if (state.agendaFilter === "upcoming") items = items.filter((i) => !i.done && i.date >= today);
  else if (state.agendaFilter === "today") items = items.filter((i) => i.date === today);
  else if (state.agendaFilter === "done") items = items.filter((i) => i.done);
  else if (state.agendaFilter === "date" && state.selectedDate) items = items.filter((i) => i.date === state.selectedDate);

  if (!items.length) {
    container.innerHTML = `
      <div class="agenda-empty-card">
        <div class="empty-icon">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>
        </div>
        <div class="empty-title">Agenda livre neste filtro</div>
        <div class="clean-item-desc" style="margin-bottom:14px;">Agende falando ou digitando na barra acima, ou escolha um exemplo pronto abaixo:</div>
        <div class="aura-empty-examples" style="margin-bottom:16px;">
          <button type="button" class="aura-example-pill" data-ag-quick="Reunião de alinhamento amanhã às 10h">Reunião amanhã 10h</button>
          <button type="button" class="aura-example-pill" data-ag-quick="Lembrete sexta às 15h para revisar proposta">Lembrete sexta 15h</button>
          <button type="button" class="aura-example-pill" data-ag-quick="Prazo de entrega do relatório na quinta-feira">Prazo relatório quinta</button>
        </div>
        <button class="btn btn-primary" id="btnEmptyAgendaAdd">+ Novo compromisso</button>
      </div>`;
    const btn = $("btnEmptyAgendaAdd");
    if (btn) btn.addEventListener("click", () => openAgendaModal({ date: state.selectedDate || today }));
    container.querySelectorAll("[data-ag-quick]").forEach((qBtn) => {
      qBtn.addEventListener("click", () => {
        const inp = $("agendaCommandInput");
        if (inp) {
          inp.value = qBtn.dataset.agQuick;
          inp.focus();
        }
      });
    });
    return;
  }

  const groups = new Map();
  for (const item of items) {
    const key = item.date || "Sem data";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  }

  const kindLabel = { reuniao: "Reunião", prazo: "Prazo", lembrete: "Lembrete" };
  let html = "";
  for (const [dateKey, list] of groups.entries()) {
    html += `<div class="agenda-group"><div class="agenda-group-title">${escapeHtml(formatDateHeading(dateKey))}</div>`;
    for (const it of list) {
      const metaParts = [it.participants, it.notes].filter(Boolean).join(" · ");
      html += `
        <div class="agenda-card kind-${escapeHtml(it.kind || "reuniao")} ${it.done ? "done" : ""}">
          <input type="checkbox" class="agenda-check" data-ag-done="${escapeHtml(it.id)}" ${it.done ? "checked" : ""} />
          <div class="agenda-card-body">
            <div class="agenda-card-top">
              ${it.time ? `<span class="agenda-time">${escapeHtml(it.time)}</span>` : ""}
              <span class="agenda-card-title">${escapeHtml(it.title)}</span>
              <span class="pill">${escapeHtml(kindLabel[it.kind] || it.kind)}</span>
              ${it.discreet ? `<span class="pill">Discreto</span>` : ""}
            </div>
            ${metaParts ? `<div class="agenda-card-meta">${escapeHtml(metaParts)}</div>` : ""}
          </div>
          <div class="agenda-card-actions">
            ${it.kind === "reuniao" ? `<button class="btn-link" data-ag-start="${escapeHtml(it.id)}">Abrir sala</button>` : ""}
            <button class="btn-link" data-ag-del="${escapeHtml(it.id)}" title="Excluir">✕</button>
          </div>
        </div>`;
    }
    html += `</div>`;
  }
  container.innerHTML = html;

  container.querySelectorAll("[data-ag-done]").forEach((chk) => {
    chk.addEventListener("change", async () => {
      await api(`/api/agenda/${chk.dataset.agDone}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ done: chk.checked }),
      });
      await refreshAgenda();
    });
  });

  container.querySelectorAll("[data-ag-start]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const res = await api(`/api/agenda/${btn.dataset.agStart}/start-meeting`, { method: "POST" });
      await refreshAgenda();
      await refreshMeetingsList();
      await selectMeeting(res.meeting.id);
      switchMainView("meetings");
      toast(`Sala pronta: ${res.meeting.title}`, "success");
    });
  });

  container.querySelectorAll("[data-ag-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/agenda/${btn.dataset.agDel}`, { method: "DELETE" });
      await refreshAgenda();
    });
  });
}

function openAgendaModal(prefill = {}) {
  state.editingAgendaId = prefill.id || null;
  state.pendingAgendaMeetingId = prefill.meeting_id || null;
  $("agendaModalTitle").textContent = state.editingAgendaId ? "Editar compromisso" : "Novo compromisso";
  $("agTitle").value = prefill.title || "";
  $("agDate").value = prefill.date || state.selectedDate || todayISO();
  $("agTime").value = prefill.time || "";
  $("agKind").value = prefill.kind || "reuniao";
  $("agLens").value = prefill.lens || state.currentMeeting?.lens || "solucoes_digitais";
  $("agParticipants").value = prefill.participants || "";
  $("agNotes").value = prefill.notes || "";
  $("agDiscreet").checked = Boolean(prefill.discreet);
  $("agendaModal").classList.remove("hidden");
  setTimeout(() => $("agTitle").focus(), 30);
}

async function saveAgendaModal() {
  const payload = {
    title: $("agTitle").value.trim(),
    date: $("agDate").value || todayISO(),
    time: $("agTime").value,
    kind: $("agKind").value,
    lens: $("agLens").value,
    participants: $("agParticipants").value.trim(),
    notes: $("agNotes").value.trim(),
    discreet: $("agDiscreet").checked,
    meeting_id: state.pendingAgendaMeetingId,
  };
  if (!payload.title) {
    toast("Informe um título.", "error");
    return;
  }
  await api("/api/agenda", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  $("agendaModal").classList.add("hidden");
  await refreshAgenda();
  toast("Compromisso salvo na Agenda.", "success");
}

// ─── Eventos ─────────────────────────────────────────────────────────────────

function bindEvents() {
  $("btnToggleSidebar").addEventListener("click", () => $("appLayout").classList.toggle("sidebar-collapsed"));
  $("btnNewMeeting").addEventListener("click", () => createNewMeeting());
  $("meetingTitle").addEventListener("change", () => patchCurrentMeeting({ title: $("meetingTitle").value }));

  // Menu Lente & Sigilo
  $("btnLensMenu").addEventListener("click", (e) => {
    e.stopPropagation();
    $("audioMenu").classList.add("hidden");
    $("lensMenu").classList.toggle("hidden");
  });
  $("lensMenu").addEventListener("click", (e) => e.stopPropagation());
  $("lensMenu").querySelectorAll("[data-lens]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await patchCurrentMeeting({ lens: btn.dataset.lens });
      $("lensMenu").classList.add("hidden");
      toast(`Lente: ${LENS_SHORT_NAMES[btn.dataset.lens]}`, "info");
    });
  });
  $("chkLocalOnly").addEventListener("change", async (e) => {
    await patchCurrentMeeting({ local_only: e.target.checked });
    toast(e.target.checked ? "Reunião bloqueada para nuvem (100% Local)." : "Bloqueio local desativado.", "info");
  });

  // Gravar & Menu de Áudio
  $("btnToggleListen").addEventListener("click", () => {
    if (state.isListening) stopListening();
    else startListening();
  });

  $("btnAudioMenu").addEventListener("click", (e) => {
    e.stopPropagation();
    $("lensMenu").classList.add("hidden");
    $("audioMenu").classList.toggle("hidden");
  });
  $("audioMenu").addEventListener("click", (e) => e.stopPropagation());

  document.addEventListener("click", () => {
    $("audioMenu").classList.add("hidden");
    $("lensMenu").classList.add("hidden");
    $("minutesExportDropdown")?.classList.add("hidden");
    stopMicTest();
  });

  // Etapa 1 — Preparação Visual da Reunião
  $("prepMeetingTitle")?.addEventListener("change", () => {
    const val = ($("prepMeetingTitle").value || "").trim();
    if ($("meetingTitle")) $("meetingTitle").value = val;
    patchCurrentMeeting({ title: val });
  });
  $("prepLocalOnly")?.addEventListener("change", async (e) => {
    await patchCurrentMeeting({ local_only: e.target.checked });
    renderPrepView();
    toast(e.target.checked ? "Reunião bloqueada para nuvem (100% Local)." : "Bloqueio local desativado.", "info");
  });
  document.querySelectorAll("[data-prep-source]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.audioSource = btn.dataset.prepSource;
      document.querySelectorAll("[data-prep-source]").forEach((b) => b.classList.toggle("active", b === btn));
      $("audioMenu")?.querySelectorAll("[data-source]").forEach((b) => {
        b.classList.toggle("active", b.dataset.source === state.audioSource);
      });
      toast(`Fonte: ${btn.querySelector("strong")?.textContent || state.audioSource}`, "info");
    });
  });
  $("btnPrepTestMic")?.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleMicTest();
  });
  $("btnPrepStart")?.addEventListener("click", () => startListening());
  $("btnPrepDemo")?.addEventListener("click", loadDemoMeeting);
  $("btnPrepShowFull")?.addEventListener("click", () => {
    state.forceFullMeetingView = true;
    updateMeetingStage();
  });

  // Etapa 2 — Barra de Foco Ao Vivo
  $("btnLiveMark")?.addEventListener("click", async () => {
    if (!state.currentMeeting) return;
    await appendTranscriptSegment("★ Momento importante marcado durante a reunião", "Destaque", "marker");
    toast("Momento marcado na transcrição!", "success");
  });
  $("btnLiveEndAndMinutes")?.addEventListener("click", async () => {
    if (state.isListening) await stopListening();
    if ((state.currentMeeting?.transcript || []).length > 0) {
      await runFinalMinutes();
    } else {
      toast("Gravação encerrada. Nenhuma fala foi capturada ainda.", "info");
    }
  });

  // Menu unificado Exportar da Ata Final
  $("btnMinutesExportMenu")?.addEventListener("click", (e) => {
    e.stopPropagation();
    $("audioMenu").classList.add("hidden");
    $("lensMenu").classList.add("hidden");
    $("minutesExportDropdown")?.classList.toggle("hidden");
  });
  $("minutesExportDropdown")?.addEventListener("click", (e) => e.stopPropagation());

  $("audioMenu").querySelectorAll("[data-source]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.audioSource = btn.dataset.source;
      $("audioMenu").querySelectorAll("[data-source]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      document.querySelectorAll("[data-prep-source]").forEach((b) => {
        b.classList.toggle("active", b.dataset.prepSource === state.audioSource);
      });
      toast(`Fonte: ${btn.textContent}`, "info");
    });
  });

  $("btnDetectMics").addEventListener("click", detectMicrophones);
  $("btnTestMic").addEventListener("click", toggleMicTest);
  $("micDeviceSelect").addEventListener("change", (e) => { state.selectedMicId = e.target.value; });

  $("audioUploadInput").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    $("audioMenu").classList.add("hidden");
    if (file) handleAudioUpload(file);
    e.target.value = "";
  });

  $("transcriptFilter").addEventListener("input", (e) => {
    state.transcriptFilter = e.target.value;
    renderTranscript(state.currentMeeting?.transcript || []);
  });

  $("manualForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const txt = $("manualText").value.trim();
    if (!txt) return;
    $("manualText").value = "";
    await appendTranscriptSegment(txt, "Nota", "manual");
  });

  $("btnAnalyzeNow").addEventListener("click", () => runLiveAnalysis(false));
  $("btnGenerateMinutes").addEventListener("click", runFinalMinutes);

  $("tabLeftNotes").addEventListener("click", () => switchLeftTab("notes"));
  $("tabLeftTranscript").addEventListener("click", () => switchLeftTab("transcript"));
  $("tabLeftMinutes").addEventListener("click", () => switchLeftTab("minutes"));
  $("tabLeftDeliverables").addEventListener("click", () => switchLeftTab("deliverables"));
  $("tabLeftForMe")?.addEventListener("click", () => switchLeftTab("forme"));
  $("btnGenerateForMe")?.addEventListener("click", runGenerateForMe);

  // Fases 6–8: AURA Meet & A2A Free/Busy Cego
  $("btnOpenAuraMeet")?.addEventListener("click", openAuraMeetModal);
  $("btnCloseAuraMeet")?.addEventListener("click", () => $("auraMeetModal")?.classList.add("hidden"));
  $("btnStartMeetRoom")?.addEventListener("click", startMeetRoom);
  $("btnRefreshMeetRoom")?.addEventListener("click", async () => {
    if (!auraMeet.room?.code) return;
    const res = await api(`/api/meet/rooms/${encodeURIComponent(auraMeet.room.code)}`);
    renderMeetRoomState(res.room);
  });
  $("btnCloseMeetRoom")?.addEventListener("click", async () => {
    if (!auraMeet.room?.code) return;
    const res = await api(`/api/meet/rooms/${encodeURIComponent(auraMeet.room.code)}/close`, { method: "POST" });
    renderMeetRoomState(null);
    if (res.bundle) {
      const blob = new Blob([JSON.stringify(res.bundle, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `aura_meet_${res.room.code}.json`;
      a.click();
      URL.revokeObjectURL(url);
    }
    toast("Sala AURA Meet encerrada e MeetingBundle gerado!", "success");
  });
  $("btnExportBundle")?.addEventListener("click", downloadCurrentMeetingBundle);
  $("bundleImportInput")?.addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (f) importMeetingBundleFile(f);
  });

  $("btnOpenA2aModal")?.addEventListener("click", openA2aModal);
  $("btnCloseA2a")?.addEventListener("click", () => $("a2aModal")?.classList.add("hidden"));
  $("btnCopyMyFreeBusy")?.addEventListener("click", copyMyFreeBusy);
  $("btnRunA2aNegotiate")?.addEventListener("click", runA2aNegotiate);

  $("docAttachInput").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (file) handleAttachDocument(file);
    e.target.value = "";
  });

  document.querySelectorAll("[data-deliv]").forEach((btn) => {
    btn.addEventListener("click", () => runDeliverable(btn.dataset.deliv));
  });

  $("tabRightRadar").addEventListener("click", () => switchRightTab("radar"));
  $("tabRightChat").addEventListener("click", () => switchRightTab("chat"));

  $("chatForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = $("chatInput").value.trim();
    if (!q) return;
    $("chatInput").value = "";
    await sendChatQuestion(q);
  });

  // Barra da Ata Final
  $("btnEditMinutes").addEventListener("click", openMinutesEditor);
  $("btnCancelEditMinutes").addEventListener("click", closeMinutesEditor);
  $("btnSaveEditMinutes").addEventListener("click", saveEditedMinutes);
  $("btnOpenReprocess").addEventListener("click", openReprocessModal);
  $("btnCloseReprocess").addEventListener("click", () => $("reprocessModal").classList.add("hidden"));
  $("btnCancelReprocess").addEventListener("click", () => $("reprocessModal").classList.add("hidden"));
  $("btnConfirmReprocess").addEventListener("click", runReprocess);

  $("btnCopyMinutes").addEventListener("click", async () => {
    $("minutesExportDropdown")?.classList.add("hidden");
    const md = state.currentMeeting?.final_minutes?.markdown;
    if (!md) return;
    await navigator.clipboard.writeText(md);
    toast("Ata copiada.", "success");
  });
  $("btnExportMinutes").addEventListener("click", () => {
    $("minutesExportDropdown")?.classList.add("hidden");
    exportMinutes();
  });
  $("btnPrintPdf").addEventListener("click", () => {
    $("minutesExportDropdown")?.classList.add("hidden");
    switchLeftTab("minutes");
    closeMinutesEditor();
    setTimeout(() => window.print(), 100);
  });

  // Modais Minha AURA (Preferências) & Celular
  $("btnOpenSettings").addEventListener("click", openSettingsModal);
  $("btnCloseSettings").addEventListener("click", () => $("settingsModal").classList.add("hidden"));
  $("btnCancelSettings").addEventListener("click", () => $("settingsModal").classList.add("hidden"));
  $("btnSaveSettings").addEventListener("click", () => saveSettingsModal(true));
  $("btnTestConnection").addEventListener("click", testConnection);
  $("btnFetchModels").addEventListener("click", fetchModels);

  document.querySelectorAll("#prefTabs .pref-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchPrefTab(btn.dataset.prefTab));
  });
  document.querySelectorAll(".btn-test-prov").forEach((btn) => {
    btn.addEventListener("click", () => testSingleProvider(btn.dataset.testProvider, btn));
  });
  for (const id of ["prefSlotStt", "prefSlotFast", "prefSlotDeep", "prefSlotTts"]) {
    $(id)?.addEventListener("change", () => {
      prefActivePreset = "custom";
      document.querySelectorAll("#prefPresetGrid .preset-card").forEach((c) => c.classList.remove("active"));
    });
  }
  $("prefTtsSpeed")?.addEventListener("input", () => {
    const v = parseFloat($("prefTtsSpeed").value || "1.0");
    if ($("prefTtsSpeedLabel")) $("prefTtsSpeedLabel").textContent = `${v.toFixed(2).replace(/0$/, "")}x`;
  });
  $("btnTestTtsVoice")?.addEventListener("click", testTtsVoiceFromModal);
  $("btnRecordVoiceprint")?.addEventListener("click", toggleVoiceprintRecording);

  // Delegação global para timestamps clicáveis [MM:SS] na Ata, RACI e Notas
  document.addEventListener("click", (e) => {
    const tsBtn = e.target.closest?.(".ts-jump-btn");
    if (tsBtn && tsBtn.dataset.jumpTs) {
      e.preventDefault();
      jumpToTranscriptTimestamp(tsBtn.dataset.jumpTs);
    }
  });
  $("btnAddLens")?.addEventListener("click", () => {
    collectLensesFromDom();
    prefDraftLenses.push({
      id: "",
      label: "Nova Lente",
      description: "",
      guidance: "LENTE ATIVA: descreva aqui o que a IA deve priorizar nesta reunião.",
      is_default: false,
    });
    renderLensesEditor();
  });
  $("btnResetLenses")?.addEventListener("click", async () => {
    if (!confirm("Restaurar as 5 lentes padrão do Grupo CPA?")) return;
    const updated = await api("/api/preferences/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ section: "lenses" }),
    });
    state.preferences = updated;
    populatePreferencesFields(updated);
    syncDynamicLensDropdowns(updated.lenses);
    toast("Lentes restauradas ao padrão.", "info");
  });
  $("btnResetAllPrefs")?.addEventListener("click", async () => {
    if (!confirm("Restaurar preferências padrão? (Suas chaves de API salvas serão mantidas.)")) return;
    const updated = await api("/api/preferences/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ section: "all" }),
    });
    state.preferences = updated;
    populatePreferencesFields(updated);
    await loadAppConfig();
    toast("Preferências restauradas (chaves preservadas).", "info");
  });

  $("btnOpenMobile").addEventListener("click", openMobileModal);
  $("btnCloseMobile").addEventListener("click", () => $("mobileModal").classList.add("hidden"));
  $("btnRotateMobileQr")?.addEventListener("click", async () => {
    try {
      const info = await api("/api/network/mobile/rotate", { method: "POST" });
      $("mobileQrContainer").innerHTML = info.qr_svg || "<p>QR indisponível</p>";
      $("mobileUrlText").textContent = info.url;
      toast("Novo QR Code gerado (token anterior revogado).", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // Navegação & Agenda
  $("navMeetings").addEventListener("click", () => switchMainView("meetings"));
  $("navAgenda").addEventListener("click", () => {
    requestBrowserNotificationsIfNeeded();
    switchMainView("agenda");
  });
  $("navSharePoint").addEventListener("click", () => switchMainView("sharepoint"));
  document.querySelectorAll("[data-mob-view]").forEach((btn) => {
    btn.addEventListener("click", () => switchMainView(btn.dataset.mobView));
  });

  // Ponte Rápida → Ctrl+V (Texto e Imagem)
  $("clipTextForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const txt = $("clipTextInput").value.trim();
    if (!txt) return;
    $("clipTextInput").value = "";
    sendClipText(txt);
  });
  $("clipImageInput").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (file) sendClipImage(file);
    e.target.value = "";
  });

  // Cofres Corporativos (Dropdown, Desbloquear, Gerenciar, Mover, Auditoria AES-256)
  $("btnVaultPicker")?.addEventListener("click", (e) => {
    e.stopPropagation();
    $("vaultDropdown")?.classList.toggle("hidden");
  });
  document.addEventListener("click", (e) => {
    const dd = $("vaultDropdown");
    if (dd && !dd.classList.contains("hidden") && !e.target.closest(".vault-anchor")) {
      dd.classList.add("hidden");
    }
  });
  $("btnLockCurrentVault")?.addEventListener("click", lockCurrentVault);
  $("btnOpenVaultManager")?.addEventListener("click", () => {
    $("vaultDropdown")?.classList.add("hidden");
    openVaultManagerModal();
  });
  $("btnCloseVaultManager")?.addEventListener("click", () => $("vaultManagerModal")?.classList.add("hidden"));
  $("newVaultEncrypted")?.addEventListener("change", (e) => {
    $("newVaultPwdWrap")?.classList.toggle("hidden", !e.target.checked);
  });
  $("btnCreateVault")?.addEventListener("click", async () => {
    const name = ($("newVaultName")?.value || "").trim();
    const default_lens = $("newVaultLens")?.value || "solucoes_digitais";
    const encrypted = Boolean($("newVaultEncrypted")?.checked);
    const password = ($("newVaultPassword")?.value || "").trim();
    if (!name) {
      toast("Informe o nome do cofre.", "error");
      return;
    }
    try {
      const created = await api("/api/vaults", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, default_lens, encrypted, password }),
      });
      await refreshVaults();
      renderVaultManagerList();
      $("newVaultName").value = "";
      $("newVaultPassword").value = "";
      $("newVaultEncrypted").checked = false;
      $("newVaultPwdWrap").classList.add("hidden");
      toast(`Cofre "${created.name}" criado${created.encrypted ? " com AES-256-GCM" : ""}!`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnCloseVaultUnlock")?.addEventListener("click", () => $("vaultUnlockModal")?.classList.add("hidden"));
  $("btnCancelVaultUnlock")?.addEventListener("click", () => $("vaultUnlockModal")?.classList.add("hidden"));
  $("vaultUnlockForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const vid = state.pendingUnlockVaultId;
    const pwd = ($("vaultUnlockPassword")?.value || "").trim();
    if (!vid || !pwd) return;
    try {
      await api(`/api/vaults/${vid}/unlock`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: pwd }),
      });
      $("vaultUnlockModal").classList.add("hidden");
      await refreshVaults();
      await selectVault(vid);
    } catch (err) {
      $("vaultUnlockError").textContent = err.message || "Senha incorreta.";
      $("vaultUnlockError").classList.remove("hidden");
    }
  });

  $("moveMeetingVaultSelect")?.addEventListener("change", async (e) => {
    const targetVid = e.target.value;
    if (!state.currentMeeting || !targetVid) return;
    try {
      await patchCurrentMeeting({ vault_id: targetVid });
      state.activeVaultId = targetVid;
      await refreshVaults();
      await refreshMeetingsList();
      const targetV = state.vaults.find((v) => v.id === targetVid);
      toast(`Reunião movida para "${targetV?.name || targetVid}"${targetV?.encrypted ? " e criptografada em AES-256-GCM" : ""}.`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnInspectEncryption")?.addEventListener("click", inspectCurrentMeetingEncryption);
  $("btnCloseDiskAudit")?.addEventListener("click", () => $("diskAuditModal")?.classList.add("hidden"));

  // Navegação AURA Home & ações rápidas
  $("navAura")?.addEventListener("click", () => switchMainView("aura"));
  $("btnAuraHeaderVoice")?.addEventListener("click", openVoiceLiveModal);
  $("btnAuraHeroOrb")?.addEventListener("click", openVoiceLiveModal);
  $("qaVoiceLive")?.addEventListener("click", openVoiceLiveModal);
  $("btnToggleWakeWord")?.addEventListener("click", toggleWakeWordMode);
  $("btnAuraHomeVoice")?.addEventListener("click", openVoiceLiveModal);
  $("qaNewMeeting")?.addEventListener("click", () => createNewMeeting());
  $("qaPlanDay")?.addEventListener("click", () =>
    sendAuraHomeMessage("Organiza o meu dia de forma visual e direta com base na minha agenda e reuniões pendentes.")
  );
  $("btnAuraClearChat")?.addEventListener("click", async () => {
    await api(`/api/aura/clear?vault_id=${encodeURIComponent(state.activeVaultId || "geral")}`, { method: "POST" });
    await refreshAuraHome();
    toast("Conversa da AURA limpa.", "info");
  });
  $("auraHomeForm")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const inp = $("auraHomeInput");
    const txt = (inp?.value || "").trim();
    if (!txt) return;
    inp.value = "";
    sendAuraHomeMessage(txt);
  });
  $("auraFileInput")?.addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (file) uploadFileToAuraHome(file);
    e.target.value = "";
  });
  $("auraCameraInput")?.addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (file) uploadFileToAuraHome(file);
    e.target.value = "";
  });

  // Painel discreto de consumo de API + Backup .zip seguro (dentro de Configurações)
  $("cfgUsageDetails")?.addEventListener("toggle", (e) => {
    if (e.target.open) refreshApiUsagePanel();
  });
  // Integração Trello (em Minha AURA -> Avançado)
  const loadTrelloListsForBoard = async (boardId, selectedListId = "") => {
    const sel = $("cfgTrelloList");
    if (!sel) return;
    if (!boardId) {
      sel.innerHTML = `<option value="">Selecione um quadro primeiro…</option>`;
      return;
    }
    sel.innerHTML = `<option value="">Carregando listas…</option>`;
    try {
      const lists = await api(`/api/trello/boards/${encodeURIComponent(boardId)}/lists`);
      sel.innerHTML =
        `<option value="">Escolha a lista padrão…</option>` +
        lists.map((l) => `<option value="${escapeHtml(l.id)}" ${l.id === selectedListId ? "selected" : ""}>${escapeHtml(l.name)}</option>`).join("");
    } catch (err) {
      sel.innerHTML = `<option value="">Erro ao carregar listas</option>`;
      toast(err.message, "error");
    }
  };

  const connectAndLoadTrelloBoards = async (saveKeysFirst = true) => {
    const statusEl = $("trelloConnStatus");
    if (statusEl) statusEl.textContent = "Conectando…";
    try {
      if (saveKeysFirst) {
        const k = ($("cfgTrelloKey")?.value || "").trim();
        const t = ($("cfgTrelloToken")?.value || "").trim();
        const body = {};
        if (k) body.trello_api_key = k;
        if (t) body.trello_token = t;
        if (Object.keys(body).length) {
          await api("/api/config", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          });
          await loadAppConfig();
        }
      }
      const res = await api("/api/trello/test", { method: "POST" });
      if (statusEl) statusEl.textContent = `Conectado: ${res.member} (${res.boards.length} quadros)`;
      const bSel = $("cfgTrelloBoard");
      const curBoard = state.config?.trello_board_id || "";
      if (bSel) {
        bSel.innerHTML =
          `<option value="">Selecione o quadro padrão…</option>` +
          res.boards.map((b) => `<option value="${escapeHtml(b.id)}" ${b.id === curBoard ? "selected" : ""}>${escapeHtml(b.name)}</option>`).join("");
        if (curBoard) await loadTrelloListsForBoard(curBoard, state.config?.trello_default_list_id || "");
      }
      if (saveKeysFirst) toast(`Trello conectado (${res.member})!`, "success");
    } catch (err) {
      if (statusEl) statusEl.textContent = "Não conectado";
      if (saveKeysFirst) toast(err.message, "error");
    }
  };

  $("cfgTrelloDetails")?.addEventListener("toggle", async (e) => {
    if (!e.target.open) return;
    await loadAppConfig();
    if ($("trelloKeyStatus")) {
      $("trelloKeyStatus").textContent = state.config?.trello_api_key_masked ? `(salva: ${state.config.trello_api_key_masked})` : "";
    }
    if ($("trelloTokenStatus")) {
      $("trelloTokenStatus").textContent = state.config?.trello_token_masked ? `(salvo: ${state.config.trello_token_masked})` : "";
    }
    if (state.config?.has_trello) {
      connectAndLoadTrelloBoards(false);
    }
  });
  $("btnTrelloConnect")?.addEventListener("click", () => connectAndLoadTrelloBoards(true));
  $("cfgTrelloBoard")?.addEventListener("change", (e) => loadTrelloListsForBoard(e.target.value));
  $("btnTrelloSaveBoard")?.addEventListener("click", async () => {
    const boardId = $("cfgTrelloBoard")?.value || "";
    const listId = $("cfgTrelloList")?.value || "";
    try {
      await api("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ trello_board_id: boardId, trello_default_list_id: listId }),
      });
      await loadAppConfig();
      toast("Quadro e lista padrão do Trello salvos!", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnExportBackup")?.addEventListener("click", () => {
    window.location.href = "/api/backup/export";
    toast("Baixando backup seguro (.zip sem chaves de API)…", "success");
  });
  $("backupImportInput")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!confirm(`Restaurar backup "${file.name}"? Os arquivos existentes com o mesmo ID serão atualizados.`)) return;
    const fd = new FormData();
    fd.append("file", file);
    try {
      const res = await api("/api/backup/import", { method: "POST", body: fd });
      await Promise.all([refreshVaults(), refreshMeetingsList(), refreshAgenda(), refreshAuraHome()]);
      toast(`Backup restaurado (${res.restored_files} arquivos)! Cofres criptografados trancados por segurança.`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // Radar de Pendências & Cérebro CPA
  $("qaOpenRadar")?.addEventListener("click", openRadarModal);
  $("btnCloseRadar")?.addEventListener("click", () => $("radarModal")?.classList.add("hidden"));
  document.querySelectorAll("[data-rf]").forEach((btn) => {
    btn.addEventListener("click", () => {
      radarState.filter = btn.dataset.rf;
      document.querySelectorAll("[data-rf]").forEach((b) => b.classList.toggle("active", b.dataset.rf === radarState.filter));
      renderRadarModal();
    });
  });
  $("radarOwnerFilter")?.addEventListener("change", (e) => {
    radarState.owner = e.target.value;
    renderRadarModal();
  });

  $("qaOpenKnowledge")?.addEventListener("click", openKnowledgeModal);
  $("btnCloseKnowledge")?.addEventListener("click", () => $("knowledgeModal")?.classList.add("hidden"));
  $("btnKbAddFolder")?.addEventListener("click", async () => {
    const manualPath = prompt("Digite o caminho da pasta de manuais (ex.: W:\\TEC\\05_Manuais Tecnicos) ou deixe vazio para abrir o seletor do Windows:");
    if (manualPath === null) return;
    try {
      const res = await api("/api/knowledge/folders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ folder: manualPath.trim(), pick: !manualPath.trim() }),
      });
      if (!res.cancelled) {
        toast(`Pasta conectada! Indexando manuais em segundo plano…`, "success");
        await refreshKnowledgeDocs();
      }
    } catch (err) {
      toast(err.message, "error");
    }
  });
  $("btnKbSyncNow")?.addEventListener("click", async () => {
    try {
      await api("/api/knowledge/sync", { method: "POST" });
      toast("Reindexação iniciada em segundo plano!", "info");
      await refreshKnowledgeDocs();
    } catch (err) {
      toast(err.message, "error");
    }
  });
  $("btnShareMinutesWa")?.addEventListener("click", () => {
    $("minutesExportDropdown")?.classList.add("hidden");
    const m = state.currentMeeting;
    const md = (m?.final_minutes?.markdown || "").trim();
    if (!md) {
      toast("Gere a Ata Final primeiro.", "info");
      return;
    }
    const cleanText = md.replace(/[#*`]/g, "").slice(0, 1800);
    const msg = `*${m.title || "Ata de Reunião — Grupo CPA"}*\n\n${cleanText}`;
    window.open(`https://wa.me/?text=${encodeURIComponent(msg)}`, "_blank", "noopener");
  });
  $("kbAskForm")?.addEventListener("submit", (e) => {
    e.preventDefault();
    askKnowledgeSubmit($("kbAskInput")?.value || "");
  });
  $("kbUploadInput")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    toast(`Indexando "${file.name}" no Cérebro CPA…`, "info");
    const fd = new FormData();
    fd.append("file", file);
    try {
      await api("/api/knowledge/upload", { method: "POST", body: fd });
      await Promise.all([refreshKnowledgeDocs(), refreshAuraHome()]);
      toast(`"${file.name}" pronto para consulta com citação!`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // Assistente de Voz ao Vivo (Gemini 3.8 Live)
  $("btnOpenVoiceLive")?.addEventListener("click", openVoiceLiveModal);
  $("btnMobileVoiceLive")?.addEventListener("click", openVoiceLiveModal);
  $("btnCloseVoiceLive")?.addEventListener("click", () => stopVoiceLiveSession(true));
  $("btnVoiceHangup")?.addEventListener("click", () => stopVoiceLiveSession(false));
  $("btnVoiceMute")?.addEventListener("click", () => {
    voiceLive.muted = !voiceLive.muted;
    updateVoiceButtons();
    setVoiceOrbState(voiceLive.muted ? "idle" : "listening", voiceLive.muted ? "Microfone mutado" : "Ouvindo você…");
  });
  $("btnVoicePrimaryAction")?.addEventListener("click", () => {
    if (!voiceLive.connected) {
      startVoiceLiveSession();
      return;
    }
    if (voiceLive.vadMode === "manual" && voiceLive.ws && voiceLive.ws.readyState === WebSocket.OPEN) {
      if (!voiceLive.manualTalking) {
        stopAuraAudioPlayback();
        voiceLive.manualTalking = true;
        voiceLive.ws.send(JSON.stringify({ type: "activity_start" }));
        setVoiceOrbState("listening", "Ouvindo você… fale com calma e toque abaixo para enviar");
      } else {
        voiceLive.manualTalking = false;
        voiceLive.ws.send(JSON.stringify({ type: "activity_end" }));
        setVoiceOrbState("idle", "AURA pensando e respondendo…");
      }
      updateVoiceButtons();
    }
  });
  document.querySelectorAll("[data-vmode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextMode = btn.dataset.vmode;
      if (nextMode === voiceLive.vadMode) return;
      voiceLive.vadMode = nextMode;
      document.querySelectorAll("[data-vmode]").forEach((b) => b.classList.toggle("active", b.dataset.vmode === nextMode));
      if (voiceLive.connected) {
        startVoiceLiveSession();
      } else {
        updateVoiceButtons();
      }
    });
  });

  // PWA Install & Logout
  $("qaOpenTranslate")?.addEventListener("click", openTranslateLiveModal);
  $("btnCloseTranslateLive")?.addEventListener("click", () => stopTranslateLiveSession(true));
  $("translateLiveModal")?.addEventListener("click", (e) => {
    if (e.target === $("translateLiveModal")) stopTranslateLiveSession(true);
  });
  $("btnTrToggle")?.addEventListener("click", () => {
    if (translateLive.connected) {
      stopTranslateLiveSession(false);
    } else {
      startTranslateLiveSession();
    }
  });
  $("trSpeakAudio")?.addEventListener("change", (e) => {
    translateLive.speakAudio = Boolean(e.target.checked);
    if (!translateLive.speakAudio) stopTranslateAudioPlayback();
  });
  document.querySelectorAll("[data-trmode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      translateLive.mode = btn.dataset.trmode || "direct";
      updateTranslateModeUi();
      if (translateLive.connected) startTranslateLiveSession();
    });
  });
  $("trTargetLang")?.addEventListener("change", () => {
    if (translateLive.connected) startTranslateLiveSession();
  });
  $("trAudioSource")?.addEventListener("change", () => {
    if (translateLive.connected) startTranslateLiveSession();
  });
  $("btnTrClear")?.addEventListener("click", () => {
    translateLive.entries = [];
    translateLive.currentEntryEl = null;
    const feed = $("trSubtitleFeed");
    if (feed) {
      feed.innerHTML = `<div class="tr-empty">Legendas limpas. Clique em Iniciar tradução para continuar.</div>`;
    }
  });
  $("btnTrCopy")?.addEventListener("click", async () => {
    const lines = translateLive.entries
      .map((x) => {
        const parts = [];
        if (x.orig.trim()) parts.push(`Original: ${x.orig.trim()}`);
        if (x.trans.trim()) parts.push(`Tradução: ${x.trans.trim()}`);
        return parts.join("\n");
      })
      .filter(Boolean);
    if (!lines.length) {
      toast("Ainda não há legendas para copiar.", "info");
      return;
    }
    try {
      await navigator.clipboard.writeText(lines.join("\n\n"));
      toast("Legendas copiadas para a área de transferência!", "success");
    } catch (_) {
      toast("Não foi possível copiar automaticamente.", "error");
    }
  });
  $("btnInstallPwa")?.addEventListener("click", async () => {
    if (!state.deferredInstallPrompt) return;
    state.deferredInstallPrompt.prompt();
    await state.deferredInstallPrompt.userChoice.catch(() => {});
    state.deferredInstallPrompt = null;
    $("btnInstallPwa")?.classList.add("hidden");
  });
  $("btnLogout")?.addEventListener("click", async () => {
    try {
      await api("/api/auth/logout", { method: "POST" });
      state.booted = false;
      $("btnLogout")?.classList.add("hidden");
      showLoginOverlay();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // SharePoint Hub
  $("btnSpPickFolder").addEventListener("click", pickSharePointFolder);
  $("btnSpRefresh").addEventListener("click", async () => {
    try {
      const info = await api("/api/sharepoint/run-flow", { method: "POST" });
      state.sharepoint = info;
      await Promise.all([refreshMeetingsList(), refreshSharePoint(true)]);
      if (info.processed_now > 0) {
        toast(`${info.processed_now} arquivo(s) processado(s) pelo Fluxo Automático!`, "success");
      } else {
        toast("SharePoint atualizado.", "info");
      }
    } catch (err) {
      toast(err.message, "error");
    }
  });
  $("btnSpOpenExplorer").addEventListener("click", () => openSharePointPath(""));
  $("chkSpAutoFlow").addEventListener("change", async (e) => {
    await api("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sharepoint_auto_flow: e.target.checked }),
    });
    toast(e.target.checked ? "Fluxo Automático ligado (roteia arquivos sozinho)." : "Fluxo Automático pausado.", "info");
  });
  $("chkSpAutoSave").addEventListener("change", async (e) => {
    await api("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sharepoint_auto_save: e.target.checked }),
    });
    toast(e.target.checked ? "Auto-salvamento no SharePoint ativado." : "Auto-salvamento desativado.", "info");
  });
  $("reminderChip").addEventListener("click", () => switchMainView("agenda"));
  $("btnNewAgendaItem").addEventListener("click", () => openAgendaModal());

  // Comandos naturais por voz e texto (Chat, Agenda e atalho Alt+A)
  $("btnVoiceChat").addEventListener("click", () => toggleVoiceCommand("chat"));
  $("btnVoiceAgenda").addEventListener("click", () => toggleVoiceCommand("agenda"));
  $("agendaCommandForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const txt = $("agendaCommandInput").value.trim();
    if (!txt) return;
    $("agendaCommandInput").value = "";
    sendAgendaNaturalCommand(txt);
  });
  document.addEventListener("keydown", (e) => {
    if (e.altKey && e.key.toLowerCase() === "a") {
      e.preventDefault();
      toggleVoiceCommand(state.activeView === "agenda" ? "agenda" : "chat");
    }
  });
  $("btnCloseAgendaModal").addEventListener("click", () => $("agendaModal").classList.add("hidden"));
  $("btnCancelAgendaModal").addEventListener("click", () => $("agendaModal").classList.add("hidden"));
  $("btnSaveAgendaItem").addEventListener("click", saveAgendaModal);

  $("calPrev").addEventListener("click", () => {
    state.calCursor = new Date(state.calCursor.getFullYear(), state.calCursor.getMonth() - 1, 1);
    renderCalendar();
  });
  $("calNext").addEventListener("click", () => {
    state.calCursor = new Date(state.calCursor.getFullYear(), state.calCursor.getMonth() + 1, 1);
    renderCalendar();
  });

  document.querySelectorAll(".agenda-filter").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.agendaFilter = btn.dataset.af;
      state.selectedDate = null;
      document.querySelectorAll(".agenda-filter").forEach((f) => f.classList.remove("active"));
      btn.classList.add("active");
      renderCalendar();
      renderAgendaList();
    });
  });
}

init();
