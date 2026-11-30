import { count, filteredRows, pages } from "./pabx-overview-model.mjs";

(() => {
  const byId = id => document.getElementById(id);
  const dashboard = document.querySelector("[data-status-url]");
  const overview = byId("pabx-overview");
  if (!dashboard || !overview) return;

  const tv = document.body.classList.contains("pabx-dashboard-tv");
  const modeLink = document.querySelector("[data-overview-mode-link]");
  const incoming = new URLSearchParams(location.search);
  const selectedQueues = new Set(incoming.getAll("fila").filter(Boolean));
  let teamPage = 0;
  let queuePage = 0;
  let teamPageCount = 1;
  let queuePageCount = 1;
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
  let selectedState = "";
  let cdrDay = "";
  let observedDay = "";
  let cdrPending = false;

  function node(tag, text, className) {
    const element = document.createElement(tag);
    element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  function activatePanel() {
    if (tv) return;
    const target = links.some(link => link.hash === location.hash)
      ? location.hash : location.hash === "#overview-heading" ? "#pabx-team" : "#pabx-overview";
    for (const link of links) {
      if (link.hash === target) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    for (const panel of panels) panel.hidden = "#" + panel.id !== target;
  }
  window.addEventListener("hashchange", activatePanel);
  activatePanel();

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
    for (const metric of overview.querySelectorAll("[data-overview-metric]")) {
      const key = metric.dataset.overviewMetric;
      const value = knownQueue ? count(live?.indicators?.[key]) : null;
      metric.textContent = value == null ? "—" : number.format(scoped ? computed[key] : value);
    }
    for (const filter of filters) {
      const state = filter.dataset.overviewFilter;
      const key = state === "in_call" ? "extensions_in_call" : state;
      filter.setAttribute("aria-pressed", String(state === selectedState));
      const count = !live || !knownQueue ? null : !state ? rows.length : live.indicators[key] == null ? null
        : rows.filter(row => statusOf(row) === state).length;
      filter.querySelector("span").textContent = count == null ? "—" : number.format(count);
    }

    const matchingRows = filteredRows(rows, search.value, selectedState, statusOf);
    const teamPages = pages(matchingRows, innerHeight <= 800 ? 5 : 8);
    teamPageCount = teamPages.length;
    teamPage %= teamPageCount;
    const visibleRows = tv ? teamPages[teamPage] : matchingRows;
    const tbody = byId("pabx-overview-extensions");
    tbody.replaceChildren(...visibleRows.map(row => {
      const tr = node("tr", "");
      const person = node("td", "");
      const name = row.name || "Nome não informado";
      const identity = node("div", "", "pabx-person");
      const initials = row.name ? row.name.trim().split(/\s+/).slice(0, 2).map(part => part[0]).join("").toUpperCase() : "–";
      const details = node("div", "");
      details.append(node("strong", name), node("small", "Ramal " + row.extension + (snapshot.company ? " · " + snapshot.company : "")));
      identity.append(node("span", initials, "pabx-person-avatar"), details);
      person.append(identity);
      const state = node("td", "");
      const [label, tone] = statuses[statusOf(row)] || statuses.unknown;
      const badge = node("span", label, "pabx-state");
      badge.dataset.tone = tone;
      state.append(badge);
      const membership = node("td", row.queues.map(queue => queue.name).join(", ") || "—");
      membership.title = membership.textContent;
      details.title = name;
      tr.append(person, membership,
        state, node("td", "—"), node("td", "—"));
      return tr;
    }));
    byId("pabx-overview-count").textContent = live
      ? visibleRows.length ? number.format(matchingRows.length) + " ramais." + (tv && teamPageCount > 1 ? " Página " + (teamPage + 1) + " de " + teamPageCount + "." : "") : "Nenhum ramal corresponde aos filtros."
      : "Aguardando uma coleta válida do PABX.";

    const displayed = queues.filter(queue => !scoped || selectedQueues.has(queue.code));
    const queuePages = pages(displayed, 3);
    queuePageCount = queuePages.length;
    queuePage %= queuePageCount;
    byId("pabx-overview-queues").replaceChildren(...(tv ? queuePages[queuePage] : displayed).map(queue => {
      const card = node("article", "", "pabx-overview-queue-card");
      const eligible = queue.members.filter(member => member.status === "available" && member.in_call !== true && member.paused === false).length;
      const membersInCall = queue.members.filter(member => member.in_call === true).length;
      const context = [
        number.format(queue.members.length) + " membros",
        queue.members.some(member => member.status === "available" && member.paused !== null) ? eligible + " livres e não pausados" : "",
        queue.members.some(member => member.in_call != null) ? membersInCall + " em ligação" : "",
      ].filter(Boolean);
      card.append(node("h3", queue.name), node("p", context.join(" · "), "muted"));
      if (!queue.monitored) card.append(node("small", "Sem dados no painel operacional"));
      return card;
    }));
    byId("pabx-overview-alert").textContent = !live
      ? "Coleta indisponível. Confira o estado da conexão acima."
      : !displayed.length ? "Nenhuma fila cadastrada para exibição."
        : displayed.some(queue => !queue.monitored) ? "Há filas sem dados no painel operacional."
          : "A API não informa alertas por tempo de espera.";
    if (tv && queuePageCount > 1) byId("pabx-overview-alert").textContent += " Filas: página " + (queuePage + 1) + " de " + queuePageCount + ".";
  }

  function resetDaily(text) {
    for (const item of overview.querySelectorAll("[data-day-metric]")) item.textContent = "—";
    byId("pabx-day-chart").hidden = true;
    byId("pabx-day-message").textContent = text;
  }

  async function loadDaily() {
    if (!dayRefresh || cdrPending || selectedQueues.size) return;
    const request = reportGeneration;
    const day = dayFormat.format(new Date());
    cdrPending = true;
    dayRefresh.disabled = true;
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
      if (dayFormat.format(new Date()) !== day || accessErrors.has(snapshot?.state)) throw new Error("CDR indisponível");
      const inbound = records.filter(row => row.direction.trim().toLocaleLowerCase("pt-BR") === "entrada");
      const unclassified = records.filter(row => !["entrada", "saida", "saída"].includes(row.direction.trim().toLocaleLowerCase("pt-BR"))).length;
      const answered = inbound.filter(row => row.status.trim().toLocaleLowerCase("pt-BR") === "atendida");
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
        item.append(bar, track, node("small", label));
        return item;
      }));
      byId("pabx-day-chart").hidden = false;
      cdrDay = day;
      byId("pabx-day-message").textContent = [
        "Registros CDR de entrada, conforme retornados. O horário é o registrado no PABX.",
        "Consulta às " + new Intl.DateTimeFormat("pt-BR", { timeStyle: "short", timeZone: "America/Sao_Paulo" }).format(new Date()) + " (Brasília).",
        unclassified ? number.format(unclassified) + " registros sem direção reconhecida fora dos totais." : "",
        missingHour ? number.format(missingHour) + " registros sem hora válida fora do gráfico." : "",
        "Abandono e espera média não são informados.",
      ].filter(Boolean).join(" ");
    } catch {
      if (request !== reportGeneration) return;
      cdrDay = "";
      resetDaily("Não foi possível consultar o CDR de hoje. Tente atualizar. Abandono e espera média não são informados.");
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
    if (changed) render();
    const day = dayFormat.format(new Date());
    if (cdrDay && (cdrDay !== day || accessErrors.has(snapshot.state))) {
      cdrDay = "";
      resetDaily("Atualize para consultar o CDR de hoje, quando a integração estiver disponível.");
    }
    if (dayRefresh && selectedQueues.size === 0 && !overview.hidden && !networkError && snapshot.state === "connected" && !snapshot.stale && observedDay !== day) {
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
    teamPage = 0;
    queuePage = 0;
    reportGeneration += 1;
    cdrDay = "";
    observedDay = "";
    if (dayRefresh) dayRefresh.disabled = selectedQueues.size > 0;
    resetDaily(selectedQueues.size
      ? "O CDR disponível é geral. O resultado de uma fila não é informado."
      : "Consulte os registros CDR de entrada do dia.");
    updateModeLink();
    render();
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
    teamPage = 0;
    updateModeLink();
    render();
  });
  updateModeLink();
  render();
  if (selectedQueues.size) {
    if (dayRefresh) dayRefresh.disabled = true;
    resetDaily("O CDR disponível é geral. O resultado de uma fila não é informado.");
  }
  if (tv) {
    window.setInterval(() => {
      if (teamPageCount === 1 && queuePageCount === 1) return;
      teamPage = (teamPage + 1) % teamPageCount;
      queuePage = (queuePage + 1) % queuePageCount;
      render();
    }, 12000);
    window.addEventListener("resize", render);
  }
  filters.forEach(filter => filter.addEventListener("click", () => {
    selectedState = filter.dataset.overviewFilter;
    teamPage = 0;
    render();
  }));
  dayRefresh?.addEventListener("click", loadDaily);
})();
