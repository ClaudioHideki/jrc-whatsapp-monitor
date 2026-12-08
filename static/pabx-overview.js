import { count, overviewRows, compactQueueName } from "./pabx-overview-model.mjs?v=20261208-indicadores";

(() => {
  const byId = id => document.getElementById(id);
  const dashboard = document.querySelector("[data-status-url]");
  const overview = byId("pabx-overview");
  if (!dashboard || !overview) return;

  const tv = document.body.classList.contains("pabx-dashboard-tv");
  const modeLink = document.querySelector("[data-overview-mode-link]");
  const incoming = new URLSearchParams(location.search);
  const selectedQueues = new Set(incoming.getAll("fila").filter(Boolean));
  let reportGeneration = 0;
  const number = new Intl.NumberFormat("pt-BR");
  const dayFormat = new Intl.DateTimeFormat("sv-SE", { timeZone: "America/Sao_Paulo" });
  const links = [...dashboard.querySelectorAll(".pabx-local-nav a")];
  const panels = [...dashboard.querySelectorAll("[data-pabx-panel]")];
  const queueFilter = byId("pabx-overview-queue");
  const queueOptions = byId("pabx-overview-queue-options");
  const clearQueues = byId("pabx-overview-queue-clear");
  let renderedQueues = "";
  const search = byId("pabx-overview-search");
  const filters = [...overview.querySelectorAll("[data-overview-filter]")];
  search.value = (incoming.get("busca") || "").slice(0, 150);
  const dayRefresh = byId("pabx-day-refresh");
  let snapshot;
  let networkError = false;
  const accessErrors = new Set(["credentials", "forbidden", "scope_mismatch", "token_expired", "token_rejected"]);
  let selectedState = tv ? "operational" : "";
  let cdrDay = "";
  let observedDay = "";
  let cdrPending = false;
  let queueLive = {}, queueDaily = {}, cdrTotals = {};
  let liveKey = "", reportKey = "", liveCheckedAt = 0, dailyCheckedAt = 0, cdrCheckedAt = 0;
  let liveRequest = 0, dailyRequest = 0;
  let liveInFlight = false, dailyInFlight = false;
  let reportMessage = "Aguardando relatório confirmado.";
  const fmtDuration = seconds => {
    if (count(seconds) == null) return "—";
    const hh = Math.floor(seconds / 3600);
    return [hh, Math.floor(seconds / 60) % 60, seconds % 60].map(v => String(v).padStart(2, "0")).join(":");
  };

  function node(tag, text, className) {
    const element = document.createElement(tag);
    element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  function activatePanel() {
    if (tv) return;
    const hash = location.hash === "#overview-heading" ? "#pabx-team" : location.hash;
    const target = panels.some(panel => "#" + panel.id === hash) ? hash : "#pabx-overview";
    for (const link of links) {
      if (link.hash === target) {
        link.setAttribute("aria-current", "page");
        document.body.dataset.pabxView = link.dataset.pabxTab;
      } else link.removeAttribute("aria-current");
    }
    for (const panel of panels) panel.hidden = "#" + panel.id !== target;
  }
  function showPanelAtTop() {
    activatePanel();
    if (!tv) window.scrollTo(0, 0);
  }
  for (const link of links) {
    if (!link.getAttribute("href").startsWith("#")) continue;
    link.addEventListener("click", event => {
      if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      if (location.hash !== link.hash) history.pushState(null, "", link.hash);
      showPanelAtTop();
    });
  }
  window.addEventListener("hashchange", showPanelAtTop);
  window.addEventListener("popstate", showPanelAtTop);
  activatePanel();
  if (!tv && location.hash) window.addEventListener("load", () => window.scrollTo(0, 0), { once: true });

  const fullscreen = byId("pabx-fullscreen");
  fullscreen.hidden = !document.fullscreenEnabled;
  fullscreen.addEventListener("click", async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch {
      fullscreen.title = "O navegador não permitiu abrir em tela cheia.";
    }
  });
  document.addEventListener("fullscreenchange", () => {
    fullscreen.textContent = document.fullscreenElement ? "Sair da tela cheia" : "Tela cheia";
  });

  const statuses = {
    in_call: ["Em ligação", "blue"], available: ["Disponível", "green"],
    ringing: ["Tocando", "amber"], unregistered: ["Desconectado", "neutral"],
    registered: ["Registrado", "blue"], busy: ["Ocupado", "orange"],
    unknown: ["Estado indefinido", "neutral"],
  };
  function statusOf(row) {
    return row.in_call === true ? "in_call"
      : row.status === "unknown" && row.registered === false ? "unregistered" : row.status;
  }

  function render() {
    const live = !networkError && snapshot?.state === "connected" && !snapshot.stale && snapshot.data;
    const company = snapshot?.company || "Empresa da integração";
    byId("pabx-overview-company").replaceChildren(new Option(company));
    byId("pabx-live-heading").textContent = live ? "Equipe ao vivo" : "Equipe · sem dados ao vivo";
    const queues = live?.queues || [];
    const scoped = selectedQueues.size > 0;
    byId("pabx-overview-queue-label").textContent = scoped
      ? number.format(selectedQueues.size) + (selectedQueues.size === 1 ? " fila selecionada" : " filas selecionadas")
      : "Todas as filas";
    const knownCodes = new Set(queues.map(queue => queue.code));
    const unknownCodes = [...selectedQueues].filter(code => !knownCodes.has(code));
    const signature = JSON.stringify([!!live, queues.map(({ code, name }) => [code, name]), [...selectedQueues]]);
    if (renderedQueues !== signature) {
      renderedQueues = signature;
      const choices = queues.map(({code, name}) => ({code, name}));
      choices.push(...unknownCodes.map(code => ({ code, name: "Fila selecionada indisponível" })));
      queueOptions.replaceChildren(...choices.map(({code, name}) => {
        const label = node("label", "");
        const checkbox = node("input", "");
        checkbox.type = "checkbox";
        checkbox.value = code;
        checkbox.checked = selectedQueues.has(code);
        label.append(checkbox, node("span", name));
        return label;
      }));
      if (!choices.length) queueOptions.append(node("p", live ? "Nenhuma fila cadastrada." : "Filas indisponíveis na coleta.", "muted"));
    }
    clearQueues.disabled = !scoped;
    const knownQueue = unknownCodes.length === 0;
    const rows = (live?.extensions || []).filter(row =>
      !scoped || row.queues.some(queue => selectedQueues.has(queue.code))
    );
    const computed = {
      extensions_in_call: rows.filter(row => row.in_call === true).length,
      available: rows.filter(row => row.status === "available").length,
      ringing: rows.filter(row => row.status === "ringing").length,
      unregistered: rows.filter(row => row.registered === false).length,
    };
    const channelValues = {
      extensions_in_call: live?.indicators?.extensions_in_call == null ? null
        : scoped ? computed.extensions_in_call : live.indicators.extensions_in_call,
      waiting: queueLive.waiting,
      records_today: scoped ? queueDaily.volume?.total : cdrTotals.records_today,
      average_wait: queueDaily.average_wait,
    };
    for (const metric of overview.querySelectorAll("[data-hoya-source]")) {
      const value = live && knownQueue ? count(channelValues[metric.dataset.hoyaSource]) : null;
      metric.textContent = value == null ? "" : metric.dataset.hoyaDuration ? fmtDuration(value) : number.format(value);
      if (value == null) metric.setAttribute("aria-label", "Sem dado confirmado");
      else metric.removeAttribute("aria-label");
      if (metric.dataset.hoyaSource === "waiting") {
        if (value == null) metric.parentElement.removeAttribute("data-hoya-waiting");
        else metric.parentElement.dataset.hoyaWaiting = value > 0 ? "positive" : "zero";
      }
    }
    for (const metric of overview.querySelectorAll("[data-overview-metric]")) {
      const key = metric.dataset.overviewMetric;
      const isCdr = key === "received_today" || key === "answered_today";
      const isHandle = key === "average_handle" || key === "total_handle";
      const isDuration = isHandle || key === "average_wait" || key === "total_wait";
      const isDailyQueue = key === "abandoned" || isDuration;
      const primary = key === "extensions_in_call" || key === "available";
      const value = live && knownQueue ? count(isCdr ? (scoped ? null : cdrTotals[key])
        : isHandle && !scoped ? cdrTotals[key]
        : isDailyQueue ? queueDaily[key] : live.indicators?.[key] == null ? null
          : scoped ? computed[key] : live.indicators[key]) : null;
      metric.textContent = value == null ? "" : isDuration ? fmtDuration(value) : number.format(value);
      if (value == null) metric.setAttribute("aria-label", "Sem dado confirmado");
      else metric.removeAttribute("aria-label");
      const card = metric.closest("article");
      if (card) {
        card.hidden = false;
        const note = card.querySelector("small");
        if (note) {
          const source = isCdr || (isHandle && !scoped) ? "CDR de entrada" : "Filas";
          note.textContent = value != null ? (primary ? "" : source)
            : !live || !knownQueue ? "Sem coleta válida"
            : key === "average_wait" && queueDaily.queue_wait_count === 0 ? "Sem registros de fila"
            : key === "average_handle" && !scoped && cdrTotals.answered_today === 0 ? "Sem atendimentos"
            : isCdr && scoped ? "CDR geral, sem filtro por fila" : "Sem dado confirmado";
        }
      }
    }
    for (const filter of filters) {
      const state = filter.dataset.overviewFilter;
      const key = state === "in_call" ? "extensions_in_call" : state;
      filter.setAttribute("aria-pressed", String(state === selectedState));
      const count = !live || !knownQueue ? null : !state ? rows.length
        : state === "operational" ? overviewRows(rows, "", state, statusOf).length
          : state === "connected" ? rows.filter(row => row.registered === true).length
          : live.indicators[key] == null ? null : rows.filter(row => statusOf(row) === state).length;
      filter.querySelector("span").textContent = count == null ? "—" : number.format(count);
    }

    // All matching extensions stay rendered, with active states first on TV.
    const visibleRows = overviewRows(rows, search.value, selectedState, statusOf, tv);
    const tbody = byId("pabx-overview-extensions");
    tbody.replaceChildren(...visibleRows.map(row => {
      const tr = node("tr", "");
      const person = node("td", "");
      const name = row.name || "Nome não informado";
      const identity = node("div", "", "pabx-person");
      identity.append(node("span", row.extension || "—", "pabx-person-extension"),
        node("span", name, "pabx-person-name"));
      identity.title = [row.extension, name].filter(Boolean).join(" — ");
      person.append(identity);
      const state = node("td", "");
      const [label, tone] = statuses[statusOf(row)] || statuses.unknown;
      const badge = node("span", label, "pabx-state");
      badge.dataset.tone = tone;
      state.append(badge);
      const membership = node("td", row.queues.map(queue => tv ? compactQueueName(queue.name) : queue.name).join(", ") || "—");
      membership.title = row.queues.map(queue => queue.name).join(", ");
      tr.append(person, membership, state);
      const records = scoped ? null : count(cdrTotals.records_by_extension?.get(row.extension));
      for (const value of [null, records, null, null]) {
        const cell = node("td", value == null ? "" : number.format(value));
        if (value == null) cell.setAttribute("aria-label", "Sem dado confirmado");
        tr.append(cell);
      }
      return tr;
    }));
    byId("pabx-overview-count").textContent = live
      ? number.format(visibleRows.length) + " de " + number.format(rows.length) + " ramais exibidos." +
        (tv && selectedState === "operational" ? " Desconectados e estados indefinidos: Todos." : "")
      : "Aguardando uma coleta válida do PABX.";

    const displayed = queues.filter(queue => !scoped || selectedQueues.has(queue.code));
    // Render the entire queue selection at once in both site and TV.
    byId("pabx-overview-queues").replaceChildren(...displayed.map(queue => {
      const card = node("article", "", "pabx-overview-queue-card");
      const eligible = queue.members.filter(member => member.status === "available" && member.in_call !== true && member.paused === false).length;
      const membersInCall = queue.members.filter(member => member.in_call === true).length;
      const context = [
        number.format(queue.members.length) + " membros",
        queue.members.some(member => member.status === "available" && member.paused !== null) ? eligible + " livres e não pausados" : "",
        queue.members.some(member => member.in_call != null) ? membersInCall + " em ligação" : "",
      ].filter(Boolean);
      const title = node("h3", tv ? compactQueueName(queue.name) : queue.name);
      title.title = queue.name;
      title.setAttribute("aria-label", queue.name);
      card.append(title, node("p", context.join(" · "), "muted"));
      const metrics = node("dl", "", "pabx-channel-queue-metrics");
      const waiting = displayed.length === 1 && live && knownQueue ? count(queueLive.waiting) : null;
      for (const [label, value] of [["Em fila", waiting], ["Em atendimento", null], ["SLA", null], ["Alvo", null]]) {
        const field = node("div", "");
        const valueCell = node("dd", value == null ? "" : number.format(value));
        if (value == null) valueCell.setAttribute("aria-label", "Sem dado confirmado");
        field.append(node("dt", label), valueCell);
        metrics.append(field);
      }
      card.append(metrics);
      const memberList = node("ul", "", "pabx-overview-members");
      for (const member of queue.members) {
        const memberRow = node("li", "");
        const [memberLabel, memberTone] = statuses[statusOf(member)] || statuses.unknown;
        const memberBadge = node("span", member.paused === true ? "Pausado" : memberLabel, "pabx-state");
        memberBadge.dataset.tone = member.paused === true ? "amber" : memberTone;
        const memberIdentity = node("span", "", "pabx-member-identity");
        memberIdentity.append(node("span", member.extension || "—", "pabx-person-extension"),
          node("span", member.name || "Membro não identificado", "pabx-person-name"));
        memberRow.append(memberIdentity, memberBadge);
        memberList.append(memberRow);
      }
      if (queue.members.length) card.append(memberList);
      if (!queue.monitored) card.append(node("small", "Sem dados no painel operacional"));
      return card;
    }));
    byId("pabx-overview-alert").textContent = !live
      ? "Coleta indisponível. Confira o estado da conexão acima."
      : !displayed.length ? "Nenhuma fila cadastrada para exibição."
        : displayed.some(queue => !queue.monitored) ? "Há filas sem dados no painel operacional."
          : "Filas da coleta atual.";
    if (live && displayed.length) byId("pabx-overview-alert").textContent +=
      " " + number.format(displayed.length) + " de " + number.format(queues.length) + " filas exibidas.";
  }

  function renderQueueReport() {
    if (!dashboard.dataset.queueMetricsUrl) return;
    const valid = !networkError && snapshot?.state === "connected" && !snapshot.stale;
    const values = valid && Array.isArray(queueDaily.hourly_wait) ? queueDaily.hourly_wait : [];
    const bars = byId("pabx-wait-bars");
    const show = values.length === 24 && values.some(value => count(value) != null);
    bars.hidden = !show;
    byId("pabx-wait-chart").hidden = !show;
    byId("pabx-queue-metric-note").textContent = valid ? reportMessage : "Coleta indisponível.";
    const chartHeading = byId("pabx-wait-chart").querySelector("h3");
    if (chartHeading) chartHeading.textContent = queueDaily.wait_source === "all"
      ? "Espera média por hora · eventos de fila" : "Espera média por hora · filas";
    if (!show) { bars.replaceChildren(); return; }
    const max = Math.max(1, ...values.filter(v => count(v) != null));
    bars.replaceChildren(...values.map((value, hour) => {
      const item = node("div", "", "pabx-day-column");
      const label = String(hour).padStart(2, "0") + "h";
      const track = node("span", "", "pabx-day-track");
      track.style.setProperty("--bar-height", (count(value) == null ? 0 : 100 * value / max) + "%");
      item.title = label + ": " + fmtDuration(value);
      item.append(node("span", count(value) == null ? "—" : fmtDuration(value).replace(/^00:/, ""), "pabx-bar-value"), track, node("small", label));
      return item;
    }));
  }

  async function requestQueueMetrics(kind, key) {
    const generation = reportGeneration;
    const sequence = kind === "live" ? ++liveRequest : ++dailyRequest;
    if (kind === "live") liveInFlight = true; else dailyInFlight = true;
    try {
      const response = await fetch(dashboard.dataset.queueMetricsUrl, {
        method: "POST", headers: {"Content-Type": "application/json"}, cache: "no-store",
        body: JSON.stringify({kind, queues: [...selectedQueues]}), signal: AbortSignal.timeout(55000),
      });
      if (response.status === 401) { window.location.reload(); return; }
      if (!response.ok) throw new Error("Filas indisponíveis");
      const data = await response.json();
      if (generation !== reportGeneration || sequence !== (kind === "live" ? liveRequest : dailyRequest)) return;
      if (kind === "live") queueLive = data;
      else {
        queueDaily = data;
        reportMessage = count(data.abandoned) != null || count(data.average_wait) != null || data.hourly_wait?.some(v => count(v) != null)
          ? "Relatório de filas · hoje · horários e unidades confirmados pelo retorno. — = indisponível."
          : "Relatório sem dados, escopo ou unidades confirmados. Nenhum valor estimado.";
      }
    } catch {
      if (generation !== reportGeneration || sequence !== (kind === "live" ? liveRequest : dailyRequest)) return;
      if (kind === "live") queueLive = {};
      else { queueDaily = {}; reportMessage = "Não foi possível consultar o relatório de filas."; }
    } finally {
      if (sequence === (kind === "live" ? liveRequest : dailyRequest)) {
        if (kind === "live") liveInFlight = false; else dailyInFlight = false;
      }
    }
    render();
    renderQueueReport();
  }

  function refreshQueueMetrics() {
    if (!dashboard.dataset.queueMetricsUrl || overview.hidden || networkError || snapshot?.state !== "connected" || snapshot.stale) return;
    const scope = JSON.stringify([...selectedQueues].sort());
    if (!liveInFlight && (liveKey !== scope || Date.now() - liveCheckedAt >= 15000)) {
      if (liveKey !== scope) queueLive = {};
      liveKey = scope;
      liveCheckedAt = Date.now();
      requestQueueMetrics("live");
    }
    const day = dayFormat.format(new Date());
    const report = day + scope;
    if (!dailyInFlight && (reportKey !== report || Date.now() - dailyCheckedAt >= 300000)) {
      if (reportKey !== report) queueDaily = {};
      reportKey = report;
      dailyCheckedAt = Date.now();
      render();
      renderQueueReport();
      requestQueueMetrics("daily", report);
    }
  }

  function resetDaily(text) {
    cdrTotals = {};
    for (const item of overview.querySelectorAll("[data-day-metric]")) item.textContent = "—";
    render();
    byId("pabx-day-chart").hidden = true;
    byId("pabx-day-message").textContent = text;
  }

  async function loadDaily() {
    if (!dayRefresh || cdrPending || selectedQueues.size) return;
    const request = reportGeneration;
    const day = dayFormat.format(new Date());
    cdrPending = true;
    dayRefresh.disabled = true;
    cdrCheckedAt = Date.now();
    resetDaily("Consultando registros CDR…");
    try {
      const response = await fetch(dashboard.dataset.cdrUrl, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ start: day, end: day }),
        cache: "no-store", signal: AbortSignal.timeout(65000),
      });
      if (response.status === 401) { window.location.reload(); return; }
      if (!response.ok) throw new Error("CDR indisponível");
      const { records } = await response.json();
      if (request !== reportGeneration) return;
      if (dayFormat.format(new Date()) !== day || networkError || snapshot?.state !== "connected" || snapshot.stale) throw new Error("CDR indisponível");
      const inbound = records.filter(row => row.direction.trim().toLocaleLowerCase("pt-BR") === "entrada");
      const unclassified = records.filter(row => !["entrada", "saida", "saída"].includes(row.direction.trim().toLocaleLowerCase("pt-BR"))).length;
      const answered = inbound.filter(row => row.status.trim().toLocaleLowerCase("pt-BR") === "atendida");
      const times = answered.map(row => row.answer_seconds);
      const total = times.every(n => Number.isSafeInteger(n) && n >= 0)
        ? times.reduce((sum, n) => sum + n, 0) : null;
      const recordsByExtension = new Map();
      for (const row of records) {
        if (row.extension) recordsByExtension.set(row.extension, (recordsByExtension.get(row.extension) || 0) + 1);
      }
      cdrTotals = {received_today: inbound.length, answered_today: answered.length,
        records_today: records.length, records_by_extension: recordsByExtension,
        total_handle: Number.isSafeInteger(total) ? total : null,
        average_handle: Number.isSafeInteger(total) && times.length ? Math.round(total / times.length) : null};
      render();
      overview.querySelector('[data-day-metric="received"]').textContent = number.format(inbound.length);
      overview.querySelector('[data-day-metric="answered"]').textContent = number.format(answered.length);
      const hours = Array(24).fill(0);
      let missingHour = 0;
      for (const row of inbound) {
        const match = /[T ]([01]\d|2[0-3]):[0-5]\d/.exec(row.date);
        if (match) hours[Number(match[1])] += 1;
        else missingHour += 1;
      }
      const bars = byId("pabx-day-bars");
      const max = Math.max(1, ...hours);
      bars.replaceChildren(...hours.map((value, hour) => {
        const item = node("div", "", "pabx-day-column");
        const label = String(hour).padStart(2, "0") + "h";
        const bar = node("meter", "");
        bar.max = max;
        bar.value = value;
        bar.title = label + ": " + value;
        bar.setAttribute("aria-label", bar.title);
        const track = node("span", "", "pabx-day-track");
        track.style.setProperty("--bar-height", 100 * value / max + "%");
        track.setAttribute("aria-hidden", "true");
        bar.className = "pabx-sr-only";
        item.append(bar, node("span", String(value), "pabx-bar-value"), track, node("small", label));
        return item;
      }));
      byId("pabx-day-chart").hidden = false;
      cdrDay = day;
      byId("pabx-day-message").textContent = [
        "Registros CDR de entrada, conforme retornados. O horário é o registrado no PABX.",
        "Consulta às " + new Intl.DateTimeFormat("pt-BR", { timeStyle: "short", timeZone: "America/Sao_Paulo" }).format(new Date()) + " (Brasília).",
        unclassified ? number.format(unclassified) + " registros sem direção reconhecida fora dos totais." : "",
        missingHour ? number.format(missingHour) + " registros sem hora válida fora do gráfico." : "",
      ].filter(Boolean).join(" ");
    } catch {
      if (request !== reportGeneration) return;
      cdrDay = "";
      resetDaily("Não foi possível consultar o CDR de hoje. Tente atualizar.");
    } finally {
      cdrPending = false;
      dayRefresh.disabled = selectedQueues.size > 0;
    }
  }

  dashboard.addEventListener("pabx:snapshot", event => {
    const changed = snapshot?.last_success !== event.detail.snapshot.last_success ||
      snapshot?.state !== event.detail.snapshot.state || snapshot?.stale !== event.detail.snapshot.stale ||
      snapshot?.company !== event.detail.snapshot.company || networkError !== event.detail.networkError;
    snapshot = event.detail.snapshot;
    networkError = event.detail.networkError;
    if (networkError || snapshot.state !== "connected" || snapshot.stale) {
      queueLive = {}; queueDaily = {}; liveKey = ""; reportKey = "";
      liveRequest += 1; dailyRequest += 1; liveInFlight = false; dailyInFlight = false;
      if (cdrDay || Object.keys(cdrTotals).length) {
        cdrDay = ""; observedDay = "";
        resetDaily("CDR indisponível durante a falha da coleta.");
      }
    }
    if (changed) render();
    renderQueueReport();
    refreshQueueMetrics();
    const day = dayFormat.format(new Date());
    if (cdrDay && (cdrDay !== day || accessErrors.has(snapshot.state))) {
      cdrDay = "";
      observedDay = "";
      resetDaily("Atualize para consultar o CDR de hoje, quando a integração estiver disponível.");
    }
    if (dayRefresh && selectedQueues.size === 0 && !overview.hidden && !networkError && snapshot.state === "connected" && !snapshot.stale && (observedDay !== day || Date.now() - cdrCheckedAt >= 300000)) {
      observedDay = day;
      loadDaily();
    }
  });
  function updateModeLink() {
    const target = new URL(modeLink.href);
    target.searchParams.delete("fila");
    for (const code of selectedQueues) target.searchParams.append("fila", code);
    if (search.value) target.searchParams.set("busca", search.value);
    else target.searchParams.delete("busca");
    modeLink.href = target;
  }

  function applyQueueScope() {
    reportGeneration += 1;
    queueLive = {}; queueDaily = {}; liveKey = ""; reportKey = "";
    liveRequest += 1; dailyRequest += 1; liveInFlight = false; dailyInFlight = false;
    cdrDay = "";
    observedDay = "";
    if (dayRefresh) dayRefresh.disabled = selectedQueues.size > 0;
    resetDaily(selectedQueues.size
      ? "O CDR disponível é geral. O resultado de uma fila não é informado."
      : "Consulte os registros CDR de entrada do dia.");
    updateModeLink();
    render();
    renderQueueReport();
    refreshQueueMetrics();
  }
  queueFilter.addEventListener("change", ({target}) => {
    if (target.type !== "checkbox") return;
    if (target.checked) selectedQueues.add(target.value);
    else selectedQueues.delete(target.value);
    applyQueueScope();
    [...queueOptions.querySelectorAll("input")].find(input => input.value === target.value)?.focus();
  });
  clearQueues.addEventListener("click", () => {
    selectedQueues.clear();
    applyQueueScope();
    byId("pabx-overview-queue-label").focus();
  });
  search.addEventListener("input", () => {
    updateModeLink();
    render();
  });
  updateModeLink();
  render();
  if (selectedQueues.size) {
    if (dayRefresh) dayRefresh.disabled = true;
    resetDaily("O CDR disponível é geral. O resultado de uma fila não é informado.");
  }
  filters.forEach(filter => filter.addEventListener("click", () => {
    selectedState = filter.dataset.overviewFilter;
    render();
  }));
  dayRefresh?.addEventListener("click", loadDaily);
})();
