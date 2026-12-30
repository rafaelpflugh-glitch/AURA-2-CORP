/* AURA secretária — combinados da reunião, POPs, rotina do dia, memória e modo de pensar junto.
   Usa os utilitários globais de app.js ($, api, toast, state, escapeHtml, renderMarkdown). */

function postJson(path, body = {}, method = "POST") {
  return api(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

function openModal(id) { $(id)?.classList.remove("hidden"); }
function closeModal(id) { $(id)?.classList.add("hidden"); }

document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-close-modal]");
  if (btn) closeModal(btn.dataset.closeModal);
});

async function copyText(text, okMsg = "Copiado.") {
  try {
    await navigator.clipboard.writeText(text);
    toast(okMsg, "success");
  } catch (_) {
    toast("Não consegui copiar. Selecione o texto e use Ctrl+C.", "error");
  }
}

// ─── Combinados da reunião ───────────────────────────────────────────────────

const closing = { meetingId: null, data: null };

async function openClosing(redo = false) {
  const meetingId = state.currentMeeting?.id;
  if (!meetingId) return;
  closing.meetingId = meetingId;
  closing.data = null;
  openModal("closingModal");
  $("closingFoot").classList.add("hidden");
  $("closingBody").innerHTML = `<div class="empty"><div class="empty-title">Lendo a reunião…</div>Separando decisões, tarefas e datas.</div>`;
  try {
    const data = await api(`/api/meetings/${meetingId}/closing${redo ? "?redo=true" : ""}`, { method: "POST" });
    if (closing.meetingId !== meetingId) return;
    closing.data = data;
    renderClosing();
  } catch (err) {
    $("closingBody").innerHTML = `<div class="empty"><div class="empty-title">Não deu para ler os combinados</div>${escapeHtml(err.message)}<br><br><button type="button" class="btn btn-subtle" id="btnClosingRetry">Tentar de novo</button></div>`;
    $("btnClosingRetry").addEventListener("click", () => openClosing(redo));
  }
}

function closingTaskRow(t, i) {
  return `
    <div class="closing-row ${t.include ? "" : "off"}" data-kind="tasks" data-i="${i}">
      <input type="checkbox" data-f="include" ${t.include ? "checked" : ""} aria-label="Manter esta tarefa" />
      <div class="closing-main">
        <input type="text" class="closing-text" data-f="task" value="${escapeHtml(t.task)}" aria-label="Tarefa" />
        <div class="closing-meta">
          <input type="text" data-f="owner" value="${escapeHtml(t.owner)}" aria-label="Responsável" />
          <input type="date" data-f="date" value="${escapeHtml(t.date)}" aria-label="Prazo" />
          <input type="time" data-f="time" value="${escapeHtml(t.time)}" aria-label="Horário" />
          <label class="closing-agenda"><input type="checkbox" data-f="to_agenda" ${t.to_agenda ? "checked" : ""} ${t.date ? "" : "disabled"} /> Minha agenda</label>
        </div>
        ${t.deadline_text && !t.date ? `<div class="closing-hint warn">Prazo falado: “${escapeHtml(t.deadline_text)}”. Escolha a data.</div>` : ""}
        ${t.evidence ? `<div class="closing-hint">“${escapeHtml(t.evidence)}”</div>` : ""}
      </div>
    </div>`;
}

function closingEventRow(e, i) {
  return `
    <div class="closing-row ${e.include ? "" : "off"}" data-kind="events" data-i="${i}">
      <input type="checkbox" data-f="include" ${e.include ? "checked" : ""} aria-label="Agendar este encontro" />
      <div class="closing-main">
        <input type="text" class="closing-text" data-f="title" value="${escapeHtml(e.title)}" aria-label="Encontro" />
        <div class="closing-meta">
          <input type="text" data-f="participants" value="${escapeHtml(e.participants)}" placeholder="Com quem" aria-label="Participantes" />
          <input type="date" data-f="date" value="${escapeHtml(e.date)}" aria-label="Data" />
          <input type="time" data-f="time" value="${escapeHtml(e.time)}" aria-label="Horário" />
        </div>
        ${e.when_text && !e.date ? `<div class="closing-hint warn">Falado: “${escapeHtml(e.when_text)}”. Escolha a data.</div>` : ""}
      </div>
    </div>`;
}

function closingDecisionRow(d, i) {
  const opts = [["aprovada", "Aprovada"], ["pendente", "Pendente"], ["revisitar", "Rever depois"]]
    .map(([v, l]) => `<option value="${v}" ${d.status === v ? "selected" : ""}>${l}</option>`).join("");
  return `
    <div class="closing-row ${d.include ? "" : "off"}" data-kind="decisions" data-i="${i}">
      <input type="checkbox" data-f="include" ${d.include ? "checked" : ""} aria-label="Manter esta decisão" />
      <div class="closing-main closing-inline">
        <input type="text" class="closing-text" data-f="title" value="${escapeHtml(d.title)}" aria-label="Decisão" />
        <select data-f="status" aria-label="Situação">${opts}</select>
      </div>
    </div>`;
}

function renderClosing() {
  const d = closing.data;
  const section = (title, rows, empty) =>
    `<section class="closing-section"><h4>${title}</h4>${rows.length ? rows.join("") : `<p class="closing-empty">${empty}</p>`}</section>`;
  $("closingBody").innerHTML =
    (d.source === "live_analysis"
      ? `<div class="closing-hint warn">A IA não respondeu agora. Esta lista veio da análise feita durante a gravação e pode não ter o final da reunião.</div>`
      : "") +
    section("Tarefas", d.tasks.map(closingTaskRow), "Nenhuma tarefa foi combinada.") +
    `<button type="button" class="btn-link closing-add" id="btnClosingAdd">+ Adicionar tarefa</button>` +
    section("Próximos encontros", d.events.map(closingEventRow), "Nenhum encontro foi marcado.") +
    section("Decisões", d.decisions.map(closingDecisionRow), "Nenhuma decisão registrada.");
  $("closingFoot").classList.remove("hidden");
  $("btnClosingConfirm").disabled = false;
  $("btnClosingAdd").addEventListener("click", () => {
    d.tasks.push({ task: "", owner: "A definir", date: "", time: "", deadline_text: "", evidence: "", priority: "media", to_agenda: false, include: true });
    renderClosing();
    $("closingBody").querySelector(`[data-kind="tasks"][data-i="${d.tasks.length - 1}"] .closing-text`)?.focus();
  });
}

function onClosingChange(e) {
  const row = e.target.closest(".closing-row");
  const field = e.target.dataset.f;
  if (!row || !field || !closing.data) return;
  const item = closing.data[row.dataset.kind][Number(row.dataset.i)];
  item[field] = e.target.type === "checkbox" ? e.target.checked : e.target.value;
  if (field === "include") row.classList.toggle("off", !item.include);
  if (field === "date" && row.dataset.kind === "tasks") {
    const box = row.querySelector('[data-f="to_agenda"]');
    box.disabled = !item.date;
    if (!item.date) { box.checked = false; item.to_agenda = false; }
  }
}

async function confirmClosing() {
  const btn = $("btnClosingConfirm");
  btn.disabled = true;
  try {
    const res = await postJson(`/api/meetings/${closing.meetingId}/closing/confirm`, closing.data);
    if (state.currentMeeting?.id === closing.meetingId) {
      state.currentMeeting.closing = res.closing;
      state.currentMeeting.final_minutes = res.final_minutes;
      renderMinutes(res.final_minutes);
    }
    renderClosingDone(res);
    await Promise.all([refreshAgenda(), refreshAuraHome()]);
  } catch (err) {
    toast(err.message, "error");
    btn.disabled = false;
  }
}

function renderClosingDone(res) {
  $("closingFoot").classList.add("hidden");
  const n = res.closing.tasks.length;
  const parts = [`${n} ${n === 1 ? "tarefa" : "tarefas"} no Radar`, `${res.agenda_count} na sua agenda`];
  $("closingBody").innerHTML = `
    <div class="closing-done"><strong>Combinados salvos.</strong> ${parts.join(" · ")}.</div>
    ${res.messages.length ? `<section class="closing-section"><h4>Avisar quem ficou com tarefa</h4>
      ${res.messages.map((m, i) => `
        <div class="closing-msg">
          <textarea rows="${Math.min(8, m.count + 4)}" data-msg="${i}" aria-label="Mensagem para ${escapeHtml(m.owner)}">${escapeHtml(m.text)}</textarea>
          <div class="closing-msg-actions">
            <button type="button" class="btn btn-subtle" data-copy-msg="${i}">Copiar</button>
            <button type="button" class="btn btn-primary" data-send-msg="${i}">Abrir no WhatsApp</button>
          </div>
        </div>`).join("")}
    </section>` : ""}
    <div class="closing-end"><button type="button" class="btn btn-subtle" data-close-modal="closingModal">Fechar</button></div>`;
  const textOf = (i) => $("closingBody").querySelector(`[data-msg="${i}"]`).value;
  $("closingBody").querySelectorAll("[data-copy-msg]").forEach((b) =>
    b.addEventListener("click", () => copyText(textOf(b.dataset.copyMsg), "Mensagem copiada.")));
  $("closingBody").querySelectorAll("[data-send-msg]").forEach((b) =>
    b.addEventListener("click", () => window.open(`https://wa.me/?text=${encodeURIComponent(textOf(b.dataset.sendMsg))}`, "_blank", "noopener")));
}

$("btnOpenClosing").addEventListener("click", () => openClosing());
$("btnClosingRedo").addEventListener("click", () => openClosing(true));
$("btnClosingConfirm").addEventListener("click", confirmClosing);
$("closingBody").addEventListener("input", onClosingChange);
