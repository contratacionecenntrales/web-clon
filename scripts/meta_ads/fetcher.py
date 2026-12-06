"""Descarga de insights (solo lectura) y guardado en data/raw/."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

from . import config
from .api_client import MetaAdsClient, MetaAPIError

ASYNC_AUTO_DAYS = 31     # periodos más largos a nivel anuncio → informe asíncrono directamente


def get_insights(client: MetaAdsClient, account: str, since: str, until: str, mode: str = "auto",
                 **kw) -> list[dict]:
    """Síncrono por defecto; asíncrono si mode='async', o en 'auto' para periodos largos o cuando Meta responde
    «reduce la cantidad de datos»/timeout (códigos 1 y -2 o error 500 en lectura)."""
    if mode not in ("auto", "sync", "async"):
        raise ValueError("mode debe ser auto, sync o async")
    days = (dt.date.fromisoformat(until) - dt.date.fromisoformat(since)).days + 1
    if mode == "async" or (mode == "auto" and days > ASYNC_AUTO_DAYS and kw.get("level", "ad") == "ad"):
        return client.insights_async(account, since, until, **kw)
    try:
        return client.insights(account, since, until, **kw)
    except MetaAPIError as e:
        heavy = e.code in (1, -2) or (e.status or 0) >= 500 or "reduce the amount" in str(e).lower()
        if mode == "auto" and heavy:
            print("Aviso: Meta no pudo servir el informe síncrono; reintentando en modo asíncrono…", file=sys.stderr)
            return client.insights_async(account, since, until, **kw)
        raise


def resolve_period(last: int | None, since: str | None, until: str | None,
                   today: dt.date | None = None) -> tuple[dt.date, dt.date]:
    today = today or dt.date.today()
    if last:
        if last < 1 or last > 400:
            raise ValueError("--last debe estar entre 1 y 400")
        u = today - dt.timedelta(days=1)
        return u - dt.timedelta(days=last - 1), u
    if since and until:
        s, u = dt.date.fromisoformat(since), dt.date.fromisoformat(until)
        if s > u:
            raise ValueError("--since es posterior a --until")
        if u >= today:
            print("Aviso: el periodo incluye hoy (datos incompletos).", file=sys.stderr)
        return s, u
    raise ValueError("Indica --last N o --since/--until")


def save(rows: list, out_dir: Path, name: str) -> Path:
    out = out_dir / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def fetch(client: MetaAdsClient, account: str, since: dt.date, until: dt.date, level: str = "ad",
          compare: bool = False, daily: bool = False, with_status: bool = False,
          out_dir: Path | None = None, breakdowns: bool = False, mode: str = "auto") -> dict[str, str]:
    out_dir = Path(out_dir or config.RAW_DIR)
    statuses = client.statuses(account, level) if with_status and level != "account" else {}
    paths: dict[str, str] = {}

    def pull(s: dt.date, u: dt.date, key: str, suffix: str = "") -> None:
        rows = get_insights(client, account, s.isoformat(), u.isoformat(), mode, level=level)
        for r in rows:
            sid = r.get(f"{level}_id")
            if sid in statuses:
                r["effective_status"] = statuses[sid]
        paths[key] = str(save(rows, out_dir, f"{s}_{u}_{account}_{level}{suffix}.json"))

    pull(since, until, "current")
    if compare:
        n = (until - since).days + 1
        pull(since - dt.timedelta(days=n), since - dt.timedelta(days=1), "previous", "_prev")
    if daily:
        rows = get_insights(client, account, since.isoformat(), until.isoformat(), mode, level="account",
                            time_increment=1)
        paths["daily"] = str(save(rows, out_dir, f"{since}_{until}_{account}_account_daily.json"))
    if breakdowns:
        rows = []
        for bd in ("publisher_platform,platform_position", "age,gender"):
            rows += get_insights(client, account, since.isoformat(), until.isoformat(), mode, level="account",
                                breakdowns=bd)
        paths["breakdown"] = str(save(rows, out_dir, f"{since}_{until}_{account}_account_breakdown.json"))
    return paths
