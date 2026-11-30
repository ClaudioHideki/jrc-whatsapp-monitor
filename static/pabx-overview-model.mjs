// Helpers adapted from the supplied site/TV presentation model.
export function count(value) {
  return Number.isSafeInteger(value) && value >= 0 ? value : null;
}

export function filteredRows(rows, search, state, stateOf) {
  const term = search.trim().toLocaleLowerCase("pt-BR");
  return rows.filter(row =>
    (!state || stateOf(row) === state) &&
    (!term || [row.name, row.extension].some(value => String(value ?? "").toLocaleLowerCase("pt-BR").includes(term)))
  );
}

export function pages(rows, size) {
  return Array.from({ length: Math.max(1, Math.ceil(rows.length / size)) },
    (_, index) => rows.slice(index * size, (index + 1) * size));
}
