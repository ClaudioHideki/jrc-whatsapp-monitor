import re
from collections import Counter


def paginate(rows, page, per_page):
    pages = max(1, (len(rows) + per_page - 1) // per_page)
    current = min(pages, max(1, page))
    start = (current - 1) * per_page
    return {"rows": rows[start:start + per_page], "current": current, "pages": pages, "total": len(rows)}


TV_OVERVIEW_STATES = {
    "in_call": ("Em ligação", "blue"), "available": ("Disponível", "good"),
    "ringing": ("Tocando", "warn"), "busy": ("Ocupado", "orange"),
    "registered": ("Registrado", "blue"), "unregistered": ("Desconectado", "neutral"),
    "unknown": ("Estado indefinido", "neutral"),
}
TV_PRIORITY = {state: index for index, state in enumerate(
    ("in_call", "ringing", "available", "busy", "registered"))}


def tv_state(row):
    if row.get("in_call") is True:
        return "in_call"
    if row.get("status") == "unknown" and row.get("registered") is False:
        return "unregistered"
    return row.get("status") if row.get("status") in TV_OVERVIEW_STATES else "unknown"


def performance_live_context(snapshot, queue, extension):
    if snapshot.get("state") != "connected" or snapshot.get("stale"):
        return None
    data = snapshot.get("data") or {}
    queues = [item for item in data.get("queues", []) if not queue or item["code"] == queue]
    names = {item["code"]: item["name"] for item in queues}
    team = [
        dict(row, display_state=TV_OVERVIEW_STATES[tv_state(row)])
        for row in data.get("extensions", [])
        if (not extension or row["extension"] == extension)
        and (not queue or any(item["code"] in names for item in row["queues"]))
    ]
    team.sort(key=lambda row: TV_PRIORITY.get(tv_state(row), len(TV_PRIORITY)))
    queue_rows = []
    pauses = []
    for item in queues:
        members = item["members"]
        members_reported = item.get("members_reported") or bool(members)
        linked = {member["extension"] for member in members if member["extension"]}
        active = None
        if (members_reported and item["monitored"] and len(linked) == len(members)
                and all(member["in_call"] is not None for member in members)):
            active = sum(member["in_call"] is True for member in members)
        queue_rows.append({"code": item["code"], "name": item["name"],
                           "members": len(members) if members_reported else None, "in_call": active,
                           "people": [member for member in members if not extension or member["extension"] == extension]})
        for member in members:
            if member["paused"] is True and (not extension or member["extension"] == extension):
                pauses.append(dict(name=member["name"], extension=member["extension"], queue=item["name"]))
    return dict(team=team, queues=queue_rows, pauses=pauses)


def compact_queue(name):
    return re.sub(r"\s+\((?=[\d\s+()./-]*\d)[\d\s+()./-]+\)\s*$", "", name).strip() or name


def summarize_tv_cdr(rows):
    # As on the site, count CDR records, not deduplicated calls.
    inbound = [row for row in rows if row.get("direction", "").strip().casefold() == "entrada"]
    hours = [0] * 24
    missing_hour = 0
    for row in inbound:
        match = re.search(r"[T ]([01]\d|2[0-3]):[0-5]\d", row.get("date", ""))
        if match:
            hours[int(match[1])] += 1
        else:
            missing_hour += 1
    answered = [row for row in inbound if row.get("status", "").strip().casefold() == "atendida"]
    values = [row.get("answer_seconds") for row in answered]
    total = sum(values) if all(type(n) is int and n >= 0 for n in values) else None
    mean = (2 * total + len(values)) // (2 * len(values)) if total is not None and values else None
    return {"received_today": len(inbound), "answered_today": len(answered),
            "records_today": len(rows),
            "records_by_extension": dict(Counter(row["extension"] for row in rows if row.get("extension"))),
            "cdr_average_handle": mean, "cdr_total_handle": total,
            "received_hours": hours, "missing_hour": missing_hour}


def tv_metric_value(value, duration=False):
    if type(value) is not int or value < 0:
        return None
    if duration:
        return f"{value // 3600:02d}:{value // 60 % 60:02d}:{value % 60:02d}"
    return str(value)


# Same HOYA labels for both views. Source names identify PABX data that can support them.
HOYA_GROUPS = (
    ("Voz", "Em atendimento", "voice", True),
    ("Voz", "No período", "voice", False),
    ("WhatsApp / Chat", "Em atendimento", "digital", True),
    ("WhatsApp / Chat", "No período", "digital", False),
)
HOYA_LIVE = (
    ("conversation", "Em conversação", "blue", "extensions_in_call", False),
    ("waiting", "Aguardando", "warn", "waiting", False),
    ("handling", "Em atendimento", "blue", "", False),
)
HOYA_PERIOD = (
    ("records", "Registros", "blue", "records_today", False),
    ("users", "Usuários", "good", "", False),
    ("campaigns", "Campanhas", "blue", "", False),
    ("queue_mean", "Fila média", "warn", "average_wait", True),
    ("talk_wrap", "Fala + pós", "good", "", True),
)


def hoya_overview_groups(values=None):
    values = values or {}
    return [
        dict(channel=channel, title=title, mode=mode, live=live,
             cards=[dict(key=key, label=label, tone=tone, source=source if mode == "voice" else "",
                         duration=duration, value=tv_metric_value(values.get(source), duration)
                         if mode == "voice" else None)
                    for key, label, tone, source, duration in (HOYA_LIVE if live else HOYA_PERIOD)])
        for channel, title, mode, live in HOYA_GROUPS
    ]


def hoya_management(report, waiting, queue_count):
    volume = report.get("volume") or {}
    total = volume.get("total")
    abandoned = report.get("abandoned")
    rate = (f"{100 * abandoned / total:.1f}".replace(".", ",") + "%"
            if total and abandoned is not None and abandoned == volume.get("abandonadas") else None)
    return [
        ("Resultados do período", [
            ("Registros no período", tv_metric_value(report.get("records_today"))),
            ("Usuários identificados", None), ("Média de fala + pós", None),
            ("Fila média informada", tv_metric_value(report.get("average_wait"), True)),
        ]),
        ("Filas na coleta", [
            ("Em fila", tv_metric_value(waiting.get("waiting"))), ("Em atendimento", None),
            ("Filas carregadas", tv_metric_value(queue_count)), ("Filas com base para SLA", None),
            ("Filas abaixo da meta", None),
        ]),
        ("Pausas no período", [
            ("Intervalos por endpoint", None), ("Usuários identificados", None),
            ("Endpoints identificados", None), ("Tempo identificado", None),
        ]),
        ("Indicadores gerenciais", [
            ("SLA do dia", None), ("TMA oficial", None),
            ("Taxa de abandono nas filas", rate), ("Taxa de transferências", None),
        ]),
    ]


def tv_chart(values, duration=False):
    if not isinstance(values, list) or len(values) != 24:
        return []
    valid = [v for v in values if type(v) is int and v >= 0]
    if not valid:
        return []
    maximum = max(1, *valid)
    return [{"hour": f"{i:02d}h", "value": tv_metric_value(v, duration),
             "height": int(100 * v / maximum) if type(v) is int and v >= 0 else 0}
            for i, v in enumerate(values)]


def tv_overview_context(data, selected, search, state, report, live, waiting=None):
    queues = data.get("queues", []) if live else []
    known = {q["code"] for q in queues}
    selected = tuple(dict.fromkeys(selected))
    invalid = bool(live and not set(selected) <= known)
    scoped = bool(selected)
    rows = [row for row in (data.get("extensions", []) if live and not invalid else [])
            if not scoped or any(q["code"] in selected for q in row.get("queues", []))]
    indicators = data.get("indicators", {}) if live and not invalid else {}
    counts = {"operational": sum(tv_state(row) in TV_PRIORITY for row in rows),
              "all": len(rows),
              "connected": sum(row.get("registered") is True for row in rows),
              "available": sum(tv_state(row) == "available" for row in rows),
              "in_call": sum(tv_state(row) == "in_call" for row in rows)}
    if state not in counts:
        state = "operational"
    term = search.casefold()
    roster = [dict(row, display_state=TV_OVERVIEW_STATES[tv_state(row)],
                   queue_label=", ".join(compact_queue(q["name"]) for q in row.get("queues", [])))
              for row in rows if (state == "all" or (state == "connected" and row.get("registered") is True)
                      or (state == "operational" and tv_state(row) in TV_PRIORITY) or tv_state(row) == state)
              and (not term or term in (row.get("extension", "") + " " + row.get("name", "")).casefold())]
    roster.sort(key=lambda row: TV_PRIORITY.get(tv_state(row), 5))
    queue_cards = []
    waiting_count = (waiting or {}).get("waiting") if live and not invalid else None
    for q in queues:
        if invalid or (scoped and q["code"] not in selected):
            continue
        members = q.get("members", [])
        queue_cards.append(dict(q, compact_name=compact_queue(q["name"]),
            waiting=waiting_count if len(selected) == 1 or len(queues) == 1 else None,
            active=sum(m.get("in_call") is True for m in members) if any(m.get("in_call") is not None for m in members) else None,
            members=[dict(m, display_state=("Pausado", "warn") if m.get("paused") is True
                          else TV_OVERVIEW_STATES[tv_state(m)]) for m in members]))
    report = report if live and not invalid else {}
    metrics = []
    for key, title, tone, duration in [
        ("extensions_in_call", "Em ligação", "blue", False),
        ("available", "Disponíveis", "good", False),
        ("received_today", "Recebidas hoje", "blue", False),
        ("answered_today", "Atendidas hoje", "good", False),
        ("abandoned", "Abandonadas hoje", "error", False),
        ("average_wait", "Espera média", "warn", True),
        ("total_wait", "Tempo total de espera", "warn", True),
        ("average_handle", "Tempo médio de atendimento", "violet", True),
        ("total_handle", "Tempo total de atendimento", "violet", True),
    ]:
        primary = key in ("extensions_in_call", "available")
        if primary:
            value = indicators.get(key)
            if value is not None and scoped:
                value = counts["in_call" if key == "extensions_in_call" else "available"]
        elif not scoped and key in ("average_handle", "total_handle"):
            value = report.get("cdr_" + key)
        else:
            value = None if scoped and key in ("received_today", "answered_today") else report.get(key)
        value = tv_metric_value(value, duration)
        source = "" if primary else (
            "CDR de entrada" if key in ("received_today", "answered_today")
            or (not scoped and key in ("average_handle", "total_handle")) else "Filas")
        if value is None:
            if not live or invalid:
                source = "Sem coleta válida"
            elif key == "average_wait" and report.get("queue_wait_count") == 0:
                source = "Sem registros de fila"
            elif key == "average_handle" and not scoped and report.get("answered_today") == 0:
                source = "Sem atendimentos"
            elif scoped and key in ("received_today", "answered_today"):
                source = "CDR geral, sem filtro por fila"
            else:
                source = "Sem dado confirmado"
        metrics.append({"key": key, "title": title, "tone": tone, "value": value if value is not None else "—", "source": source})
    voice = {
        "extensions_in_call": (counts["in_call"] if scoped else indicators["extensions_in_call"])
        if indicators.get("extensions_in_call") is not None else None,
        "waiting": waiting_count, "average_wait": report.get("average_wait"),
        "records_today": (report.get("volume") or {}).get("total") if scoped else report.get("records_today"),
    }
    return {"live": live, "invalid": invalid, "selected": selected, "search": search, "state": state,
            "counts": counts, "roster": roster, "queues": queues, "queue_cards": queue_cards,
            "hoya_groups": hoya_overview_groups(voice),
            "records_by_extension": report.get("records_by_extension") if not scoped else None,
            "metrics": metrics, "received": None if scoped else tv_metric_value(report.get("received_today")),
            "answered": None if scoped else tv_metric_value(report.get("answered_today")),
            "received_chart": [] if scoped else tv_chart(report.get("received_hours")),
            "wait_chart": tv_chart(report.get("hourly_wait"), True),
            "wait_chart_title": "Espera média por hora · eventos de fila" if report.get("wait_source") == "all"
                               else "Espera média por hora · filas",
            "missing_hour": report.get("missing_hour", 0)}
