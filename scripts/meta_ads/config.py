"""Rutas y carga de configuración comunes."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"
CLIENTS_DIR = CONFIG_DIR / "clients"
CLIENT_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,40}")


def client_env(name: str) -> dict[str, str]:
    """Rutas aisladas de un cliente (agencia multicuenta): config/clients/<name>.json y data/clients/<name>/…

    Cada cliente tiene su propia cuenta, estado del autopiloto, aprobaciones, datos crudos, leads e informes:
    nada se mezcla entre clientes.
    """
    if not CLIENT_RE.fullmatch(name or ""):
        raise ValueError(f"Nombre de cliente no válido: {name!r} (minúsculas, números, - y _)")
    base = ROOT / "data" / "clients" / name
    return {"META_ADS_CLIENT": name, "META_ADS_ACCOUNT": str(CLIENTS_DIR / f"{name}.json"),
            "META_ADS_STATE_DIR": str(base / "state"), "META_ADS_RAW_DIR": str(base / "raw"),
            "META_ADS_LEADS_DIR": str(base / "leads"), "META_ADS_REPORTS_DIR": str(ROOT / "reports" / name)}


def list_clients() -> list[str]:
    return sorted(p.stem for p in CLIENTS_DIR.glob("*.json") if CLIENT_RE.fullmatch(p.stem))


CLIENT = os.environ.get("META_ADS_CLIENT") or ""
REPORTS_DIR = Path(os.environ.get("META_ADS_REPORTS_DIR") or ROOT / "reports")
RAW_DIR = Path(os.environ.get("META_ADS_RAW_DIR") or ROOT / "data" / "raw")
STATE_DIR = Path(os.environ.get("META_ADS_STATE_DIR") or ROOT / "data" / "state")
LEADS_DIR = Path(os.environ.get("META_ADS_LEADS_DIR") or ROOT / "data" / "leads")
SPECS_DIR = ROOT / "specs"
SAMPLE_DIR = ROOT / "data" / "sample"
ACCOUNT_PATH = Path(os.environ.get("META_ADS_ACCOUNT") or CONFIG_DIR / "account.json")
ACCOUNT_EXAMPLE = CONFIG_DIR / "account.example.json"


def load_json(path: str | Path, label: str = "archivo") -> Any:
    p = Path(path)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"No existe el {label}: {p}") from None
    except json.JSONDecodeError as e:
        raise ValueError(f"El {label} {p} no es JSON válido (línea {e.lineno}): {e.msg}") from None


def load_account(path: str | Path | None = None) -> dict[str, Any]:
    """Carga config/account.json; si no existe devuelve {} (el análisis funciona con defaults)."""
    p = Path(path) if path else ACCOUNT_PATH
    if not p.exists():
        return {}
    data = load_json(p, "config de cuenta")
    problems = check_account(data)
    if problems:
        raise ValueError("config de cuenta no válida: " + "; ".join(problems))
    return data


def check_account(data: Any) -> list[str]:
    if not isinstance(data, dict):
        return ["debe ser un objeto JSON"]
    out = []
    acc = data.get("ad_account_id")
    if acc and not re.fullmatch(r"act_\d+", str(acc)):
        out.append("ad_account_id debe tener formato act_<números>")
    cur = data.get("currency")
    if cur and not re.fullmatch(r"[A-Z]{3}", str(cur)):
        out.append("currency debe ser un código ISO de 3 letras (EUR, USD…)")
    gm = data.get("gross_margin")
    if gm is not None and (isinstance(gm, bool) or not isinstance(gm, (int, float)) or not 0 < gm <= 100):
        out.append("gross_margin debe ser un número entre 0 y 1 (o 0–100 %)")
    if "autopilot" in data:
        from .autopilot import validate_settings
        out += validate_settings(data.get("autopilot"))
    if data.get("ecommerce") is not None:
        from .ecommerce import check_ecommerce
        out += [f"ecommerce: {x}" for x in check_ecommerce(data.get("ecommerce"))]
    country = data.get("country")
    if country is not None and not re.fullmatch(r"[A-Z]{2}", str(country)):
        out.append("country debe ser un código ISO de 2 letras en mayúsculas (ES, MX…)")
    tz = data.get("timezone")
    if tz:
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(str(tz))
        except Exception:  # noqa: BLE001
            out.append(f"timezone '{tz}' no es una zona IANA válida (p. ej. Europe/Madrid)")
    forms = data.get("lead_form_ids")
    if forms is not None and (not isinstance(forms, list) or not all(re.fullmatch(r"\d+", str(f)) for f in forms)):
        out.append("lead_form_ids debe ser una lista de ids numéricos de formularios")
    cc = data.get("phone_country_code")
    if cc is not None and not re.fullmatch(r"\d{1,3}", str(cc)):
        out.append("phone_country_code debe ser el prefijo sin '+' (p. ej. 34)")
    names = data.get("capi_event_names")
    if names is not None and (not isinstance(names, dict) or
                              not set(names) <= {"qualified", "appointment", "sale"} or
                              not all(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{1,49}", str(v)) for v in names.values())):
        out.append("capi_event_names: claves qualified/appointment/sale y nombres de evento alfanuméricos")
    kpi = data.get("kpi", {})
    if kpi and not isinstance(kpi, dict):
        out.append("kpi debe ser un objeto")
    elif kpi:
        if str(kpi.get("type", "CPA")).upper() not in {"CPA", "ROAS"}:
            out.append("kpi.type debe ser CPA o ROAS")
        for k in ("target_cpa", "target_roas", "breakeven_roas", "aov", "max_cpa"):
            v = kpi.get(k)
            if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0):
                out.append(f"kpi.{k} debe ser un número ≥ 0")
    return out
