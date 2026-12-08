import csv
import io
import os
import re
import secrets
import subprocess
import threading
from collections import Counter
from contextlib import ExitStack, closing
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from itertools import chain
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

import requests
from flask import Blueprint, Response, flash, jsonify, redirect, render_template, request, session, url_for
from imageio_ffmpeg import get_ffmpeg_exe

from pabx import PABXError
from pabx_callbacks import BRAZIL_TIME
from pabx_queue_metrics import daily_metrics
from pabx_store import PABXProfile, PABXService
from tv_views import hoya_management, hoya_overview_groups, paginate, performance_live_context, tv_metric_value, tv_overview_context


ERROR_STATUS = {
    "disabled": 503,
    "scope_pending": 503,
    "configuration": 503,
    "storage_setup": 503,
    "storage_failure": 503,
    "collector_busy": 503,
    "cdr_disabled": 403,
    "forbidden": 403,
    "scope_mismatch": 403,
    "filters": 400,
    "history_extension": 400,
    "page_limit": 422,
    "history_busy": 409,
    "report_busy": 409,
    "callback_queue_unavailable": 503,
    "config_changed": 409,
    "connection_busy": 409,
    "connection_fields": 400,
    "http_origin": 400,
    "http_read_only": 403,
    "csrf": 403,
    "recording_missing": 404,
    "recording_range": 416,
    "recording_selection": 400,
    "recording_busy": 409,
    "timeout": 504,
    "unavailable": 503,
}

WAV_TYPES = frozenset(("audio/wav", "audio/x-wav", "audio/wave"))
MAX_ZIP_RECORDINGS = 1000
MAX_ZIP_REQUEST_BYTES = 96000
MAX_ZIP_AUDIO_BYTES = 256 * 1024 * 1024
RECORDING_EXTENSIONS = {
    **dict.fromkeys(WAV_TYPES, "wav"),
    "audio/mpeg": "mp3",
    "audio/ogg": "ogg",
    "audio/mp4": "m4a",
}

ADMIN_MESSAGES = {
    "storage_setup": "Configure a chave de criptografia do PABX e o caminho do banco no servidor.",
    "storage_failure": "Não foi possível acessar a configuração. Verifique o banco e a chave no servidor.",
    "collector_busy": "Outra instância do monitor está usando o mesmo banco do PABX.",
    "configuration": "Defina uma senha de acesso exclusiva e uma SECRET_KEY forte para o monitor.",
    "connection_fields": "Confira os campos obrigatórios, a URL do servidor e o intervalo de 5 a 3600 segundos.",
    "http_origin": "Use HTTPS ou o endereço HTTP autorizado no servidor do monitor.",
    "config_changed": "A configuração foi alterada. Recarregue a página antes de continuar.",
    "connection_busy": "Já existe um teste de conexão em andamento.",
    "csrf": "A sessão do formulário expirou. Recarregue a página.",
    "credentials": "O PABX recusou as credenciais de login.",
    "token_expired": "O PABX entregou um token expirado.",
    "token_rejected": "O PABX recusou o token depois da renovação.",
    "forbidden": "A conta do PABX não tem permissão para consultar o painel de ramais.",
    "scope_mismatch": "A resposta do PABX contém dados fora do escopo configurado ou sem identificação.",
    "upstream_response": "O PABX respondeu com um formato inesperado.",
    "timeout": "O PABX não respondeu dentro do prazo.",
    "tls": "Não foi possível validar o certificado HTTPS do PABX.",
    "unavailable": "Não foi possível comunicar com o PABX.",
}


TV_EXTENSION_STATES = {
    "available": ("Livre", "good"), "in_call": ("Em ligação", "blue"), "ringing": ("Tocando", "warn"),
    "busy": ("Ocupado", "orange"), "registered": ("Registrado", "blue"),
    "unregistered": ("Não registrado", "error"), "unknown": ("Estado indefinido", "neutral"),
}


def matches_tv_extension(row, state):
    if state == "available":
        return row["status"] == state and not row["in_call"]
    if state == "in_call":
        return row["in_call"] is True
    if state == "registered":
        return row["registered"] is True
    return not state or row["status"] == state


def parse_history_filters(filters):
    if not isinstance(filters, dict):
        raise PABXError("filters")
    dates = (filters.get("start"), filters.get("end"))
    if any(not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) for value in dates):
        raise PABXError("filters")
    try:
        start, end = (date.fromisoformat(value) for value in dates)
    except ValueError:
        raise PABXError("filters") from None
    status, direction = filters.get("status", ""), filters.get("direction", "")
    recording_only = filters.get("recording_only", False)
    if (
        not 0 <= (end - start).days <= 30
        or not isinstance(recording_only, bool)
        or any(not isinstance(value, str) or len(value) > 150 for value in (status, direction))
    ):
        raise PABXError("filters")
    return start, end, status.casefold(), direction.casefold(), recording_only


def history_people(snapshot):
    if snapshot.get("state") != "connected" or snapshot.get("stale"):
        return {}
    people = {}
    for row in (snapshot.get("data") or {}).get("extensions", []):
        extension = row["extension"]
        if re.fullmatch(r"[0-9]{1,15}", extension):
            people[extension] = {"name": "", "queues": []} if extension in people else row
    return dict(sorted(people.items(), key=lambda item: (int(item[0]), item[0])))


def csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def cdr_csv(rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(("Data", "Identificador CDR", "Ocorrências do ID no período", "Origem", "Destino",
                     "Situação", "Direção", "Referência de gravação", "Pessoa", "Ramal", "Duração total (HH:MM:SS)"))
    for row in rows:
        fields = ("date", "uniqueid", "id_occurrences", "source", "destination", "status", "direction")
        writer.writerow([csv_cell(row[field]) for field in fields] + ["Sim" if row["recording"] else ""] + [csv_cell(row.get(k, "")) for k in ("person", "extension", "duration")])
    return Response(
        "\ufeff" + output.getvalue(), content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="pabx-cdr.csv"'},
    )


def transcode_wav(upstream, resources, strict=False):
    try:
        encoder = resources.enter_context(subprocess.Popen(
            [get_ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-protocol_whitelist", "pipe",
             "-f", "wav", "-i", "pipe:0",
             "-map", "0:a:0", "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "32k",
             "-write_xing", "0", "-f", "mp3", "pipe:1"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={name: os.environ[name] for name in ("SystemRoot", "WINDIR") if name in os.environ},
        ))
    except (OSError, RuntimeError):
        raise PABXError("recording_missing") from None

    def stop_encoder():
        if encoder.poll() is None:
            encoder.kill()

    resources.callback(stop_encoder)
    feed_failed = threading.Event()

    def feed():
        try:
            with encoder.stdin as input_stream:
                for chunk in upstream.iter_content(chunk_size=16 * 1024):
                    input_stream.write(chunk)
        except (OSError, requests.RequestException):
            feed_failed.set()

    def output():
        threading.Thread(target=feed, name="pabx-recording", daemon=True).start()
        yield from iter(lambda: encoder.stdout.read1(16 * 1024), b"")
        if strict and (encoder.wait() != 0 or feed_failed.is_set()):
            raise PABXError("recording_missing")

    return output()


def stream_recording(url, config, *, method="GET", requested_range=None, strict=False):
    headers = {"Accept-Encoding": "identity"}
    wav_path = unquote(urlsplit(url).path).lower().endswith(".wav")
    if requested_range is not None:
        if not re.fullmatch(r"bytes=(?:[0-9]{1,16}-[0-9]{0,16}|-[0-9]{1,16})", requested_range):
            raise PABXError("recording_range")
        if not wav_path:
            headers["Range"] = requested_range

    with ExitStack() as stack:
        client = stack.enter_context(requests.Session())
        client.trust_env = False
        try:
            upstream = stack.enter_context(client.request(
                method, url, headers=headers, stream=True, allow_redirects=False,
                timeout=config.timeout, verify=config.verify,
            ))
        except requests.Timeout:
            raise PABXError("timeout") from None
        except requests.RequestException:
            raise PABXError("unavailable") from None

        media = upstream.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if upstream.status_code == 416:
            raise PABXError("recording_range")
        if upstream.status_code not in (200, 206) or media not in RECORDING_EXTENSIONS:
            raise PABXError("recording_missing")

        response_headers = {
            "X-Content-Type-Options": "nosniff",
            "Cross-Origin-Resource-Policy": "same-origin",
        }
        if wav_path and media in WAV_TYPES:
            if upstream.status_code != 200:
                raise PABXError("recording_missing")
            # A byte range of the WAV cannot serve as a byte range of the converted MP3.
            body = transcode_wav(upstream, stack, strict) if method == "GET" else iter(())
            response = Response(body, content_type="audio/mpeg", headers=response_headers)
            response.call_on_close(stack.pop_all().close)
            return response

        if upstream.headers.get("Accept-Ranges") == "bytes":
            response_headers["Accept-Ranges"] = "bytes"
        if upstream.status_code == 206:
            content_range = upstream.headers.get("Content-Range", "")
            if not re.fullmatch(r"bytes [0-9]+-[0-9]+/(?:[0-9]+|\*)", content_range):
                raise PABXError("recording_missing")
            response_headers["Content-Range"] = content_range
        length = upstream.headers.get("Content-Length", "")
        if re.fullmatch(r"[0-9]{1,17}", length) and upstream.headers.get("Content-Encoding", "identity") == "identity":
            response_headers["Content-Length"] = length

        def chunks():
            try:
                yield from upstream.iter_content(chunk_size=64 * 1024)
            except requests.RequestException:
                # A closed upstream connection ends the stream without logging its URL.
                if strict:
                    raise PABXError("recording_missing") from None

        response = Response(chunks(), status=upstream.status_code, content_type=media, headers=response_headers)
        response.call_on_close(stack.pop_all().close)
        return response


class ZipOutput:
    def __init__(self):
        self.chunks = []

    def write(self, chunk):
        if chunk:
            self.chunks.append(chunk)
        return len(chunk)

    def flush(self):
        pass

    def drain(self):
        chunks, self.chunks = self.chunks, []
        return chunks


def recording_archive(recordings, config, is_current):
    output = ZipOutput()
    warnings = []
    names = Counter()
    remaining = MAX_ZIP_AUDIO_BYTES
    with ZipFile(output, "w") as archive:
        for index, recording in enumerate(recordings, 1):
            if not is_current():
                warnings.append("O acesso às gravações mudou. Os arquivos restantes não foram incluídos.")
                break

            filename = None
            try:
                if not remaining:
                    raise PABXError("archive_limit")
                with closing(stream_recording(recording.url, config, strict=True)) as audio:
                    if audio.status_code != 200:
                        raise PABXError("recording_missing")
                    if int(audio.headers.get("Content-Length", 0)) > remaining:
                        raise PABXError("archive_limit")
                    chunks = iter(audio.response)
                    first = next(chunks, None)
                    if not first:
                        raise PABXError("recording_missing")
                    if len(first) > remaining:
                        raise PABXError("archive_limit")
                    extension = RECORDING_EXTENSIONS[audio.mimetype]
                    filename = f"{recording.filename_base}.{extension}"
                    names[filename] += 1
                    if names[filename] > 1:
                        filename = f"{recording.filename_base}_{names[filename]}.{extension}"
                    with archive.open(filename, "w", force_zip64=True) as entry:
                        for chunk in chain((first,), chunks):
                            if len(chunk) > remaining:
                                raise PABXError("archive_limit")
                            entry.write(chunk)
                            remaining -= len(chunk)
                            yield from output.drain()
            except PABXError as error:
                if error.code == "archive_limit":
                    affected = f"{filename} ficou incompleto." if filename else f"A gravação {index} ficou de fora."
                    warnings.append(f"Limite de tamanho do ZIP atingido. {affected} Os arquivos restantes ficaram de fora.")
                    break
                warnings.append(
                    f"{filename} pode estar incompleto." if filename else f"A gravação {index} não pôde ser incluída."
                )
            yield from output.drain()

        if warnings:
            archive.writestr("resultado.txt", "\n".join(warnings) + "\n")
    yield from output.drain()


def valid_csrf(value):
    return re.fullmatch(r"[a-f0-9]{64}", value) and secrets.compare_digest(value, session.get("pabx_csrf", ""))


def register_pabx(app, login_required, login_user, login_password):
    routes = Blueprint("pabx", __name__)
    media_slots = threading.BoundedSemaphore(2)
    zip_slot = threading.Lock()
    try:
        if not login_user.strip() or login_password in ("", "admin", "trocar_senha") or len(app.secret_key) < 32:
            raise PABXError("configuration")
        service = PABXService.from_env()
        config_error = None
    except PABXError as error:
        service, config_error = None, error.code
    app.extensions["pabx_service"] = service

    def authorized():
        return login_required() and session.get("username") == login_user

    @routes.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    def api_auth(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not login_required():
                return jsonify(error="unauthorized"), 401
            if not authorized():
                return jsonify(error="forbidden"), 403
            try:
                return view(*args, **kwargs)
            except PABXError as error:
                return jsonify(error=error.code), ERROR_STATUS.get(error.code, 502)
        return wrapped

    @routes.get("/monitoramento-pabx")
    def page():
        if not login_required():
            return redirect(url_for("login"))
        if not authorized():
            return redirect(url_for("dashboard"))
        profile, revision, monitor = service.current() if service else (PABXProfile(), 0, None)
        people = history_people(monitor.snapshot()) if monitor else {}
        extension = request.args.get("ramal", "")
        return render_template(
            "pabx.html", cdr_enabled=bool(monitor and monitor.client.config.cdr_customer),
            http_mode=profile.url.startswith("http://"), revision=revision,
            history_people=people, selected_extension=extension if extension in people else "",
            csrf=session.setdefault("pabx_csrf", secrets.token_hex(32)),
            hoya_groups=hoya_overview_groups(),
        )

    @routes.route("/monitoramento-pabx/configuracao", methods=["GET", "POST"])
    def settings():
        if not login_required():
            return redirect(url_for("login"))
        if not authorized():
            return redirect(url_for("dashboard"))
        if service is None:
            return render_template("pabx_settings.html", setup_error=ADMIN_MESSAGES[config_error])

        profile, revision, _ = service.current()
        csrf = session.setdefault("pabx_csrf", secrets.token_hex(32))
        fixed = service.fixed_http_profile
        if fixed:
            allowed_http = fixed.url
        else:
            allowed_http = service.local_http_origin if request.remote_addr in ("127.0.0.1", "::1") else ""
        display_profile = fixed if fixed and not service.transport_allowed(profile) else profile
        message = None
        if request.method == "POST":
            if request.content_length is None or request.content_length > 16384:
                return jsonify(error="connection_fields", message=ADMIN_MESSAGES["connection_fields"]), 400
            mode = request.form.get("action")
            try:
                submitted_csrf = request.form.get("csrf", "")
                if not valid_csrf(submitted_csrf):
                    raise PABXError("csrf")
                if request.form.get("revision") != str(revision):
                    raise PABXError("config_changed")
                submitted = PABXProfile.from_form(request.form, display_profile, allowed_http, fixed=fixed)
                if mode == "test":
                    service.test(submitted)
                    test_message = (
                        "Conexão validada. Ramais e filas responderam."
                        if submitted.url.startswith("http://")
                        else "Conexão validada. O login e a consulta de status dos ramais responderam."
                    )
                    return jsonify(message=test_message)
                if mode != "save":
                    raise PABXError("connection_fields")
                operational_changed = (profile.url, profile.email, profile.account) != (
                    submitted.url, submitted.email, submitted.account,
                )
                cdr_changed = operational_changed or profile.cdr_customer != submitted.cdr_customer
                operational_recheck = bool(revision) and operational_changed and profile.scope_confirmed
                cdr_recheck = bool(revision) and cdr_changed and profile.cdr_confirmed
                reconfirm = operational_recheck or cdr_recheck
                if reconfirm:
                    submitted = replace(
                        submitted,
                        scope_confirmed=submitted.scope_confirmed and not operational_recheck,
                        cdr_confirmed=submitted.cdr_confirmed and not cdr_recheck,
                    )
                service.save(submitted, revision)
                flash(
                    "Configuração salva. Confirme novamente o escopo alterado antes de retomar a coleta."
                    if reconfirm else "Configuração do PABX salva.",
                    "pabx",
                )
                return redirect(url_for("pabx.settings"), code=303)
            except PABXError as error:
                message = ADMIN_MESSAGES[error.code]
                if mode == "test":
                    return jsonify(error=error.code, message=message), ERROR_STATUS.get(error.code, 502)
                return render_template(
                    "pabx_settings.html", profile=display_profile, revision=revision, csrf=csrf, message=message,
                    allowed_http=allowed_http, fixed=fixed,
                ), ERROR_STATUS.get(error.code, 502)
        return render_template(
            "pabx_settings.html", profile=display_profile, revision=revision, csrf=csrf, message=message,
            allowed_http=allowed_http, fixed=fixed,
        )

    def status_snapshot():
        profile, revision, monitor = service.current() if service else (PABXProfile(), 0, None)
        if monitor is None:
            state = config_error or ("scope_pending" if profile.enabled else "disabled")
            if service and profile.enabled and not service.transport_allowed(profile):
                state = "http_origin"
            return dict(state=state, last_success=None, collecting=False,
                        stale=False, data=None, poll_seconds=10, company=profile.company, revision=revision)
        return dict(company=profile.company, revision=revision, **monitor.snapshot())

    @routes.get("/api/pabx/status")
    @api_auth
    def status():
        return jsonify(dict(status_snapshot(), ui_version="20261201-7"))

    @routes.get("/tv/pabx")
    @routes.get("/monitoramento-pabx/operacao", endpoint="site_operation", defaults={"site": True})
    def tv(site=False):
        if not login_required():
            return redirect(url_for("login") if site else url_for("login", tv="pabx"))
        if not authorized():
            return redirect(url_for("dashboard"))
        snapshot = status_snapshot()
        states = {
            "connected": "API conectada.", "starting": "Aguardando a primeira coleta.",
            "disabled": "Monitoramento desativado.", "scope_pending": "Confirme o escopo do monitoramento.",
        }
        data = snapshot["data"] or {}
        view = request.args.get("visao", "graficos" if site else "ramais")
        if site and view not in ("graficos", "atendente", "pausas"):
            return redirect(url_for("pabx.page"))
        people = {number: row for number, row in history_people(snapshot).items() if "extension" in row}
        if view in ("geral", "indicadores"):
            profile, current_revision, monitor = service.current() if service else (PABXProfile(), 0, None)
            if request.args.get("modo") == "moderno":
                return render_template(
                    "pabx.html", tv_overview=True, revision=snapshot["revision"],
                    cdr_enabled=bool(monitor and monitor.client.config.cdr_customer),
                    http_mode=profile.url.startswith("http://"),
                    hoya_groups=hoya_overview_groups(),
                )
            # Smart TVs use the complete server-rendered overview by default.
            # The old /tv/pabx roster remains accessible via the Ramais tab.
            selected = request.args.getlist("fila")
            if len(selected) > 200 or any(not c or len(c) > 150 for c in selected):
                return Response("Filtro de filas inválido.", status=400, content_type="text/plain; charset=utf-8")
            selected = tuple(dict.fromkeys(selected))
            search = request.args.get("busca", "").strip()[:150]
            state = request.args.get("status", "operational")
            editing = request.args.get("filtros") == "1"
            theme = "dark" if request.args.get("tema") == "escuro" else "light"
            live = snapshot["state"] == "connected" and not snapshot["stale"] and snapshot["revision"] == current_revision
            known = {q["code"] for q in data.get("queues", [])}
            report = monitor.tv_overview_report(data.get("queues", []), selected) if (
                live and monitor and set(selected) <= known and not editing) else {}
            waiting = monitor.queue_waiting_report(data.get("queues", []), selected) if (
                live and monitor and set(selected) <= known and not editing) else {}
            if service and service.current()[2] is not monitor:
                live, report, waiting = False, {}, {}
            context = tv_overview_context(data, selected, search, state, report, live, waiting)
            from urllib.parse import urlencode
            def overview_url(**changes):
                params = {"visao": "geral", "fila": selected, "busca": search,
                          "status": context["state"], "tema": "escuro" if theme == "dark" else "claro"}
                params.update(changes)
                return url_for("pabx.tv") + "?" + urlencode(params, doseq=True)
            updated = datetime.fromisoformat(snapshot["last_success"]) if snapshot["last_success"] else None
            local_time = updated.astimezone(timezone(timedelta(hours=-3))).strftime("%d/%m/%Y %H:%M:%S") if updated else "—"
            return render_template("tv_pabx_overview.html", snapshot=snapshot, overview=context,
                                   people=people if live else {},
                                   editing=editing, theme=theme, overview_url=overview_url, local_time=local_time,
                                   connection=states.get(snapshot["state"]) or ADMIN_MESSAGES.get(snapshot["state"], "Falha ao consultar o PABX."))
        if view not in ("ramais", "graficos", "filas", "atendente", "pausas"):
            view = "ramais"
        extensions = data.get("extensions", [])
        queues = data.get("queues", [])
        filters = {"busca": "", "status": "", "fila": ""}
        if view == "ramais":
            filters.update(
                busca=request.args.get("busca", "").strip()[:150],
                status=request.args.get("status", ""), fila=request.args.get("fila", ""),
            )
            if filters["status"] not in TV_EXTENSION_STATES:
                filters["status"] = ""
            if not any(queue["code"] == filters["fila"] for queue in queues):
                filters["fila"] = ""
            term = filters["busca"].casefold()
            extensions = [
                row for row in extensions
                if term in f'{row["extension"]} {row["name"]}'.casefold()
                and (not filters["fila"] or any(queue["code"] == filters["fila"] for queue in row["queues"]))
                and matches_tv_extension(row, filters["status"])
            ]
            extensions = sorted(extensions, key=lambda row: row["status"] == "unregistered")
        selected_extension = request.args.get("ramal", "")
        pauses = None
        if view == "pausas" and snapshot["state"] == "connected" and not snapshot["stale"] and snapshot["data"] is not None:
            pauses = {True: [], False: [], None: []}
            for queue in queues:
                for member in queue["members"]:
                    pauses[member["paused"]].append((queue["name"], member))
        _, _, monitor = service.current() if service else (None, 0, None)
        management = None
        live = snapshot["state"] == "connected" and not snapshot["stale"]
        report, waiting = {}, {}
        if view == "graficos":
            report = monitor.tv_overview_report(queues) if monitor and live else {}
            waiting = monitor.queue_waiting_report(queues) if monitor and live else {}
        elif view == "atendente" and selected_extension in people and monitor and live:
            report = monitor.tv_overview_report(queues, collect_now=False)
        elif view == "filas" and len(queues) == 1 and monitor and live:
            waiting = monitor.queue_waiting_report(queues)
        if monitor and service.current()[2] is not monitor:
            live, report, waiting = False, {}, {}
        if view == "graficos":
            management = hoya_management(report, waiting, len(queues) if live else None)
        return render_template(
            "pabx_operation.html" if site else "tv.html", mode="site" if site else "pabx",
            refresh=15, indicators=data.get("indicators", {}),
            snapshot=snapshot, queues=queues, view=view, states=TV_EXTENSION_STATES, filters=filters,
            extensions=extensions, people=people, selected_extension=selected_extension,
            attendant=people.get(selected_extension), pauses=pauses,
            management=management, management_queues=queues if management is not None and live else [],
            management_report=report if management is not None else {},
            format_metric=tv_metric_value,
            attendant_records=(report.get("records_by_extension") or {}).get(selected_extension),
            queue_waiting=waiting.get("waiting"),
            cdr_enabled=bool(monitor and monitor.client.config.cdr_customer),
            connection=states.get(snapshot["state"]) or ADMIN_MESSAGES.get(snapshot["state"], "Falha ao consultar o PABX."),
            updated=datetime.fromisoformat(snapshot["last_success"]) if snapshot["last_success"] else None,
        )

    @routes.route("/monitoramento-pabx/desempenho", methods=["GET", "POST"])
    @routes.route("/tv/pabx/desempenho", endpoint="tv_performance", defaults={"tv": True}, methods=["GET", "POST"])
    def performance(tv=False):
        if not login_required():
            return redirect(url_for("login", tv="pabx") if tv else url_for("login"))
        if not authorized():
            return redirect(url_for("dashboard"))
        profile, _, monitor = service.current() if service else (PABXProfile(), 0, None)
        snapshot = monitor.snapshot() if monitor else {}
        live = snapshot.get("state") == "connected" and not snapshot.get("stale")
        queues = (snapshot.get("data") or {}).get("queues", []) if live else []
        people = {number: row for number, row in history_people(snapshot).items() if "extension" in row}
        queue_codes = {queue["code"] for queue in queues}
        today = datetime.now(timezone(timedelta(hours=-3))).date()
        csrf = session.setdefault("pabx_csrf", secrets.token_hex(32))
        filters = {"start": today.isoformat(), "end": today.isoformat(),
                   "queue": request.args.get("fila", ""), "extension": request.args.get("ramal", "")}
        if request.method == "GET":
            if filters["queue"] not in queue_codes:
                filters["queue"] = ""
            if filters["extension"] not in people:
                filters["extension"] = ""
        report, error, status = None, None, 200
        if request.method == "POST":
            try:
                if not 0 < (request.content_length or 0) <= 4096:
                    raise PABXError("filters")
                if not valid_csrf(request.form.get("csrf", "")):
                    raise PABXError("csrf")
                filters = {field: request.form.get(field, "") for field in filters}
                start, end, _, _, _ = parse_history_filters(filters)
                queue, extension = filters["queue"], filters["extension"]
                if not live:
                    raise PABXError("unavailable")
                if (end > today or (queue and queue not in queue_codes) or
                        (extension and extension not in people)):
                    raise PABXError("filters")
                result = monitor.performance(queues, queue, start.isoformat(), end.isoformat(), people)
                current = monitor.snapshot()
                if service.current()[2] is not monitor or current["state"] != "connected" or current["stale"]:
                    raise PABXError("config_changed")
                snapshot = current
                if extension and result["agents"] is not None:
                    result["agents"] = [row for row in result["agents"] if row["extension"] == extension]
                report = result
            except PABXError as exc:
                status = ERROR_STATUS.get(exc.code, 502)
                error = {
                    "filters": "Selecione um período válido de até 31 dias e uma fila e um ramal do cadastro atual.",
                    "report_busy": "Já existe uma consulta de desempenho em andamento. Tente novamente em instantes.",
                    "forbidden": "A conta do PABX não tem permissão para consultar este relatório.",
                }.get(exc.code, ADMIN_MESSAGES.get(exc.code, "Não foi possível consultar o desempenho no PABX."))
                if exc.code == "config_changed":
                    snapshot, live, queues, people = {}, False, [], {}
        return render_template(
            "pabx_performance.html", mode="pabx" if tv else "site", view="desempenho",
            queues=queues, people=people, filters=filters, today=today.isoformat(), live=live,
            report=report, error=error, csrf=csrf, company=profile.company,
            metric_value=tv_metric_value,
            operation=performance_live_context(snapshot, filters["queue"], filters["extension"]),
            last_collection=datetime.fromisoformat(snapshot["last_success"]).astimezone(BRAZIL_TIME)
            if snapshot.get("last_success") else None,
        ), status

    @routes.route("/monitoramento-pabx/retornos", methods=["GET", "POST"])
    @routes.route("/tv/pabx/retornos", endpoint="tv_callbacks", defaults={"tv": True}, methods=["GET", "POST"])
    def callbacks(tv=False):
        if not login_required():
            return redirect(url_for("login", tv="pabx") if tv else url_for("login"))
        if not authorized():
            return redirect(url_for("dashboard"))
        _, _, monitor = service.current() if service else (PABXProfile(), 0, None)
        snapshot = monitor.snapshot() if monitor else {}
        live = snapshot.get("state") == "connected" and not snapshot.get("stale")
        queues = (snapshot.get("data") or {}).get("queues", []) if live else []
        people = {number: row for number, row in history_people(snapshot).items() if "extension" in row}
        queue_names = {queue["code"]: queue["name"] for queue in queues}
        cdr_enabled = bool(monitor and monitor.client.config.cdr_customer)
        observed_at = datetime.now(BRAZIL_TIME)
        today = observed_at.date()
        earliest = today - timedelta(days=30)
        csrf = session.setdefault("pabx_csrf", secrets.token_hex(32))
        filters = {"start": (today - timedelta(days=6)).isoformat(), "end": today.isoformat(),
                   "queue": request.args.get("fila", ""), "extension": request.args.get("ramal", "")}
        entries, error, status = None, None, 200
        queue_available = False
        if request.method == "POST":
            try:
                if not 0 < (request.content_length or 0) <= 4096:
                    raise PABXError("filters")
                if not valid_csrf(request.form.get("csrf", "")):
                    raise PABXError("csrf")
                if not cdr_enabled or not live:
                    raise PABXError("cdr_disabled" if not cdr_enabled else "unavailable")
                filters = {field: request.form.get(field, "") for field in filters}
                start, end, _, _, _ = parse_history_filters(filters)
                queue, extension = filters["queue"], filters["extension"]
                if (not earliest <= start <= end <= today or (queue and queue not in queue_names) or
                        (extension and extension not in people)):
                    raise PABXError("filters")
                rows, queue_available = monitor.callbacks(start, end, observed_at, queues, people, queue, extension)
                current = monitor.snapshot()
                if service.current()[2] is not monitor or current["state"] != "connected" or current["stale"]:
                    raise PABXError("config_changed")
                entries = [{key: value for key, value in row.items() if key != "number"} for row in rows] if tv else rows
            except PABXError as exc:
                status = ERROR_STATUS.get(exc.code, 502)
                error = {
                    "filters": "Escolha datas dos últimos 31 dias e uma fila e um ramal do cadastro atual.",
                    "cdr_disabled": "Confirme o escopo do CDR para consultar possíveis retornos.",
                    "history_busy": "Já existe uma consulta de chamadas em andamento. Tente novamente em instantes.",
                    "page_limit": "O histórico disponível excedeu o limite da consulta. Escolha um período mais recente.",
                    "callback_queue_unavailable": "O PABX ainda não confirmou a fila neste recorte. Tente novamente ou consulte todas as filas.",
                }.get(exc.code, ADMIN_MESSAGES.get(exc.code, "Não foi possível consultar os retornos no PABX."))
        return render_template(
            "pabx_callbacks.html", mode="pabx" if tv else "site", view="retornos",
            queues=queues, people=people, queue_names=queue_names, entries=entries, filters=filters,
            earliest=earliest.isoformat(), today=today.isoformat(), observed_at=observed_at,
            live=live, cdr_enabled=cdr_enabled, queue_available=queue_available, error=error, csrf=csrf,
        ), status

    @routes.post("/api/pabx/queue-metrics")
    @api_auth
    def queue_metrics():
        filters = request.get_json(silent=True)
        if not isinstance(filters, dict) or not 0 < (request.content_length or 0) <= 16384:
            raise PABXError("filters")
        codes, kind = filters.get("queues", []), filters.get("kind")
        if (kind not in ("live", "daily") or not isinstance(codes, list) or len(codes) > 200
                or any(not isinstance(c, str) or not c or len(c) > 150 for c in codes)
                or len(codes) != len(set(codes))):
            raise PABXError("filters")
        _, _, monitor = service.current() if service else (None, 0, None)
        if monitor is None:
            raise PABXError("configuration")
        snapshot = monitor.snapshot()
        if snapshot["state"] != "connected" or snapshot["stale"]:
            raise PABXError("unavailable")
        queues = (snapshot.get("data") or {}).get("queues", [])
        known = {q["code"] for q in queues}
        if not set(codes) <= known:
            raise PABXError("filters")
        # No unverified queue identifiers, no raw provider payload, no mutation.
        result = monitor.queue_waiting_report(queues, codes) if kind == "live" else daily_metrics(monitor.client, queues, codes)
        after = monitor.snapshot()
        if service.current()[2] is not monitor or after["state"] != "connected" or after["stale"]:
            raise PABXError("config_changed")
        return jsonify(result)

    def read_history(filters):
        _, _, monitor = service.current() if service else (None, 0, None)
        if monitor is None:
            raise PABXError(config_error or "cdr_disabled")
        start, end, status, direction, recording_only = parse_history_filters(filters)
        search = filters.get("search", "")
        queue = filters.get("queue", "")
        order = filters.get("order", "newest")
        extension = filters.get("extension", "")
        if any(not isinstance(v, str) or len(v) > 150 for v in (search, queue, order)) or order not in ("newest", "oldest"):
            raise PABXError("filters")
        snapshot = monitor.snapshot()
        people = history_people(snapshot)
        if not isinstance(extension, str) or (extension and extension not in people):
            raise PABXError("history_extension")
        queue_options = [{"code": q["code"], "name": q["name"]} for q in (snapshot.get("data") or {}).get("queues", [])] if snapshot["state"] == "connected" and not snapshot["stale"] else []
        if queue and queue not in {q["code"] for q in queue_options}:
            raise PABXError("filters")
        rows = monitor.history(start, end)
        if service.current()[2] is not monitor:
            raise PABXError("config_changed")
        if extension:
            person = people[extension]
            queues = [q["code"] for q in person["queues"]]
            rows = [dict(row, extension=extension, person=person["name"], current_queues=queues)
                    for row in rows if extension in row.get("_extensions", ())]
        term = search.strip().casefold()
        selected = [
            row for row in rows
            if (not status or row["status"].casefold() == status)
            and (not direction or row["direction"].casefold() == direction)
            and (not recording_only or row["recording"])
            and (not queue or queue in row.get("current_queues", []))
            and (not term or any(term in str(row.get(k, "")).casefold() for k in ("person", "extension", "source", "destination", "uniqueid")))
        ]
        # Preserve API order for legacy callers; the new screens specify sorting.
        if "order" in filters:
            selected.sort(key=lambda r: r["date"].replace("T", " "), reverse=order == "newest")
        return dict(
            records=[{key: value for key, value in row.items() if key != "_extensions"} for row in selected],
            queues=queue_options,
            extensions=[{"number": number, "name": person["name"]} for number, person in people.items()],
            statuses=sorted({row["status"] for row in rows if row["status"]}, key=str.casefold),
            directions=sorted({row["direction"] for row in rows if row["direction"]}, key=str.casefold),
        )

    @routes.post("/api/pabx/cdr")
    @routes.post("/api/pabx/cdr/export", endpoint="export_history", defaults={"export": True})
    @api_auth
    def history(export=False):
        result = read_history(request.get_json(silent=True))
        return cdr_csv(result["records"]) if export else jsonify(result)

    @routes.route("/tv/pabx/historico", methods=["GET", "POST"])
    def tv_history():
        if not login_required():
            return redirect(url_for("login", tv="pabx"))
        if not authorized():
            return redirect(url_for("dashboard"))
        _, _, monitor = service.current() if service else (None, 0, None)
        cdr_enabled = bool(monitor and monitor.client.config.cdr_customer)
        today = date.today()
        filters = {"start": (today - timedelta(days=6)).isoformat(), "end": today.isoformat()}
        csrf = session.setdefault("pabx_csrf", secrets.token_hex(32))
        context = {"result": None, "error": None}
        code = 200
        people = history_people(monitor.snapshot()) if monitor else {}
        preselection_unavailable = False
        if request.method == "GET":
            extension = request.args.get("extension", "")
            if extension:
                person = people.get(extension, {})
                preselection_unavailable = "extension" not in person
                if preselection_unavailable:
                    context["error"] = "O ramal selecionado não está disponível no cadastro atual."
                    code = 400
                else:
                    filters["extension"] = extension
        if request.method == "POST":
            try:
                if not 0 < (request.content_length or 0) <= 16384:
                    raise PABXError("filters")
                if not valid_csrf(request.form.get("csrf", "")):
                    raise PABXError("csrf")
                if not cdr_enabled:
                    raise PABXError("cdr_disabled")
                fields = ("start", "end", "status", "direction", "search", "queue", "extension")
                filters = {field: request.form.get(field, "") for field in fields}
                filters["order"] = request.form.get("order", "newest")
                filters["recording_only"] = request.form.get("recording_only") == "1"
                result = read_history(filters)
                rows = result["records"]
                if request.form.get("action") == "export":
                    return cdr_csv(rows)
                context.update(
                    result=result, page=paginate(rows, request.form.get("pagina", 1, type=int), 15),
                    status_chart=Counter(row["status"] or "Não informada" for row in rows).most_common(),
                    direction_chart=Counter(row["direction"] or "Não informada" for row in rows).most_common(),
                    status_totals=Counter(row["status"].casefold() for row in rows),
                    recordings=list(dict.fromkeys(row["recording_id"] for row in rows if row["recording_id"])),
                )
            except PABXError as error:
                code = ERROR_STATUS.get(error.code, 502)
                context["error"] = {
                    "filters": "Escolha um período válido de até 31 dias.",
                    "history_extension": "Escolha um ramal do cadastro atual ou consulte todos os ramais.",
                    "history_busy": "Já existe uma consulta em andamento. Tente novamente em instantes.",
                    "page_limit": "O resultado excedeu o limite de páginas. Reduza o período.",
                    "cdr_disabled": "O histórico ainda não está habilitado.",
                }.get(error.code, ADMIN_MESSAGES.get(error.code, "Falha ao consultar o histórico CDR."))
        return render_template(
            "tv_history.html", mode="pabx", view="historico", cdr_enabled=cdr_enabled,
            history_people=people, preselection_unavailable=preselection_unavailable,
            filters=filters, csrf=csrf, **context,
        ), code

    @routes.get("/api/pabx/recordings/<recording_id>")
    @api_auth
    def recording(recording_id):
        _, _, monitor = service.current() if service else (None, 0, None)
        if monitor is None or not re.fullmatch(r"[a-f0-9]{64}", recording_id):
            raise PABXError("recording_missing")
        with ExitStack() as slots:
            if not media_slots.acquire(blocking=False):
                raise PABXError("recording_busy")
            slots.callback(media_slots.release)
            result = stream_recording(
                monitor.recording_url(recording_id), monitor.client.config,
                method=request.method, requested_range=request.headers.get("Range"),
            )
            if service.current()[2] is not monitor or not monitor.accepts_recordings():
                result.close()
                raise PABXError("config_changed")
            if request.args.get("download") == "1":
                extension = RECORDING_EXTENSIONS[result.mimetype]
                result.headers.set("Content-Disposition", "attachment", filename=f"gravacao-pabx.{extension}")
            result.call_on_close(slots.pop_all().close)
        return result

    @routes.post("/api/pabx/recordings/zip")
    @api_auth
    def recordings_zip():
        _, _, monitor = service.current() if service else (None, 0, None)
        if monitor is None or not monitor.client.config.cdr_customer:
            raise PABXError("cdr_disabled")
        if not 0 < (request.content_length or 0) <= MAX_ZIP_REQUEST_BYTES:
            raise PABXError("recording_selection")
        if not valid_csrf(request.form.get("csrf", "")):
            raise PABXError("csrf")
        ids = request.form.getlist("recording_id")
        if not 1 <= len(ids) <= MAX_ZIP_RECORDINGS or any(not re.fullmatch(r"[a-f0-9]{64}", value) for value in ids):
            raise PABXError("recording_selection")

        recordings = monitor.recording_entries(dict.fromkeys(ids))
        if service.current()[2] is not monitor:
            raise PABXError("config_changed")
        with ExitStack() as slots:
            if not zip_slot.acquire(blocking=False):
                raise PABXError("recording_busy")
            slots.callback(zip_slot.release)
            if not media_slots.acquire(blocking=False):
                raise PABXError("recording_busy")
            slots.callback(media_slots.release)
            result = Response(
                recording_archive(
                    recordings, monitor.client.config,
                    lambda: service.current()[2] is monitor and monitor.accepts_recordings(),
                ),
                content_type="application/zip",
                headers={"Content-Disposition": 'attachment; filename="gravacoes-pabx.zip"'},
            )
            result.call_on_close(slots.pop_all().close)
        return result

    app.register_blueprint(routes)
