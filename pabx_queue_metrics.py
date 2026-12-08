"""Read-only PABX queue metrics. Unknown scope or units never become zeros."""
import re
import time
from datetime import datetime, timedelta, timezone

from pabx import PABXError, nonnegative_int, pages


def duration_seconds(value):
    # The documentation does not establish a unit for bare numeric TME/TTE.
    if not isinstance(value, str):
        return None
    m = re.fullmatch(r"(\d{1,5}):([0-5]\d):([0-5]\d)", value.strip())
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) if m else None


def confirmed_queues(queues, selected=()):
    if not isinstance(queues, list):
        return None
    by_code = {q['code']: q for q in queues if isinstance(q, dict) and isinstance(q.get('code'), str)}
    if len(by_code) != len(queues) or not by_code:
        return None
    wanted = set(selected) if selected else set(by_code)
    if not wanted <= set(by_code):
        return None
    result = [by_code[code] for code in sorted(wanted)]
    ids = [nonnegative_int(q.get('provider_id')) for q in result]
    if any(i is None or i == 0 for i in ids) or len(ids) != len(set(ids)):
        return None
    return result


def echoed_scope(values, queues, account):
    if not isinstance(values, list) or not values:
        return False
    names = {str(q['code']) for q in queues}
    ids = {str(q['provider_id']) for q in queues}
    found = []
    for v in values:
        if isinstance(v, dict):
            if v.get('accountcode') is not None and str(v['accountcode']).strip() != account:
                return False
            name, ident = v.get('name'), v.get('id')
            if name is not None and ident is not None:
                if not any(str(q['code']) == str(name) and str(q['provider_id']) == str(ident) for q in queues):
                    return False
            v = name if name is not None else ident
        if type(v) not in (int, str):
            return False
        found.append(str(v))
    return len(found) == len(queues) and set(found) in (names, ids)


def waiting_metrics(client, queues, selected=(), deadline=None):
    empty = {'waiting': None, 'longest_wait': None}
    scope = confirmed_queues(queues, selected)
    if scope is None:
        return empty
    account = client.config.account
    try:
        response = client.query('POST', 'dashboard-queue/search', params={'accountcode': account},
                                payload={'queue': [q['provider_id'] for q in scope]}, deadline=deadline)
        payload = response.get('payload')
        filters = payload.get('filters') if isinstance(payload, dict) else None
        if response.get('status') != 'success' or not isinstance(filters, dict):
            return empty
        if payload.get('status') != 'ok' or not echoed_scope(filters.get('queues'), scope, account):
            return empty
        if filters.get('accountcode') is not None and str(filters['accountcode']).strip() != account:
            return empty
        if 'totalQueues' in response and nonnegative_int(response['totalQueues']) != len(scope):
            return empty
        waiting = nonnegative_int(response.get('waitingCalls'))
        # A positive longest wait is not documented. Never substitute call duration or qtimeout.
        return {'waiting': waiting, 'longest_wait': 0 if waiting == 0 else None}
    except PABXError:
        return empty


def reported_day(value):
    if isinstance(value, str):
        for fmt in ('%Y-%m-%d', '%d-%m-%Y'):
            try:
                parsed = datetime.strptime(value, fmt)
            except ValueError:
                continue
            if parsed.strftime(fmt) == value:
                return parsed.date().isoformat()
    return None


def report_rows(client, kind, scope, day, single, deadline, end=None):
    end = end or day
    params = {'r_tp': kind, 'di': day, 'df': end}
    if single:
        params['fila'] = scope[0]['code']
    response = client.query('POST', 'relatorio-fila/search', params=params, deadline=deadline)
    if response.get('tipo') != kind or not echoed_scope(response.get('filas'), scope, client.config.account):
        return None
    rows = response.get('dados')
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return None
    result = []
    for row in rows:
        normal = {str(k).casefold(): v for k, v in row.items()}
        if len(normal) != len(row):
            return None
        if normal.get('accountcode') is not None and str(normal['accountcode']).strip() != client.config.account:
            return None
        if normal.get('fila') is not None and (not single or str(normal['fila']) != scope[0]['code']):
            return None
        if any(normal.get(field) is not None and not day <= (reported_day(normal[field]) or "") <= end
               for field in ('data', 'dia')):
            return None
        result.append(normal)
    return result


def volume_abandoned(rows, day):
    """The real vc response groups the account's rows by day and hourly bucket."""
    if rows is None or not rows:
        return None
    local_day = datetime.strptime(day, "%Y-%m-%d").strftime("%d-%m-%Y")
    hours = set()
    values = []
    for row in rows:
        hour = row.get('tempo')
        if len(rows) > 1 or hour is not None:
            if row.get('dia') not in (day, local_day) or not isinstance(hour, str):
                return None
            if not re.fullmatch(r'(?:[01][0-9]|2[0-3]):00', hour) or hour in hours:
                return None
            hours.add(hour)
        value = nonnegative_int(row.get('abandonadas'))
        total = nonnegative_int(row.get('total'))
        answered = nonnegative_int(row.get('atendidas'))
        if value is None or (total is not None and value > total):
            return None
        if total is not None and answered is not None and value + answered > total:
            return None
        values.append(value)
    return sum(values)


def abandoned_by_queue(rows, scope):
    """vcab returns quantidade per queue, not abandonadas per hour."""
    if rows is None or not rows:
        return None
    seen = set()
    values = []
    for row in rows:
        name = row.get('queuename')
        matches = [q['code'] for q in scope if isinstance(name, str)
                   and name in (q['code'], q.get('name'))]
        if len(matches) != 1 or matches[0] in seen:
            return None
        count = nonnegative_int(row.get('quantidade'))
        if count is None:
            return None
        seen.add(matches[0])
        values.append(count)
    return sum(values)


def confirmed_abandoned(volume, abandoned, scope, day):
    vc = volume_abandoned(volume, day)
    vcab = abandoned_by_queue(abandoned, scope)
    if vc is not None and vcab is not None and vc != vcab:
        return None
    if vc is not None:
        return vc
    if vcab is not None:
        return vcab
    # Empty confirmed reports mean no records returned by the queue report;
    # they do not assert that no calls occurred outside the reported scope.
    if volume == [] and abandoned == []:
        return 0
    return None


def rounded_average(total, count):
    return (2 * total + count) // (2 * count) if count else None


def performance_volume(rows, start, end):
    if rows is None:
        return None
    buckets = set()
    totals = dict.fromkeys(('total', 'atendidas', 'abandonadas'), 0)
    for row in rows:
        hour = row.get('tempo')
        if hour is not None or len(rows) > 1:
            day = reported_day(row.get('dia'))
            if day is None and start == end and row.get('dia') is None:
                day = start
            bucket = (day, hour)
            if (day is None or not start <= day <= end or not isinstance(hour, str)
                    or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):00', hour) or bucket in buckets):
                return None
            buckets.add(bucket)
        total, answered, abandoned = (nonnegative_int(row.get(field)) for field in totals)
        if None in (total, answered, abandoned) or answered + abandoned > total:
            return None
        for field, value in zip(totals, (total, answered, abandoned)):
            totals[field] += value
    return totals


def performance_agents(rows, people, aliases):
    if rows is None:
        return None, 0
    grouped = {}
    unmatched = 0
    for row in rows:
        value = row.get('agent')
        identifier = re.sub(r'^(?:PJSIP|SIP)/', '', str(value).strip(), flags=re.I) if type(value) in (str, int) else ""
        extension = aliases.get(identifier)
        if extension not in people:
            unmatched += 1
            continue
        grouped.setdefault(extension, []).append(row)
    agents = []
    for extension, matches in grouped.items():
        if len(matches) != 1:
            unmatched += len(matches)
            continue
        row = matches[0]
        count = nonnegative_int(row.get('qtd_chamadas'))
        mean, total = agent_times([row])
        agents.append(dict(
            extension=extension, name=people[extension]['name'], calls=count,
            mean=mean, total=total,
        ))
    return sorted(agents, key=lambda row: (row['calls'] is None, -(row['calls'] or 0), int(row['extension']))), unmatched


def performance_report(client, queues, selected, start, end, people, aliases, stop):
    scope = confirmed_queues(queues, (selected,) if selected else ())
    if scope is None:
        raise PABXError('scope_mismatch')
    deadline = time.monotonic() + 24
    reports = {}
    for kind in ('vc', 'tf', 'ted'):
        if stop.is_set():
            raise PABXError('config_changed')
        try:
            reports[kind] = report_rows(client, kind, scope, start, bool(selected), deadline, end=end)
        except PABXError as error:
            if error.code in ('forbidden', 'token_rejected', 'credentials', 'scope_mismatch'):
                raise
            reports[kind] = None
    volume = performance_volume(reports['vc'], start, end)
    agents, unmatched = performance_agents(reports['tf'], people, aliases)
    wait_rows = reports['ted']
    wait = wait_rows[0] if wait_rows and len(wait_rows) == 1 else {}
    # A single row tagged with a day is insufficient for a multi-day average.
    if start != end and (wait.get('dia') is not None or wait.get('data') is not None):
        wait = {}
    average_wait, total_wait = (duration_seconds(wait.get(metric)) for metric in ('tme', 'tte'))
    wait_source = 'ted' if average_wait is not None or total_wait is not None else None
    if start == end and volume and volume['total'] > 0 and wait_source is None and not stop.is_set():
        try:
            details = detailed_queue_rows(client, scope, start, bool(selected), deadline)
        except PABXError:
            details = None
        confirmed = detailed_wait_metrics(details, reports['vc'], scope, start)
        if confirmed is not None:
            average_wait, total_wait = confirmed['average_wait'], confirmed['total_wait']
            wait_source = 'all'
    waiting = None if stop.is_set() else waiting_metrics(client, queues, (selected,) if selected else (), deadline)['waiting']
    return {
        'volume': volume, 'agents': agents, 'unmatched': unmatched,
        'waiting': waiting,
        'average_wait': average_wait, 'total_wait': total_wait, 'wait_source': wait_source,
        'average_handle': duration_seconds(wait.get('tma')),
        'total_handle': duration_seconds(wait.get('tta')),
    }


def agent_times(rows):
    """tf groups reported talk time by agent. Never average the agent averages."""
    if rows is None:
        return None, None
    seen = set()
    total, calls = 0, 0
    average_confirmed = True
    for row in rows:
        agent = row.get('agent')
        if type(agent) not in (str, int) or not str(agent).strip():
            return None, None
        agent = str(agent).strip()
        if agent in seen:
            return None, None
        seen.add(agent)
        count = nonnegative_int(row.get('qtd_chamadas'))
        duration = duration_seconds(row.get('tta'))
        mean = duration_seconds(row.get('tma'))
        if duration is None or (count == 0 and duration != 0):
            return None, None
        total += duration
        if count is None:
            average_confirmed = False
            continue
        calls += count
        if count and (mean is None or abs(mean - rounded_average(duration, count)) > 1):
            average_confirmed = False
    return (rounded_average(total, calls) if average_confirmed else None), total


def abandoned_wait_times(rows, scope, count):
    """vcab timings describe abandoned calls only, not all queue calls."""
    if rows is None or count is None:
        return None, None
    if not rows:
        return (None, 0) if count == 0 else (None, None)
    if abandoned_by_queue(rows, scope) != count:
        return None, None
    total = 0
    average_confirmed = True
    for row in rows:
        quantity = nonnegative_int(row.get('quantidade'))
        duration = duration_seconds(row.get('tte'))
        mean = duration_seconds(row.get('tme'))
        if duration is None or (quantity == 0 and duration != 0):
            return None, None
        total += duration
        if quantity and (mean is None or abs(mean - rounded_average(duration, quantity)) > 1):
            average_confirmed = False
    return (rounded_average(total, count) if average_confirmed else None), total


def detailed_queue_rows(client, scope, day, single, deadline, end=None):
    params = {'r_tp': 'all', 'di': day, 'df': end or day, 'paginacao': 50}
    if single:
        params['fila'] = scope[0]['code']

    def fetch(page):
        response = client.query('POST', 'relatorio-fila/search',
                                params=dict(params, page=page), deadline=deadline)
        if response.get('tipo') != 'all' or not echoed_scope(
                response.get('filas'), scope, client.config.account):
            raise PABXError('scope_mismatch')
        result = response.get('dados')
        if isinstance(result, dict) and isinstance(result.get('data'), list):
            for row in result['data']:
                if isinstance(row, dict) and row.get('accountcode') is not None and str(row['accountcode']).strip() != client.config.account:
                    raise PABXError('scope_mismatch')
        return result

    return pages(fetch, limit=20)


def detailed_wait_metrics(rows, volume, scope, day):
    """Use detailed terminal events only when the full population reconciles."""
    if rows is None or volume is None:
        return None
    if not rows and not volume:
        return {'queue_wait_count': 0, 'total_wait': 0, 'average_wait': None}
    if not rows or not volume or volume_abandoned(volume, day) is None:
        return None
    expected = [tuple(nonnegative_int(r.get(k)) for k in
                      ('total', 'atendidas', 'abandonadas')) for r in volume]
    if any(any(v is None for v in values) or values[0] != values[1] + values[2]
           for values in expected):
        return None
    expected_total, expected_answered, expected_abandoned = map(sum, zip(*expected))
    if len(rows) != expected_total:
        return None
    local_day = datetime.strptime(day, '%Y-%m-%d').strftime('%d-%m-%Y')
    seen = set()
    holds = []
    per_hour = {}
    abandoned = answered = 0
    for row in rows:
        queue = row.get('fila')
        matches = [q['code'] for q in scope if type(queue) in (str, int)
                   and str(queue) in (q['code'], q.get('name'), str(q.get('provider_id')))]
        callid = row.get('callid')
        if len(matches) != 1 or type(callid) not in (str, int) or not str(callid).strip():
            return None
        identity = (matches[0], str(callid))
        if identity in seen:
            return None
        seen.add(identity)
        event = str(row.get('event', '')).strip().upper()
        if event == 'ABANDON':
            abandoned += 1
        elif event in ('COMPLETECALLER', 'COMPLETEAGENT'):
            answered += 1
        else:
            return None
        hold = nonnegative_int(row.get('holdtime'))
        if hold is None:
            return None
        stamp = row.get('tempo')
        match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}|\d{2}-\d{2}-\d{4})[ T]([01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?', stamp) if isinstance(stamp, str) else None
        if not match or match[1] not in (day, local_day):
            return None
        holds.append(hold)
        per_hour.setdefault(int(match[2]), []).append(hold)
    if (answered, abandoned) != (expected_answered, expected_abandoned):
        return None
    return {'queue_wait_count': len(holds), 'total_wait': sum(holds),
            'average_wait': rounded_average(sum(holds), len(holds)),
            'hourly_wait': [rounded_average(sum(per_hour[h]), len(per_hour[h]))
                            if h in per_hour else None for h in range(24)],
            'wait_source': 'all'}


def daily_metrics(client, queues, selected=()):
    empty = {'abandoned': None, 'average_wait': None, 'total_wait': None,
             'average_handle': None, 'total_handle': None, 'hourly_wait': [None] * 24,
             'abandoned_average_wait': None, 'abandoned_total_wait': None,
             'queue_wait_count': None, 'wait_source': None, 'volume': None, 'talk_total': None}
    scope = confirmed_queues(queues, selected)
    if scope is None or (len(scope) != len(queues) and len(scope) != 1):
        return empty
    day = datetime.now(timezone(timedelta(hours=-3))).date().isoformat()
    single = len(scope) == 1
    deadline = time.monotonic() + 45
    reports = {}
    # Query the working reports before the endpoints that may fail or time out.
    for kind in ('vc', 'vcab', 'tf', 'all', 'ted', 'teh'):
        try:
            if kind == 'all':
                details = detailed_queue_rows(client, scope, day, single, deadline)
                confirmed = detailed_wait_metrics(details, reports.get('vc'), scope, day)
                if confirmed is not None and (
                        confirmed['queue_wait_count'] != 0 or reports.get('vcab') == []):
                    empty.update(confirmed)
                continue
            if kind in ('ted', 'teh') and empty['queue_wait_count'] is not None:
                continue
            rows = report_rows(client, kind, scope, day, single, deadline)
        except PABXError:
            continue
        if kind in ('vc', 'vcab', 'tf'):
            reports[kind] = rows
            continue
        if rows is None:
            continue
        if kind == 'ted' and len(rows) == 1:
            for key, field in (('average_wait', 'tme'), ('total_wait', 'tte'),
                               ('average_handle', 'tma'), ('total_handle', 'tta')):
                empty[key] = duration_seconds(rows[0].get(field))
            if empty['average_wait'] is not None or empty['total_wait'] is not None:
                empty['wait_source'] = 'ted'
        elif kind == 'teh':
            hours = {}
            for row in rows:
                raw = row.get('hora')
                match = re.fullmatch(r'([01]?\d|2[0-3])(?::00(?::00)?)?', str(raw))
                hour = int(match[1]) if match else None
                if hour is None or hour in hours:
                    hours = {}
                    break
                hours[hour] = duration_seconds(row.get('tme'))
            empty['hourly_wait'] = [hours.get(h) for h in range(24)]
    empty['abandoned'] = confirmed_abandoned(reports.get('vc'), reports.get('vcab'), scope, day)
    average, total = agent_times(reports.get('tf'))
    # An empty tf report is a reported zero total only when vc independently
    # confirms no attended queue records (including a valid empty response).
    volume = reports.get('vc')
    empty['volume'] = performance_volume(volume, day, day)
    if reports.get('tf') == [] and not (volume == [] or (
            volume and volume_abandoned(volume, day) is not None and
            all(nonnegative_int(row.get('atendidas')) == 0 for row in volume))):
        total = None
    empty['talk_total'] = total
    if empty['average_handle'] is None:
        empty['average_handle'] = average
    if empty['total_handle'] is None:
        empty['total_handle'] = total
    avg_ab, total_ab = abandoned_wait_times(reports.get('vcab'), scope, empty['abandoned'])
    empty['abandoned_average_wait'], empty['abandoned_total_wait'] = avg_ab, total_ab
    return empty
