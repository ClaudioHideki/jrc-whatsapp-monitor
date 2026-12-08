// Helpers adapted from the supplied site/TV presentation model.
export function count(value) {
  return Number.isSafeInteger(value) && value >= 0 ? value : null;
}

export function filteredRows(rows, search, state, stateOf) {
  const term = search.trim().toLocaleLowerCase("pt-BR");
  return rows.filter(row =>
    (!state || (state === "connected" ? row.registered === true : stateOf(row) === state)) &&
    (!term || [row.name, row.extension].some(value => String(value ?? "").toLocaleLowerCase("pt-BR").includes(term)))
  );
}

export function pages(rows, size) {
  return Array.from({ length: Math.max(1, Math.ceil(rows.length / size)) },
    (_, index) => rows.slice(index * size, (index + 1) * size));
}

const operationalPriority = new Map([
  ["in_call", 0], ["ringing", 1], ["available", 2], ["busy", 3], ["registered", 4],
]);

export function overviewRows(rows, search, state, stateOf, tv = false) {
  const matching = filteredRows(rows, search, state === "operational" ? "" : state, stateOf);
  const visible = state === "operational"
    ? matching.filter(row => operationalPriority.has(stateOf(row)))
    : matching;
  return tv ? visible.sort((a, b) =>
    (operationalPriority.get(stateOf(a)) ?? 5) - (operationalPriority.get(stateOf(b)) ?? 5)
  ) : visible;
}

// Preserve the original name in the title; shorten only trailing telephone groups.
export function compactQueueName(name) {
  const short = String(name).replace(/\s+\((?=[\d\s+()./-]*\d)[\d\s+()./-]+\)\s*$/, "").trim();
  return short || String(name);
}
