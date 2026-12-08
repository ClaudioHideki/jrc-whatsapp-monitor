"""Read-only evidence used to identify possible callbacks."""
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone


BRAZIL_TIME = timezone(timedelta(hours=-3))
ANSWERED = {"ANSWERED", "ATENDIDA"}
MISSED = {
    "NO ANSWER": "Não atendida", "NAO ATENDIDA": "Não atendida",
    "ABANDON": "Abandonada", "ABANDONADA": "Abandonada",
    "BUSY": "Ocupada", "OCUPADA": "Ocupada",
}


def normalized(value):
    if not isinstance(value, str):
        return ""
    decomposed = unicodedata.normalize("NFKD", value.upper().replace("_", " "))
    return " ".join("".join(char for char in decomposed if not unicodedata.combining(char)).split())


def phone_number(value):
    if type(value) not in (str, int):
        return None
    text = str(value).strip()
    if not 8 <= len(text) <= 32 or not re.fullmatch(r"\+?[0-9(). -]+", text):
        return None
    digits = re.sub(r"[^0-9]", "", text)
    if not 8 <= len(digits) <= 15:
        return None
    if not text.startswith("+") and re.fullmatch(r"[1-9][1-9](?:[2-5][0-9]{7}|9[0-9]{8})", digits):
        return "55" + digits
    return digits


def timestamp(value, queue=False):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if len(value) < 16:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        if not queue:
            return None
        try:
            parsed = datetime.strptime(value, "%d-%m-%Y %H:%M:%S" if len(value) == 19 else "%d-%m-%Y %H:%M")
        except ValueError:
            return None
    return parsed.astimezone(BRAZIL_TIME) if parsed.tzinfo else parsed.replace(tzinfo=BRAZIL_TIME)


def call_id(value):
    return str(value).strip() if type(value) in (str, int) and 0 < len(str(value).strip()) <= 150 else ""


def queues_by_call(rows, queues):
    names = defaultdict(set)
    for queue in queues:
        for value in (queue["code"], queue["name"], queue.get("provider_id")):
            if value not in (None, ""):
                names[str(value)].add(queue["code"])
    matches = defaultdict(set)
    for row in rows:
        queue = row.get("fila")
        if type(queue) not in (str, int) or len(names.get(str(queue), ())) != 1:
            continue
        key = call_id(row.get("callid"))
        when = timestamp(row.get("tempo"), queue=True)
        if key and when:
            matches[(key, when.date())].update(names[str(queue)])
    return {key: next(iter(codes)) for key, codes in matches.items() if len(codes) == 1}


def callback_candidates(rows, queue_index, people, resolve_target, start, end, observed_at, selected_queue, selected_extension):
    contacts = {}
    declined = defaultdict(dict)
    attempts = {}
    for row in rows:
        when = timestamp(row.get("calldate") or row.get("start"))
        if when is None or when > observed_at or when.date() < start:
            continue
        side = normalized(row.get("direcao") or row.get("tipo"))
        inbound = side in ("ENTRADA", "IN")
        if not inbound and side not in ("SAIDA", "OUT"):
            continue
        number = phone_number(row.get("origem" if inbound else "destino"))
        if not number:
            continue
        identifier = call_id(row.get("uniqueid"))
        status = normalized(row.get("status") or row.get("disposition"))
        if status in ANSWERED:
            if number not in contacts or when > contacts[number][0]:
                contacts[number] = (when, set())
            if identifier and when == contacts[number][0]:
                contacts[number][1].add(identifier)
            continue
        if not inbound:
            if status and (number not in attempts or when > attempts[number]):
                attempts[number] = when
            continue
        if status not in MISSED or when.date() > end:
            continue
        queue = queue_index.get((identifier, when.date()), "")
        extension = resolve_target(row)
        if extension not in people:
            extension = ""
        if (selected_queue and selected_queue != queue) or (selected_extension and selected_extension != extension):
            continue
        # One entry for exact duplicate CDR legs. Different phones are never compared by their suffix.
        row_key = (when, identifier)
        previous = declined[number].get(row_key)
        if previous is not None and previous["extension"] != extension:
            extension = ""
        declined[number][row_key] = {
            "when": when, "queue": queue, "extension": extension,
            "person": people.get(extension, {}).get("name", ""), "status": MISSED[status],
        }

    pending = []
    for number, missed in declined.items():
        contact = contacts.get(number)
        entries = [
            row for (when, identifier), row in missed.items()
            if contact is None or when > contact[0] or (when == contact[0] and identifier not in contact[1])
        ]
        if not entries:
            continue
        latest = max(entries, key=lambda row: row["when"])
        attempt = attempts.get(number)
        pending.append({
            **latest, "number": number, "masked": "••••" + number[-4:],
            "missed": len(entries), "attempt": attempt if attempt and attempt > latest["when"] else None,
        })
    return sorted(pending, key=lambda row: row["when"], reverse=True)
