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

// ─── Ditado em um campo de texto (o texto fica no campo; a pessoa decide quando enviar) ──

const dictation = { rec: null, btn: null };

function stopDictation() {
  const rec = dictation.rec;
  dictation.rec = null;
  dictation.btn?.classList.remove("listening");
  if (dictation.btn) dictation.btn.querySelector("span").textContent = "Falar";
  dictation.btn = null;
  try { rec?.stop(); } catch (_) {}
  if (rec) resumeWakeWordIfArmed();
}

function toggleDictation(field, btn) {
  if (dictation.rec) return stopDictation();
  const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Rec) return toast("Este navegador não tem ditado. Use o Chrome ou o Edge, ou escreva.", "error");
  pauseWakeWordTemporarily();
  dictation.btn = btn;
  btn.classList.add("listening");
  btn.querySelector("span").textContent = "Parar";

  const listen = () => {
    const base = field.value.trim();
    const rec = new Rec();
    rec.lang = "pt-BR";
    rec.continuous = true;
    rec.interimResults = true;
    rec.onresult = (ev) => {
      const said = Array.from(ev.results).map((r) => r[0].transcript.trim()).join(" ");
      field.value = `${base} ${said}`.trim();
      field.scrollTop = field.scrollHeight;
    };
    rec.onerror = (ev) => {
      if (ev.error === "no-speech" || ev.error === "aborted") return;
      toast(ev.error === "not-allowed" ? "Permita o microfone no navegador." : "O ditado parou. O que você já falou está no campo.", "error");
      stopDictation();
    };
    // O navegador encerra sozinho em pausas longas: continua até a pessoa tocar em Parar
    rec.onend = () => { if (dictation.rec === rec) setTimeout(() => dictation.rec === rec && listen(), 150); };
    dictation.rec = rec;
    try { rec.start(); } catch (_) { stopDictation(); }
  };
  listen();
}

const MIC_BTN = `<button type="button" class="btn btn-subtle dictate-btn" data-dictate>
  <svg class="btn-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/></svg><span>Falar</span></button>`;

// ─── Entrevista que vira POP ─────────────────────────────────────────────────

const popUi = { pop: null };

function setPopFrame(title, sub, foot = "") {
  stopDictation();
  $("popModalTitle").textContent = title;
  $("popModalSub").textContent = sub;
  $("popFoot").innerHTML = foot;
  $("popFoot").classList.toggle("hidden", !foot);
}

async function openPops() {
  openModal("popModal");
  await showPopList();
}

async function showPopList() {
  popUi.pop = null;
  setPopFrame("POP por entrevista", "A pessoa conta como faz. A AURA pergunta o que faltou e monta o POP com fluxograma.");
  let list = [];
  try { list = (await api("/api/pops")).pops; } catch (err) { toast(err.message, "error"); }
  $("popBody").innerHTML = `
    <form class="pop-new" id="popNewForm">
      <input type="text" class="plus-input" id="popNewTitle" placeholder="Qual trabalho vamos registrar? Ex.: troca de fusor na bancada" autocomplete="off" />
      <input type="text" class="plus-input" id="popNewPerson" placeholder="Quem vai contar" autocomplete="off" />
      <button type="submit" class="btn btn-primary">Começar</button>
    </form>
    ${list.length ? `<div class="pop-list">${list.map((p) => `
      <div class="pop-item">
        <button type="button" class="pop-open" data-pop="${p.id}"><strong>${escapeHtml(p.title)}</strong><small>${p.status === "ready" ? "POP pronto para revisar" : "Entrevista em andamento"}${p.person ? ` · ${escapeHtml(p.person)}` : ""}</small></button>
        <button type="button" class="btn-link" data-pop-del="${p.id}">Excluir</button>
      </div>`).join("")}</div>` : `<p class="closing-empty">Nenhum POP ainda. Escolha um trabalho que só uma pessoa sabe fazer bem: é o melhor para começar.</p>`}`;
  $("popNewForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      popUi.pop = await postJson("/api/pops", { title: $("popNewTitle").value, person: $("popNewPerson").value });
      renderPopInterview();
    } catch (err) { toast(err.message, "error"); }
  });
  $("popBody").querySelectorAll("[data-pop]").forEach((b) => b.addEventListener("click", async () => {
    try {
      popUi.pop = await api(`/api/pops/${b.dataset.pop}`);
      popUi.pop.status === "ready" ? renderPopDocument() : renderPopInterview();
    } catch (err) { toast(err.message, "error"); }
  }));
  $("popBody").querySelectorAll("[data-pop-del]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("Excluir este POP e a entrevista? Não dá para desfazer.")) return;
    try { await api(`/api/pops/${b.dataset.popDel}`, { method: "DELETE" }); await showPopList(); } catch (err) { toast(err.message, "error"); }
  }));
  $("popNewTitle").focus();
}

function renderPopInterview(draft = "") {
  const p = popUi.pop;
  const last = p.turns[p.turns.length - 1];
  const answered = p.turns.filter((t) => t.answer);
  const waiting = !last.answer;
  setPopFrame(p.title, p.person ? `Conversando com ${p.person}` : "Entrevista", `
    <button type="button" class="btn-link foot-left" id="popBack">Todos os POPs</button>
    <button type="button" class="btn ${p.enough ? "btn-primary" : "btn-subtle"}" id="popGenerate" ${answered.length ? "" : "disabled"}>Montar o POP</button>`);
  $("popBody").innerHTML = `
    ${answered.length ? `<details class="pop-history"><summary>${answered.length} ${answered.length === 1 ? "resposta" : "respostas"} até aqui</summary>
      ${answered.map((t) => `<p><strong>${escapeHtml(t.question)}</strong><br>${escapeHtml(t.answer)}</p>`).join("")}</details>` : ""}
    <div class="pop-question">${escapeHtml(waiting ? last.question : "Já dá para montar o POP. Quer acrescentar alguma coisa?")}</div>
    ${p.enough && waiting ? `<p class="closing-empty">Já dá para montar o POP. Responder deixa mais completo.</p>` : ""}
    <textarea class="plus-input pop-answer" id="popAnswer" rows="6" placeholder="Fale ou escreva do seu jeito">${escapeHtml(draft)}</textarea>
    <div class="closing-msg-actions">${MIC_BTN}<button type="button" class="btn btn-subtle" id="popSend">Responder</button></div>`;
  const field = $("popAnswer");
  $("popBody").querySelector("[data-dictate]").addEventListener("click", (e) => toggleDictation(field, e.currentTarget));
  $("popBack").addEventListener("click", showPopList);
  $("popSend").addEventListener("click", sendPopAnswer);
  $("popGenerate").addEventListener("click", generatePop);
  field.focus();
}

function popBusy(btn, label) {
  stopDictation();
  $("popFoot").querySelectorAll("button").forEach((b) => { b.disabled = true; });
  btn.disabled = true;
  btn.textContent = label;
}

async function sendPopAnswer() {
  const text = $("popAnswer").value.trim();
  if (!text) return toast("Conte um pouco antes de continuar.", "error");
  popBusy($("popSend"), "Pensando na próxima…");
  try {
    popUi.pop = await postJson(`/api/pops/${popUi.pop.id}/answer`, { answer: text });
    renderPopInterview();
  } catch (err) {
    toast(err.message, "error");
    // A resposta já foi guardada no servidor: recarrega para não enviar em dobro
    popUi.pop = await api(`/api/pops/${popUi.pop.id}`).catch(() => popUi.pop);
    const saved = popUi.pop.turns.some((t) => t.answer.includes(text));
    renderPopInterview(saved ? "" : text);
  }
}

async function generatePop() {
  if (popUi.pop.edited && !confirm("Montar de novo substitui as correções que você fez no texto. Continuar?")) return;
  const pending = $("popAnswer")?.value.trim();
  popBusy($("popGenerate"), "Montando o POP…");
  try {
    if (pending) popUi.pop = await postJson(`/api/pops/${popUi.pop.id}/answer`, { answer: pending });
    popUi.pop = await postJson(`/api/pops/${popUi.pop.id}/generate`);
    renderPopDocument();
  } catch (err) {
    toast(err.message, "error");
    popUi.pop = await api(`/api/pops/${popUi.pop.id}`).catch(() => popUi.pop);
    renderPopInterview();
  }
}

async function drawMermaid(target, code, theme) {
  if (!window.mermaid) { target.innerHTML = `<p class="closing-empty">O fluxograma precisa de internet para ser desenhado.</p>`; return; }
  try {
    window.mermaid.initialize({ startOnLoad: false, theme });
    const { svg } = await window.mermaid.render(`plus_${Date.now()}`, code);
    target.innerHTML = svg;
  } catch (_) {
    target.innerHTML = `<p class="closing-empty">Não consegui desenhar o fluxograma. O passo a passo acima está completo.</p>`;
  }
}

function renderPopDocument() {
  const p = popUi.pop;
  setPopFrame(p.document?.title || p.title, "Rascunho. Revise com quem faz o trabalho antes de aprovar.", `
    <button type="button" class="btn-link foot-left" id="popBack">Todos os POPs</button>
    <button type="button" class="btn-link" id="popMore">Completar entrevista</button>
    <button type="button" class="btn-link" id="popEdit">Editar</button>
    <button type="button" class="btn-link" id="popCopy">Copiar</button>
    <button type="button" class="btn btn-primary" id="popPrint">Imprimir ou PDF</button>`);
  $("popBody").innerHTML = `<div class="minutes-doc">${renderMarkdown(p.markdown)}</div><div class="pop-flow" id="popFlow"></div>`;
  drawMermaid($("popFlow"), p.mermaid, "dark");
  $("popBack").addEventListener("click", showPopList);
  $("popMore").addEventListener("click", () => renderPopInterview());
  $("popCopy").addEventListener("click", () => copyText(p.markdown, "POP copiado."));
  $("popPrint").addEventListener("click", printPop);
  $("popEdit").addEventListener("click", editPop);
}

function editPop() {
  const p = popUi.pop;
  setPopFrame(p.document?.title || p.title, "Editando o texto. O fluxograma não muda aqui.", `
    <button type="button" class="btn btn-subtle" id="popCancel">Cancelar</button>
    <button type="button" class="btn btn-primary" id="popSave">Salvar</button>`);
  $("popBody").innerHTML = `<textarea class="plus-input pop-editor" id="popEditor">${escapeHtml(p.markdown)}</textarea>`;
  $("popCancel").addEventListener("click", renderPopDocument);
  $("popSave").addEventListener("click", async () => {
    try {
      popUi.pop = await postJson(`/api/pops/${p.id}`, { markdown: $("popEditor").value }, "PATCH");
      renderPopDocument();
    } catch (err) { toast(err.message, "error"); }
  });
}

async function printPop() {
  const root = $("printRoot");
  root.innerHTML = `<div class="print-pop"><div class="print-pop-text">${renderMarkdown(popUi.pop.markdown)}</div><div class="print-pop-flow"></div></div>
    <div class="print-pop-sign"><span>Revisado por</span><span>Aprovado por</span><span>Data</span></div>`;
  await drawMermaid(root.querySelector(".print-pop-flow"), popUi.pop.mermaid, "neutral");
  document.body.classList.add("printing-plus");
  window.addEventListener("afterprint", () => { document.body.classList.remove("printing-plus"); root.innerHTML = ""; }, { once: true });
  window.print();
}

// ─── Rotina do dia e programa neste PC (Minha AURA > Assistente) ─────────────

const LOCAL_ONLY = { "X-Aura-Local": "1", "Content-Type": "application/json" };

async function fillRoutinePrefs(routine) {
  const r = routine || {};
  $("prefRoutineEnabled").checked = r.enabled !== false;
  $("prefRoutineMorning").value = r.morning_time || "08:00";
  $("prefRoutineEvening").value = r.evening_time || "17:30";
  try {
    const auto = await api("/api/app/autostart");
    const here = ["127.0.0.1", "localhost"].includes(location.hostname);
    $("prefThisPc").classList.toggle("hidden", !(auto.supported && here));
    $("prefAutostart").checked = auto.enabled;
  } catch (_) {
    $("prefThisPc").classList.add("hidden");
  }
}

function collectRoutinePrefs() {
  return {
    enabled: $("prefRoutineEnabled").checked,
    morning_time: $("prefRoutineMorning").value || "08:00",
    evening_time: $("prefRoutineEvening").value || "17:30",
  };
}

$("prefAutostart").addEventListener("change", async (e) => {
  const box = e.target;
  box.disabled = true;
  try {
    const res = await api("/api/app/autostart", { method: "POST", headers: LOCAL_ONLY, body: JSON.stringify({ enabled: box.checked }) });
    box.checked = res.enabled;
    toast(res.enabled ? "A AURA vai abrir junto com o Windows." : "A AURA não abre mais sozinha.", "success");
  } catch (err) {
    box.checked = !box.checked;
    toast(err.message, "error");
  } finally {
    box.disabled = false;
  }
});

$("btnQuitAura").addEventListener("click", async () => {
  if (!confirm("Encerrar a AURA? Os avisos param até você abrir de novo.")) return;
  try {
    await api("/api/app/quit", { method: "POST", headers: LOCAL_ONLY, body: "{}" });
    document.body.innerHTML = `<p class="aura-closed">AURA encerrada. Para voltar, abra pelo atalho de sempre.</p>`;
  } catch (err) { toast(err.message, "error"); }
});

// ─── Memória ─────────────────────────────────────────────────────────────────

async function openMemory() {
  openModal("memoryModal");
  let facts = [];
  try { facts = (await api("/api/memory")).facts; } catch (err) { toast(err.message, "error"); }
  $("memoryBody").innerHTML = `
    <form class="pop-new" id="memoryForm">
      <input type="text" class="plus-input memory-new" id="memoryNew" maxlength="400" placeholder="Ex.: o Alex prefere receber mensagem de manhã" autocomplete="off" />
      <button type="submit" class="btn btn-primary">Guardar</button>
    </form>
    ${facts.length ? `<div class="pop-list">${facts.map((f) => `
      <div class="pop-item memory-item">
        <span>${escapeHtml(f.text)}<small>${escapeHtml((f.created_at || "").slice(0, 10).split("-").reverse().join("/"))}</small></span>
        <button type="button" class="btn-link" data-mem-del="${escapeHtml(f.id)}">Apagar</button>
      </div>`).join("")}</div>` : `<p class="closing-empty">Nada guardado ainda. Na conversa, diga “lembra que…” e aparece aqui. O que foi dito nas reuniões ela já encontra sozinha.</p>`}`;
  $("memoryForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await postJson("/api/memory", { text: $("memoryNew").value }); await openMemory(); } catch (err) { toast(err.message, "error"); }
  });
  $("memoryBody").querySelectorAll("[data-mem-del]").forEach((b) => b.addEventListener("click", async () => {
    try { await api(`/api/memory/${b.dataset.memDel}`, { method: "DELETE" }); await openMemory(); } catch (err) { toast(err.message, "error"); }
  }));
}

async function restoreAgendaItem(item) {
  try {
    await postJson("/api/agenda", item);
    await Promise.all([refreshAgenda(), refreshAuraHome()]);
    toast(`"${item.title}" voltou para a agenda.`, "success");
  } catch (err) { toast(err.message, "error"); }
}

// ─── Tela "Hoje" ─────────────────────────────────────────────────────────────

const homeUi = { chat: false, think: false, today: null };

const brDate = (iso) => (iso || "").split("-").reverse().join("/").slice(0, 5);
const isoIn = (days) => {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
const daysToMonday = () => ((8 - new Date().getDay()) % 7) || 7;

function showHomeChat(open) {
  homeUi.chat = open;
  document.querySelector("#auraWorkspace .aura-home-shell").classList.toggle("show-chat", open);
  $("btnAuraClearChat").classList.toggle("hidden", !open);
}

function backToToday() {
  setThinkMode(false);
  showHomeChat(false);
}

async function refreshToday() {
  $("auraStatusLine").textContent = new Date().toLocaleDateString("pt-BR", { weekday: "long", day: "numeric", month: "long" });
  $("qaShowChat").classList.toggle("hidden", !(state.auraHome?.history || []).length);
  try {
    homeUi.today = await api(`/api/today?vault_id=${encodeURIComponent(state.activeVaultId || "geral")}`);
    renderToday();
  } catch (err) {
    $("todayBox").innerHTML = `<p class="today-free">Não consegui carregar o seu dia. ${escapeHtml(err.message)}</p>`;
  }
}

function renderToday() {
  const t = homeUi.today;
  const next = t.next_meeting;
  const shown = t.urgent.slice(0, 5);
  const rest = t.open_count - shown.length;
  const evening = t.time >= "17:00";

  let html = "";
  if (next) {
    const when = next.is_today ? "Hoje" : next.date === isoIn(1) ? "Amanhã" : brDate(next.date);
    const last = next.prep.last_meeting;
    html += `<section class="today-next">
      <div class="today-when">${escapeHtml(when)}${next.time ? `<strong>${escapeHtml(next.time)}</strong>` : ""}</div>
      <div class="today-main">
        <h2>${escapeHtml(next.title)}</h2>
        ${next.participants ? `<p>Com ${escapeHtml(next.participants)}</p>` : ""}
        ${next.prep.pending.length ? `<p class="today-label">Em aberto com essas pessoas</p><ul>${next.prep.pending.map((x) => `<li>${escapeHtml(x.title)} <span>${escapeHtml(x.owner)}</span></li>`).join("")}</ul>` : ""}
        ${last?.decisions.length ? `<p class="today-label">Decidido em ${brDate(last.date)}</p><ul>${last.decisions.map((d) => `<li>${escapeHtml(d)}</li>`).join("")}</ul>` : ""}
      </div>
      <button type="button" class="btn btn-subtle" id="todayStart">Abrir reunião</button>
    </section>`;
  }

  if (shown.length) {
    html += `<section><h3>${evening ? "Ficou aberto. Feito ou remarcamos?" : "Para resolver"}</h3><div class="today-list">${shown.map((x, i) => `
      <div class="today-item">
        <button type="button" class="today-check" data-today-done="${i}" aria-label="Marcar como feito: ${escapeHtml(x.title)}"></button>
        <div class="today-text">${escapeHtml(x.title)}<small>${[
          x.urgency === "overdue" ? `<span class="late">Venceu em ${brDate(x.deadline_iso)}</span>` : "Vence hoje",
          x.owner && x.owner !== "Você" ? escapeHtml(x.owner) : "",
          x.source === "agenda" ? "" : escapeHtml(x.meeting_title),
        ].filter(Boolean).join(" · ")}</small></div>
        <button type="button" class="btn-link" data-today-move="${i}">Remarcar</button>
      </div>`).join("")}</div></section>`;
  }

  if (!next && !shown.length) {
    html += `<p class="today-free">${t.open_count ? "Nada vence hoje e não há reunião marcada nos próximos dias." : "Dia livre. Peça para eu marcar um compromisso ou comece uma reunião."}</p>`;
  }
  if (rest > 0) html += `<button type="button" class="btn-link today-more" id="todayAll">${shown.length ? `Mais ${rest} em aberto` : `Ver ${rest} em aberto`}</button>`;

  const box = $("todayBox");
  box.innerHTML = html;
  $("todayAll")?.addEventListener("click", openRadarModal);
  $("todayStart")?.addEventListener("click", async () => {
    try {
      const res = await api(`/api/agenda/${next.id}/start-meeting`, { method: "POST" });
      await Promise.all([refreshMeetingsList(), refreshAgenda()]);
      await selectMeeting(res.meeting.id);
    } catch (err) { toast(err.message, "error"); }
  });
  box.querySelectorAll("[data-today-done]").forEach((b) => b.addEventListener("click", () => finishToday(shown[b.dataset.todayDone], true)));
  box.querySelectorAll("[data-today-move]").forEach((b) => b.addEventListener("click", () => offerDates(b, shown[b.dataset.todayMove])));
}

async function finishToday(item, done) {
  try {
    await postJson(`/api/radar/${encodeURIComponent(item.id)}`, { done }, "PATCH");
    await Promise.all([refreshAgenda(), refreshToday()]);
    toast(done ? `Feito: ${item.title}` : "Voltou para a lista.", "success");
  } catch (err) { toast(err.message, "error"); }
}

function offerDates(btn, item) {
  const row = document.createElement("div");
  row.className = "today-dates";
  const monday = daysToMonday();
  row.innerHTML = `<button type="button" class="btn btn-subtle" data-day="${isoIn(1)}">Amanhã</button>
    ${monday > 1 ? `<button type="button" class="btn btn-subtle" data-day="${isoIn(monday)}">Segunda</button>` : ""}
    <input type="date" class="plus-input" min="${isoIn(0)}" aria-label="Outra data" />`;
  const move = async (date) => {
    if (!date) return;
    try {
      await postJson("/api/today/reschedule", { id: item.id, date });
      await Promise.all([refreshAgenda(), refreshToday()]);
      toast(`Remarcado para ${brDate(date)}.`, "success");
    } catch (err) { toast(err.message, "error"); }
  };
  row.querySelectorAll("[data-day]").forEach((b) => b.addEventListener("click", () => move(b.dataset.day)));
  row.querySelector("input").addEventListener("change", (e) => move(e.target.value));
  btn.replaceWith(row);
}

// ─── Pensar comigo ───────────────────────────────────────────────────────────

function setThinkMode(on) {
  homeUi.think = on;
  $("thinkBar").classList.toggle("hidden", !on);
  $("auraHomeInput").placeholder = on ? "Conte a ideia, ou responda à pergunta…" : "Fale ou escreva o que precisa…";
}

function homeFeedFor(history) {
  if (!homeUi.think) return history;
  let start = history.length;
  while (start > 0 && history[start - 1].mode === "think") start -= 1;
  return history.slice(start);
}

async function closeThinkPlan() {
  const btn = $("btnThinkClose");
  btn.disabled = true;
  btn.textContent = "Fechando…";
  try {
    const res = await postJson("/api/aura/interact", {
      message: $("auraHomeInput").value.trim(), vault_id: state.activeVaultId || "geral", mode: "think_close",
    });
    $("auraHomeInput").value = "";
    if (state.auraHome) state.auraHome.history = res.history;
    setThinkMode(false);
    renderAuraHomeFeed(res.history);
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Fechar plano";
  }
}

$("qaPop").addEventListener("click", openPops);
$("qaThink").addEventListener("click", () => {
  setThinkMode(true);
  showHomeChat(true);
  renderAuraHomeFeed(state.auraHome?.history || []);
  $("auraHomeInput").focus();
});
$("btnThinkClose").addEventListener("click", closeThinkPlan);
$("btnThinkExit").addEventListener("click", () => { setThinkMode(false); renderAuraHomeFeed(state.auraHome?.history || []); });
$("btnBackToday").addEventListener("click", () => { backToToday(); refreshToday(); });
$("qaShowChat").addEventListener("click", () => { showHomeChat(true); renderAuraHomeFeed(state.auraHome?.history || []); });

// ─── Menu "Mais" ─────────────────────────────────────────────────────────────

$("navMore").addEventListener("click", () => openModal("moreModal"));
$("mobMore").addEventListener("click", () => openModal("moreModal"));
$("moreMemory").addEventListener("click", openMemory);
$("moreVaults").addEventListener("click", openVaultManagerModal);
// Fecha antes de abrir o próximo; o atalho de voz fica, para a pessoa ver que ligou
$("moreModal").addEventListener("click", (e) => {
  const item = e.target.closest(".more-item");
  if (item && item.id !== "btnToggleWakeWord") closeModal("moreModal");
}, true);
setThinkMode(false);
showHomeChat(false);
