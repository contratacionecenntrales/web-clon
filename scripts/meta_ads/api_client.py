"""Cliente mínimo de Meta Marketing API (fallback cuando el MCP oficial no está disponible).

Seguridad por diseño:
  * Toda creación fuerza `status=PAUSED`; cualquier otro estado lanza SpendSafetyError.
  * No existe ningún método para activar objetos. La activación se hace en Ads Manager por un humano.
  * `dry_run=True` (por defecto) no envía nada: devuelve las peticiones que se harían.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

GRAPH = "https://graph.facebook.com"
SAFE_STATUSES = {"PAUSED"}


class SpendSafetyError(RuntimeError):
    """Intento de operación que podría generar gasto sin aprobación."""


class MetaAPIError(RuntimeError):
    pass


def load_dotenv(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


class MetaAdsClient:
    def __init__(self, access_token: str | None = None, api_version: str | None = None, dry_run: bool = True):
        load_dotenv()
        self.token = access_token or os.environ.get("META_ACCESS_TOKEN", "")
        self.version = api_version or os.environ.get("META_API_VERSION", "v24.0")
        self.dry_run = dry_run
        self.log: list[dict[str, Any]] = []
        if not self.token and not dry_run:
            raise MetaAPIError("Falta META_ACCESS_TOKEN (ver config/env.example y docs/fallback-marketing-api.md)")

    # ------------------------------------------------------------------ HTTP
    def _request(self, method: str, path: str, params: dict[str, Any]) -> dict[str, Any]:
        enc = {k: (json.dumps(v) if isinstance(v, (dict, list, bool)) else str(v)) for k, v in params.items()}
        url = f"{GRAPH}/{self.version}/{path.lstrip('/')}"
        if method == "POST" and self.dry_run:
            self.log.append({"method": method, "path": path, "params": params})
            return {"id": f"DRYRUN_{len(self.log)}", "dry_run": True}
        enc["access_token"] = self.token
        data = None
        if method == "GET":
            url += "?" + urllib.parse.urlencode(enc)
        else:
            data = urllib.parse.urlencode(enc).encode()
        for attempt in range(4):
            req = urllib.request.Request(url, data=data, method=method)
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.HTTPError as e:
                body = e.read().decode(errors="replace")
                # 17/4/613 = rate limit → backoff
                if e.code in (400, 429, 500, 503) and any(c in body for c in ('"code":17', '"code":4,', '"code":613')) \
                        and attempt < 3:
                    time.sleep(2 ** attempt * 5)
                    continue
                raise MetaAPIError(f"{e.code} {body}") from None
        raise MetaAPIError("Reintentos agotados")

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        return self._request("GET", path, params)

    def get_all(self, path: str, **params: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        res = self.get(path, **params)
        while True:
            out.extend(res.get("data", []))
            nxt = res.get("paging", {}).get("next")
            if not nxt:
                return out
            with urllib.request.urlopen(nxt, timeout=60) as resp:
                res = json.loads(resp.read().decode())

    # ------------------------------------------------------------------ Lectura
    INSIGHT_FIELDS = [
        "campaign_id", "campaign_name", "adset_id", "adset_name", "ad_id", "ad_name",
        "spend", "impressions", "reach", "frequency", "clicks", "inline_link_clicks", "cpm", "ctr",
        "actions", "action_values", "cost_per_action_type", "purchase_roas",
        "video_play_actions", "video_thruplay_watched_actions",
        "video_p25_watched_actions", "video_p50_watched_actions", "video_p75_watched_actions",
        "video_p100_watched_actions", "date_start", "date_stop",
    ]

    def insights(self, account_id: str, since: str, until: str, level: str = "ad",
                 time_increment: int | str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "level": level, "fields": ",".join(self.INSIGHT_FIELDS),
            "time_range": {"since": since, "until": until}, "limit": 500,
        }
        if time_increment:
            params["time_increment"] = time_increment
        rows = self.get_all(f"{account_id}/insights", **params)
        for r in rows:
            r["level"] = level
        return rows

    def statuses(self, account_id: str, level: str = "ad") -> dict[str, str]:
        edge = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}[level]
        rows = self.get_all(f"{account_id}/{edge}", fields="id,name,effective_status", limit=500)
        return {r["id"]: r.get("effective_status", "") for r in rows}

    # ------------------------------------------------------------------ Escritura (solo PAUSED)
    @staticmethod
    def _force_paused(payload: dict[str, Any]) -> dict[str, Any]:
        status = str(payload.get("status", "PAUSED")).upper()
        if status not in SAFE_STATUSES:
            raise SpendSafetyError(f"status={status} no permitido. Todo se crea en PAUSED (regla de oro).")
        return {**payload, "status": "PAUSED"}

    def create_campaign(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        p = self._force_paused(payload)
        p.setdefault("special_ad_categories", [])
        if "daily_budget" not in p and "lifetime_budget" not in p:
            # Requerido en versiones recientes cuando el presupuesto vive en los ad sets.
            p.setdefault("is_adset_budget_sharing_enabled", False)
        return self._request("POST", f"{account_id}/campaigns", p)

    def create_adset(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"{account_id}/adsets", self._force_paused(payload))

    def create_creative(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"{account_id}/adcreatives", payload)

    def create_ad(self, account_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"{account_id}/ads", self._force_paused(payload))

    def pause(self, object_id: str) -> dict[str, Any]:
        """Pausar reduce gasto; aun así se registra y en dry-run no se envía."""
        return self._request("POST", object_id, {"status": "PAUSED"})
