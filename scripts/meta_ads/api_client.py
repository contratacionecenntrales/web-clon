"""Cliente mínimo de Meta Marketing API (fallback cuando el MCP oficial no está disponible).

Seguridad por diseño:
  * Toda creación de campañas, ad sets y anuncios fuerza `status=PAUSED`; otro estado lanza SpendSafetyError.
  * No existe ningún método para activar objetos ni para cambiar presupuestos de objetos existentes.
  * `dry_run=True` (por defecto) no envía ninguna escritura: registra las peticiones que se harían.
  * El token nunca se escribe en logs ni en mensajes de error.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

DEFAULT_GRAPH = "https://graph.facebook.com"
DEFAULT_VERSION = "v25.0"
# Fecha de publicación aproximada de cada versión (para avisar cuando se acerca su retirada: ~12-24 meses).
VERSION_RELEASED = {"v22.0": "2025-01-21", "v23.0": "2025-05-29", "v24.0": "2025-10-08", "v25.0": "2026-02-18"}
DEFAULT_ATTRIBUTION = ["7d_click", "1d_view"]   # explícita: desde 2026 las ventanas 7d/28d_view no devuelven datos
SAFE_STATUSES = {"PAUSED"}
RATE_LIMIT_CODES = {4, 17, 32, 613, 80000, 80001, 80002, 80003, 80004, 80005, 80006, 80008, 80009, 80014}
TRANSIENT_CODES = {2}            # el código 1 suele ser «reduce la cantidad de datos»: reintentar no sirve
VERSION_ERROR_CODES = {2635}     # versión de API retirada
ROOT = Path(__file__).resolve().parents[2]


class SpendSafetyError(RuntimeError):
    """Intento de operación que podría generar gasto sin aprobación."""


class MetaAPIError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, code: int | None = None,
                 subcode: int | None = None, fbtrace: str | None = None):
        super().__init__(message)
        self.status, self.code, self.subcode, self.fbtrace = status, code, subcode, fbtrace


def load_dotenv(path: str | Path | None = None) -> None:
    """Carga variables de .env (raíz del repo por defecto) sin sobrescribir las ya definidas."""
    p = Path(path) if path else ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            v = v.strip().strip('"').strip("'")
            if v:
                os.environ.setdefault(k.strip(), v)


def _max_usage(usage: Any) -> float:
    """Mayor porcentaje de uso en cualquier cabecera de Meta (estructuras anidadas incluidas)."""
    best = 0.0
    if isinstance(usage, dict):
        for k, v in usage.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool) and k in (
                    "call_count", "total_cputime", "total_time", "acc_id_util_pct", "app_id_util_pct"):
                best = max(best, float(v))
            else:
                best = max(best, _max_usage(v))
    elif isinstance(usage, list):
        for v in usage:
            best = max(best, _max_usage(v))
    return best


def _regain_minutes(headers: Any) -> int:
    """estimated_time_to_regain_access (minutos) de las cabeceras de uso, si Meta lo indica."""
    found = 0
    for h in ("x-business-use-case-usage", "x-ad-account-usage"):
        raw = headers.get(h) if headers else None
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        stack = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, dict):
                v = x.get("estimated_time_to_regain_access")
                if isinstance(v, (int, float)):
                    found = max(found, int(v))
                stack.extend(x.values())
            elif isinstance(x, list):
                stack.extend(x)
    return found


ALLOWED_GRAPH_HOSTS = {"graph.facebook.com", "graph-video.facebook.com"}


def _safe_base(explicit: str | None, from_env: str | None) -> str:
    """URL base de la Graph API. Desde el entorno solo se aceptan hosts oficiales de Meta por https (evita que un
    .env manipulado redirija el token a otro servidor). Un base_url pasado por código (tests/simulación) puede ser
    un servidor local (127.0.0.1/localhost)."""
    if explicit:
        u = urllib.parse.urlparse(explicit)
        if u.scheme == "https" and u.hostname in ALLOWED_GRAPH_HOSTS:
            return explicit.rstrip("/")
        if u.hostname in ("127.0.0.1", "localhost", "::1"):
            return explicit.rstrip("/")
        raise MetaAPIError(f"base_url no permitida: {explicit!r} (solo graph.facebook.com por https o servidor local de pruebas)")
    if from_env:
        u = urllib.parse.urlparse(from_env)
        if u.scheme != "https" or u.hostname not in ALLOWED_GRAPH_HOSTS:
            raise MetaAPIError(f"META_GRAPH_URL no permitida: {from_env!r} (solo https://graph.facebook.com)")
        return from_env.rstrip("/")
    return DEFAULT_GRAPH


def _loggable(params: dict[str, Any]) -> dict[str, Any]:
    """Copia para el log sin binarios ni datos personales (bytes de imagen, eventos CAPI con hashes)."""
    out = dict(params)
    if "bytes" in out:
        out["bytes"] = f"<{len(str(out['bytes']))} caracteres base64>"
    if "data" in out and isinstance(out["data"], list):
        out["data"] = f"<{len(out['data'])} eventos>"
    return out


def version_age_days(version: str, today: Any = None) -> int | None:
    import datetime as _dt
    rel = VERSION_RELEASED.get(version)
    if not rel:
        return None
    return ((today or _dt.date.today()) - _dt.date.fromisoformat(rel)).days


def _redact(text: str) -> str:
    return re.sub(r"access_token=[^&\s\"']+", "access_token=***", text)


class MetaAdsClient:
    def __init__(self, access_token: str | None = None, api_version: str | None = None, dry_run: bool = True,
                 base_url: str | None = None, sleep: Callable[[float], None] = time.sleep, timeout: int = 60):
        load_dotenv()
        self.token = access_token or os.environ.get("META_ACCESS_TOKEN", "")
        self.version = api_version or os.environ.get("META_API_VERSION") or DEFAULT_VERSION
        self.base = _safe_base(base_url, os.environ.get("META_GRAPH_URL"))
        self.dry_run = dry_run
        self.sleep = sleep
        self.timeout = timeout
        self.log: list[dict[str, Any]] = []      # peticiones de escritura (dry-run o reales)
        self.usage: dict[str, Any] = {}
        self.created: list[dict[str, str]] = []  # objetos creados de verdad (para informe/rollback manual)
        if not re.fullmatch(r"v\d+\.\d+", self.version):
            raise MetaAPIError(f"META_API_VERSION no válida: {self.version!r} (formato vNN.N)")
        if not self.token and not dry_run:
            raise MetaAPIError("Falta META_ACCESS_TOKEN (ver config/env.example y docs/fallback-marketing-api.md)")

    # ------------------------------------------------------------------ HTTP
    def _url(self, path: str) -> str:
        return f"{self.base}/{self.version}/{path.lstrip('/')}"

    @staticmethod
    def _encode(params: dict[str, Any]) -> dict[str, str]:
        return {k: (json.dumps(v) if isinstance(v, (dict, list, bool)) else str(v)) for k, v in params.items()
                if v is not None}

    def _open(self, req: urllib.request.Request) -> dict[str, Any]:
        """Ejecuta con reintentos. Devuelve JSON.

        Escrituras (POST): SOLO se reintentan ante rate limit explícito de Meta (la petición no se procesó). Ante
        5xx, timeout o error de red NO se reintentan: Meta pudo haber creado el objeto y reintentar duplicaría
        campañas/anuncios. Se lanza el error para que el llamante verifique antes de repetir.
        """
        is_write = req.get_method() != "GET"
        last: MetaAPIError | None = None
        for attempt in range(5):
            wait = min(60, 2 ** attempt * 3)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    self._track_usage(resp.headers)
                    body = resp.read().decode()
                    return json.loads(body) if body else {}
            except urllib.error.HTTPError as e:
                body = _redact(e.read().decode(errors="replace"))
                try:
                    err = json.loads(body).get("error", {})
                except ValueError:
                    err = {}
                code, sub = err.get("code"), err.get("error_subcode")
                msg = err.get("error_user_msg") or err.get("message") or body[:300]
                if code in VERSION_ERROR_CODES or "deprecated" in str(msg).lower() and "version" in str(msg).lower():
                    raise MetaAPIError(f"Versión de API {self.version} retirada por Meta: define META_API_VERSION con una "
                                       f"versión vigente. Detalle: {msg}", e.code, code, sub) from None
                last = MetaAPIError(f"HTTP {e.code} · {err.get('type', '')} {code}/{sub}: {msg}",
                                    e.code, code, sub, err.get("fbtrace_id"))
                rate_limited = code in RATE_LIMIT_CODES or e.code == 429
                transient = code in TRANSIENT_CODES or err.get("is_transient") is True or e.code in (500, 502, 503, 504)
                retryable = rate_limited or (transient and not is_write)
                if not retryable or attempt == 4:
                    if is_write and transient and not rate_limited:
                        last = MetaAPIError(f"{last} — ESCRITURA AMBIGUA: Meta pudo haberla aplicado; verifica en la "
                                            "cuenta antes de repetir (no se reintenta para no duplicar)", e.code, code, sub)
                    raise last from None
                eta = _regain_minutes(e.headers)
                if eta:
                    wait = min(300, eta * 60)
            except (urllib.error.URLError, TimeoutError) as e:
                last = MetaAPIError(f"Error de red: {_redact(str(getattr(e, 'reason', e)))}")
                if is_write:
                    raise MetaAPIError(f"{last} — ESCRITURA AMBIGUA: verifica en la cuenta antes de repetir") from None
                if attempt == 4:
                    raise last from None
            self.sleep(wait)
        raise last or MetaAPIError("Reintentos agotados")

    def _track_usage(self, headers: Any) -> None:
        """Lee las cabeceras de uso de Meta y frena preventivamente por encima del 75 %."""
        self.usage = {}
        for h in ("x-business-use-case-usage", "x-ad-account-usage", "x-app-usage", "x-fb-ads-insights-throttle"):
            raw = headers.get(h) if headers else None
            if not raw:
                continue
            try:
                self.usage[h] = json.loads(raw)
            except ValueError:
                continue
        peak = _max_usage(self.usage)
        if peak >= 90:
            self.sleep(30)
        elif peak >= 75:
            self.sleep(5)

    def _request(self, method: str, path: str, params: dict[str, Any], read_post: bool = False) -> dict[str, Any]:
        # read_post: POST que solo LEE (p. ej. lanzar un informe asíncrono de insights): se envía también en dry-run.
        if method == "POST" and self.dry_run and not read_post:
            self.log.append({"method": method, "path": path, "params": _loggable(params)})
            return {"id": f"DRYRUN_{len(self.log)}", "dry_run": True}
        if not self.token:
            raise MetaAPIError("Falta META_ACCESS_TOKEN")
        enc = self._encode(params)
        url = self._url(path)
        # El token va en la cabecera Authorization (nunca en la URL: no queda en logs, proxies ni paging.next)
        auth = {"Authorization": f"Bearer {self.token}"}
        if method == "GET":
            req = urllib.request.Request(url + "?" + urllib.parse.urlencode(enc), method="GET", headers=auth)
        else:
            req = urllib.request.Request(url, data=urllib.parse.urlencode(enc).encode(), method=method,
                                         headers={**auth, "Content-Type": "application/x-www-form-urlencoded"})
            if not read_post:
                self.log.append({"method": method, "path": path, "params": _loggable(params)})
        return self._open(req)

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        return self._request("GET", path, params)

    def get_all(self, path: str, max_pages: int = 200, **params: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        res = self.get(path, **params)
        for _ in range(max_pages):
            out.extend(res.get("data", []))
            nxt = (res.get("paging") or {}).get("next")
            if not nxt:
                return out
            # Solo se sigue paginación al MISMO esquema y host; se quita cualquier access_token de la URL y el
            # token se envía por cabecera (evita fugas a hosts o esquemas inesperados).
            pn, pb = urllib.parse.urlparse(nxt), urllib.parse.urlparse(self.base)
            if (pn.scheme, pn.netloc) != (pb.scheme, pb.netloc):
                raise MetaAPIError("Paginación hacia un host o esquema inesperado; abortado")
            q = [(k, v) for k, v in urllib.parse.parse_qsl(pn.query, keep_blank_values=True) if k != "access_token"]
            clean = urllib.parse.urlunparse(pn._replace(query=urllib.parse.urlencode(q)))
            res = self._open(urllib.request.Request(clean, method="GET",
                                                    headers={"Authorization": f"Bearer {self.token}"}))
        raise MetaAPIError(f"Más de {max_pages} páginas: acota el periodo o el nivel")

    # ------------------------------------------------------------------ Lectura
    INSIGHT_FIELDS = [
        "campaign_id", "campaign_name", "adset_id", "adset_name", "ad_id", "ad_name",
        "spend", "impressions", "reach", "frequency", "clicks", "inline_link_clicks", "cpm", "ctr",
        "actions", "action_values", "cost_per_action_type", "purchase_roas",
        "video_play_actions", "video_thruplay_watched_actions",
        "video_p25_watched_actions", "video_p50_watched_actions", "video_p75_watched_actions",
        "video_p100_watched_actions", "date_start", "date_stop",
    ]

    def me_adaccounts(self) -> list[dict[str, Any]]:
        return self.get_all("me/adaccounts", fields="id,name,currency,timezone_name,account_status", limit=100)

    def insights(self, account_id: str, since: str, until: str, level: str = "ad",
                 time_increment: int | str | None = None, breakdowns: str | None = None,
                 attribution: list[str] | None = None) -> list[dict[str, Any]]:
        if not re.fullmatch(r"act_\d+", account_id):
            raise MetaAPIError(f"account_id no válido: {account_id!r} (formato act_123)")
        params: dict[str, Any] = {
            "level": level, "fields": ",".join(self.INSIGHT_FIELDS),
            "time_range": {"since": since, "until": until}, "limit": 500,
            "action_attribution_windows": list(attribution or DEFAULT_ATTRIBUTION),
        }
        if time_increment:
            params["time_increment"] = time_increment
        if breakdowns:
            if not re.fullmatch(r"[a-z_]+(,[a-z_]+)*", breakdowns):
                raise MetaAPIError(f"breakdowns no válido: {breakdowns!r}")
            params["breakdowns"] = breakdowns
        rows = self.get_all(f"{account_id}/insights", **params)
        win = ",".join(attribution or DEFAULT_ATTRIBUTION)
        for r in rows:
            r["level"] = level
            r["_attribution"] = win        # metadato: con qué ventana se calculó (para comparar periodos)
        return rows

    def insights_async(self, account_id: str, since: str, until: str, level: str = "ad",
                       time_increment: int | str | None = None, breakdowns: str | None = None,
                       attribution: list[str] | None = None, poll_seconds: float = 5, max_wait: float = 900
                       ) -> list[dict[str, Any]]:
        """Informe asíncrono (/insights con POST → report_run_id → sondeo → resultados).

        Para periodos largos, nivel anuncio con muchos objetos o desgloses pesados, donde el modo síncrono de Meta
        devuelve timeouts o «Please reduce the amount of data». Solo lectura (se envía también en dry-run).
        """
        if not re.fullmatch(r"act_\d+", account_id):
            raise MetaAPIError(f"account_id no válido: {account_id!r} (formato act_123)")
        params: dict[str, Any] = {
            "level": level, "fields": ",".join(self.INSIGHT_FIELDS),
            "time_range": {"since": since, "until": until},
            "action_attribution_windows": list(attribution or DEFAULT_ATTRIBUTION),
        }
        if time_increment:
            params["time_increment"] = time_increment
        if breakdowns:
            if not re.fullmatch(r"[a-z_]+(,[a-z_]+)*", breakdowns):
                raise MetaAPIError(f"breakdowns no válido: {breakdowns!r}")
            params["breakdowns"] = breakdowns
        run = self._request("POST", f"{account_id}/insights", params, read_post=True)
        run_id = str(run.get("report_run_id") or "")
        if not re.fullmatch(r"\d+", run_id):
            raise MetaAPIError(f"Meta no devolvió report_run_id: {str(run)[:200]}")
        waited = 0.0
        while True:
            st = self.get(run_id, fields="async_status,async_percent_completion")
            status = str(st.get("async_status", ""))
            if status == "Job Completed":
                break
            if status in ("Job Failed", "Job Skipped"):
                raise MetaAPIError(f"Informe asíncrono {run_id}: {status}")
            if waited >= max_wait:
                raise MetaAPIError(f"Informe asíncrono {run_id} sin terminar tras {int(max_wait)} s "
                                   f"({st.get('async_percent_completion', '?')} %); reintenta más tarde")
            self.sleep(poll_seconds)
            waited += poll_seconds
        rows = self.get_all(f"{run_id}/insights", limit=500)
        win = ",".join(attribution or DEFAULT_ATTRIBUTION)
        for r in rows:
            r["level"] = level
            r["_attribution"] = win
        return rows

    def statuses(self, account_id: str, level: str = "ad") -> dict[str, str]:
        edge = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}[level]
        rows = self.get_all(f"{account_id}/{edge}", fields="id,name,effective_status", limit=500)
        return {r["id"]: r.get("effective_status", "") for r in rows}

    def read_status(self, object_id: str) -> dict[str, Any]:
        return self.get(object_id, fields="id,name,status,effective_status")

    # ------------------------------------------------------------------ Píxel / dataset (lectura)
    def pixel(self, pixel_id: str) -> dict[str, Any]:
        return self.get(str(pixel_id), fields="id,name,last_fired_time,is_unavailable")

    def pixel_event_counts(self, pixel_id: str, since_ts: int) -> dict[str, float]:
        """Eventos recibidos por el píxel desde `since_ts` (stats agregadas por evento): {"Purchase": 42, …}."""
        res = self.get(f"{pixel_id}/stats", aggregation="event", start_time=int(since_ts))
        out: dict[str, float] = {}
        for bucket in res.get("data") or []:
            for d in bucket.get("data") or []:
                k = str(d.get("value") or "")
                out[k] = out.get(k, 0.0) + float(d.get("count") or 0)
        return out

    # ------------------------------------------------------------------ Leads (lectura)
    LEAD_FIELDS = "id,created_time,field_data,ad_id,ad_name,adset_id,adset_name,campaign_id,campaign_name,form_id," \
                  "is_organic,platform"

    def leadgen_forms(self, page_id: str) -> list[dict[str, Any]]:
        if not re.fullmatch(r"\d+", str(page_id)):
            raise MetaAPIError(f"page_id no válido: {page_id!r}")
        return self.get_all(f"{page_id}/leadgen_forms", fields="id,name,status,leads_count,created_time", limit=100)

    def leads(self, form_id: str, since_ts: int | None = None, max_pages: int = 200) -> list[dict[str, Any]]:
        """Leads de un formulario instantáneo (requiere leads_retrieval y acceso a la página)."""
        if not re.fullmatch(r"\d+", str(form_id)):
            raise MetaAPIError(f"form_id no válido: {form_id!r}")
        params: dict[str, Any] = {"fields": self.LEAD_FIELDS, "limit": 500}
        if since_ts:
            params["filtering"] = [{"field": "time_created", "operator": "GREATER_THAN", "value": int(since_ts)}]
        return self.get_all(f"{form_id}/leads", max_pages=max_pages, **params)

    def lead(self, lead_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"\d+", str(lead_id)):
            raise MetaAPIError(f"lead_id no válido: {lead_id!r}")
        return self.get(str(lead_id), fields=self.LEAD_FIELDS)

    # ------------------------------------------------------------------ Assets (no generan gasto)
    MAX_IMAGE_BYTES = 30 * 1024 * 1024
    IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff"}

    def upload_image(self, account_id: str, path: str | Path) -> str:
        """Sube una imagen a la biblioteca de la cuenta (/adimages) y devuelve su image_hash."""
        if not re.fullmatch(r"act_\d+", account_id):
            raise MetaAPIError(f"account_id no válido: {account_id!r}")
        p = Path(path)
        if p.suffix.lower() not in self.IMAGE_EXT:
            raise MetaAPIError(f"Formato de imagen no admitido: {p.name} (jpg, png, gif, bmp, tiff)")
        if not p.is_file():
            raise MetaAPIError(f"No existe la imagen: {p}")
        data = p.read_bytes()
        if len(data) > self.MAX_IMAGE_BYTES:
            raise MetaAPIError(f"Imagen de {len(data) // 1048576} MB: el máximo de Meta es 30 MB")
        res = self._request("POST", f"{account_id}/adimages",
                            {"bytes": base64.b64encode(data).decode(), "name": p.name[:100]})
        if res.get("dry_run"):
            return f"DRYRUN_HASH_{hashlib.sha256(data).hexdigest()[:12]}"
        images = res.get("images") or {}
        first = next(iter(images.values()), {}) if isinstance(images, dict) else {}
        h = str(first.get("hash") or "")
        if not h:
            raise MetaAPIError(f"Respuesta sin hash al subir {p.name}: {str(res)[:200]}")
        self.created.append({"kind": "image", "id": h, "name": p.name})
        return h

    def upload_video(self, account_id: str, file_url: str, name: str = "") -> str:
        """Sube un vídeo desde una URL pública https (/advideos con file_url) y devuelve su video_id."""
        if not re.fullmatch(r"act_\d+", account_id):
            raise MetaAPIError(f"account_id no válido: {account_id!r}")
        u = urllib.parse.urlparse(str(file_url))
        if u.scheme != "https" or not u.netloc or u.hostname in ("localhost", "127.0.0.1", "::1"):
            raise MetaAPIError("file_url debe ser una URL pública https")
        res = self._request("POST", f"{account_id}/advideos", {"file_url": file_url, "name": (name or "")[:100]})
        vid = str(res.get("id") or "")
        if not vid:
            raise MetaAPIError(f"Respuesta sin id al subir el vídeo: {str(res)[:200]}")
        if not res.get("dry_run"):
            self.created.append({"kind": "video", "id": vid, "name": name})
        return vid

    def video_status(self, video_id: str) -> str:
        """'ready' cuando Meta terminó de procesar el vídeo (antes no se puede usar en una creatividad)."""
        st = self.get(str(video_id), fields="status").get("status") or {}
        return str(st.get("video_status", "")) if isinstance(st, dict) else str(st)

    # ------------------------------------------------------------------ Conversions API (calidad de leads)
    def send_conversions(self, dataset_id: str, events: list[dict[str, Any]],
                         test_event_code: str | None = None) -> dict[str, Any]:
        """Envía eventos de servidor (CRM → Meta) a un dataset/píxel. No genera gasto, pero sí es una escritura:
        en dry-run solo se registra. Máximo 1.000 eventos por llamada (se trocea)."""
        if not re.fullmatch(r"\d+", str(dataset_id)):
            raise MetaAPIError(f"dataset_id/píxel no válido: {dataset_id!r}")
        if test_event_code is not None and not re.fullmatch(r"[A-Za-z0-9]{3,40}", str(test_event_code)):
            raise MetaAPIError("test_event_code no válido")
        out = {"events_received": 0, "batches": 0, "messages": [], "dry_run": self.dry_run}
        for i in range(0, len(events), 1000):
            params: dict[str, Any] = {"data": events[i:i + 1000]}
            if test_event_code:
                params["test_event_code"] = test_event_code
            res = self._request("POST", f"{dataset_id}/events", params)
            out["batches"] += 1
            out["events_received"] += int(res.get("events_received", len(params["data"]) if res.get("dry_run") else 0))
            out["messages"] += list(res.get("messages") or [])
        return out

    # ------------------------------------------------------------------ Escritura (solo PAUSED)
    @staticmethod
    def _force_paused(payload: dict[str, Any]) -> dict[str, Any]:
        status = str(payload.get("status", "PAUSED")).upper()
        if status not in SAFE_STATUSES:
            raise SpendSafetyError(f"status={status} no permitido. Todo se crea en PAUSED (regla de oro).")
        for k in ("effective_status", "configured_status"):
            if k in payload:
                raise SpendSafetyError(f"Campo {k} no permitido en creación")
        return {**payload, "status": "PAUSED"}

    def _create(self, kind: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        res = self._request("POST", path, payload)
        if not res.get("id"):
            raise MetaAPIError(f"Respuesta sin id al crear {kind}: {str(res)[:200]}")
        if not self.dry_run:
            self.created.append({"kind": kind, "id": str(res["id"]), "name": str(payload.get("name", ""))})
        return res

    def create_campaign(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        p = self._force_paused(payload)
        p.setdefault("special_ad_categories", [])
        if "daily_budget" not in p and "lifetime_budget" not in p:
            # Requerido en versiones recientes cuando el presupuesto vive en los ad sets.
            p.setdefault("is_adset_budget_sharing_enabled", False)
        return self._create("campaign", f"{account_id}/campaigns", p)

    def create_adset(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._create("adset", f"{account_id}/adsets", self._force_paused(payload))

    def create_creative(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if "status" in payload and str(payload["status"]).upper() != "PAUSED":
            raise SpendSafetyError("Las creatividades no llevan estado activo")
        return self._create("creative", f"{account_id}/adcreatives", payload)

    def create_ad(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._create("ad", f"{account_id}/ads", self._force_paused(payload))

    def pause(self, object_id: str) -> dict[str, Any]:
        """Pausar reduce gasto; aun así se registra y en dry-run no se envía."""
        return self._request("POST", object_id, {"status": "PAUSED"})
