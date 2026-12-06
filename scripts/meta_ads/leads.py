"""Leads de formularios instantáneos: lectura, calidad con el CRM, Conversions API y webhooks.

Flujo «lead → venta» (lo que separa una agencia que trae leads de una que trae CLIENTES):
  1. `client.leads(form_id)` o webhook `leadgen` → `normalize_leads()` (campos planos, PII separada).
  2. El CRM marca cada lead (cualificado, cita, venta, basura) → `load_lead_statuses()`.
  3. `quality_by_ad()` → coste por lead CUALIFICADO por anuncio (el CPL sin calidad engaña).
  4. `build_capi_events()` → eventos de servidor con hashes SHA-256 para que Meta optimice hacia leads que
     compran (optimización por conversion leads). Envío con `client.send_conversions()` SOLO tras aprobación.

Privacidad: los datos personales nunca se devuelven al modelo ni se imprimen (`mask()`); se guardan solo en
`data/leads/` (fuera de git) y a Meta solo viajan hasheados con SHA-256 (requisito de la Conversions API).
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import hmac
import io
import json
import re
import unicodedata
from typing import Any

EMAIL_KEYS = {"email", "correo", "correo_electronico", "e-mail", "mail", "work_email"}
PHONE_KEYS = {"phone_number", "phone", "telefono", "teléfono", "movil", "móvil", "whatsapp", "work_phone_number"}
NAME_KEYS = {"full_name", "first_name", "last_name", "nombre", "apellidos", "nombre_completo"}
PII_KEYS = EMAIL_KEYS | PHONE_KEYS | NAME_KEYS | {"street_address", "city", "zip_code", "post_code", "date_of_birth",
                                                   "dni", "nif", "national_id"}

# Etapas del CRM → evento de Conversions API (nombres libres en Meta; deben coincidir con lo configurado en
# Events Manager para la optimización por conversion leads).
STAGE_ALIASES = {
    "basura": "junk", "spam": "junk", "no_valido": "junk", "invalido": "junk", "junk": "junk", "descartado": "junk",
    "nuevo": "new", "new": "new", "contactado": "contacted", "contacted": "contacted",
    "cualificado": "qualified", "calificado": "qualified", "qualified": "qualified", "mql": "qualified",
    "sql": "qualified", "cita": "appointment", "agendado": "appointment", "appointment": "appointment",
    "venta": "sale", "cliente": "sale", "ganado": "sale", "won": "sale", "sale": "sale", "purchase": "sale",
}
STAGE_RANK = {"junk": -1, "new": 0, "contacted": 1, "qualified": 2, "appointment": 3, "sale": 4}
DEFAULT_EVENT_NAMES = {"qualified": "QualifiedLead", "appointment": "Schedule", "sale": "Purchase"}
CAPI_MAX_AGE_DAYS = 7


# ---------------------------------------------------------------------------------------------- utilidades
def _key(s: Any) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def norm_email(v: Any) -> str:
    e = str(v or "").strip().lower()
    return e if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", e) else ""


def norm_phone(v: Any, default_cc: str = "34") -> str:
    """E.164 sin '+': solo dígitos; añade el prefijo de país si falta (9 dígitos en ES)."""
    d = re.sub(r"\D", "", str(v or ""))
    if str(v or "").strip().startswith("00"):
        d = d[2:]
    if not d:
        return ""
    if default_cc and len(d) <= 10 and not d.startswith(default_cc):
        d = default_cc + d.lstrip("0")
    return d if 8 <= len(d) <= 15 else ""


def sha256(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest() if v else ""


def mask(v: Any) -> str:
    """'ana.lopez@gmail.com' → 'a***@gmail.com'; '+34600111222' → '***222'."""
    s = str(v or "")
    if "@" in s:
        user, _, dom = s.partition("@")
        return f"{user[:1]}***@{dom}"
    digits = re.sub(r"\D", "", s)
    return f"***{digits[-3:]}" if digits else ("***" if s else "")


def parse_amount(v: Any) -> float:
    """Importes de CRM en formato ES o EN: '1.500' → 1500 · '1.500,50' → 1500.5 · '1,500.50' → 1500.5 ·
    '99,90' → 99.9 · '99.90' → 99.9. Nunca negativo; vacío o ilegible → 0."""
    s = re.sub(r"[^\d,.\-]", "", str(v or ""))
    if not s:
        return 0.0
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if dec == "," else ",", "").replace(",", ".")
    elif "." in s and re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")                     # 1.500 / 12.000.000: separador de miles
    else:
        s = s.replace(",", ".")
    try:
        return max(0.0, float(s))
    except ValueError:
        return 0.0


def _ts(v: Any) -> int | None:
    """created_time de Meta ('2026-11-30T10:00:00+0000'), ISO, fecha o epoch → epoch (s)."""
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return int(v)
    s = str(v).strip()
    if re.fullmatch(r"\d{9,11}", s):
        return int(s)
    s = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s.replace("Z", "+00:00"))
    for parse in (dt.datetime.fromisoformat, lambda x: dt.datetime.combine(dt.date.fromisoformat(x), dt.time())):
        try:
            d = parse(s)
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
            return int(d.timestamp())
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------------------------- leads
def normalize_leads(raw: list[dict[str, Any]], default_cc: str = "34") -> list[dict[str, Any]]:
    """Leads de la Graph API → filas planas. `answers` = respuestas NO personales (cualificación);
    `pii` = datos personales normalizados (nunca se muestran; solo se hashean)."""
    out = []
    for r in raw or []:
        if not isinstance(r, dict) or not re.fullmatch(r"\d+", str(r.get("id", ""))):
            continue
        answers, pii = {}, {}
        for f in r.get("field_data") or []:
            if not isinstance(f, dict):
                continue
            k = _key(f.get("name", ""))
            vals = f.get("values") or []
            v = ", ".join(str(x) for x in vals) if isinstance(vals, list) else str(vals)
            if k in EMAIL_KEYS:
                pii["email"] = norm_email(v)
            elif k in PHONE_KEYS:
                pii["phone"] = norm_phone(v, default_cc)
            elif k in PII_KEYS:
                pii[k] = v.strip()
            elif k:
                answers[k] = v[:300]
        out.append({
            "lead_id": str(r["id"]), "created_ts": _ts(r.get("created_time")),
            "created_time": str(r.get("created_time", "")), "form_id": str(r.get("form_id", "")),
            "ad_id": str(r.get("ad_id", "")), "ad_name": str(r.get("ad_name", "")),
            "adset_id": str(r.get("adset_id", "")), "campaign_id": str(r.get("campaign_id", "")),
            "is_organic": bool(r.get("is_organic")), "platform": str(r.get("platform", "")),
            "answers": answers, "pii": pii,
        })
    return out


def public_view(leads: list[dict[str, Any]], limit: int = 50) -> list[dict[str, Any]]:
    """Vista segura para mostrar o pasar a un modelo: sin PII (enmascarada)."""
    return [{k: v for k, v in lead.items() if k != "pii"} |
            {"contact": {k: mask(v) for k, v in lead.get("pii", {}).items() if k in ("email", "phone")}}
            for lead in leads[:limit]]


LEAD_STATUS_COLUMNS = {
    "lead_id": {"lead_id", "leadgen_id", "id_lead", "meta_lead_id", "id"},
    "email": EMAIL_KEYS, "phone": PHONE_KEYS,
    "stage": {"stage", "status", "estado", "etapa", "fase", "lead_status", "resultado"},
    "value": {"value", "valor", "revenue", "ingresos", "importe", "amount"},
    "updated": {"updated", "updated_at", "fecha", "date", "fecha_estado", "event_time", "modificado"},
}


def load_lead_statuses(text: str) -> list[dict[str, Any]]:
    """Estados por lead exportados del CRM (CSV ES/EN o JSON). Une con Meta por lead_id, email o teléfono."""
    t = (text or "").lstrip("﻿").strip()
    if not t:
        raise ValueError("Export del CRM vacío")
    if t[0] in "[{":
        data = json.loads(t)
        data = data.get("data", data) if isinstance(data, dict) else data
        if not isinstance(data, list):
            raise ValueError("El JSON del CRM debe ser una lista de objetos")
        rows = [{_key(k): v for k, v in r.items()} for r in data if isinstance(r, dict)]
    else:
        try:
            dialect = csv.Sniffer().sniff(t[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = [{_key(k): v for k, v in r.items() if k} for r in csv.DictReader(io.StringIO(t), dialect=dialect)]
    out = []
    for r in rows:
        pick = {f: next((r[_key(c)] for c in sorted(cands) if str(r.get(_key(c)) or "").strip()), "")
                for f, cands in LEAD_STATUS_COLUMNS.items()}
        stage = STAGE_ALIASES.get(_key(pick["stage"]))
        if not stage:
            continue
        value = parse_amount(pick["value"])
        lid = str(pick["lead_id"]).strip()
        out.append({"lead_id": lid if re.fullmatch(r"\d{6,20}", lid) else "", "email": norm_email(pick["email"]),
                    "phone": norm_phone(pick["phone"]), "stage": stage, "value": max(0.0, value),
                    "updated_ts": _ts(pick["updated"])})
    if not out:
        raise ValueError("El export del CRM no tiene filas con estado reconocible (cualificado, cita, venta, basura…)")
    return out


def merge_statuses(leads: list[dict[str, Any]], statuses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Asigna a cada lead su etapa MÁS avanzada del CRM (por lead_id, luego email, luego teléfono)."""
    by: dict[tuple[str, str], dict[str, Any]] = {}
    for s in statuses:
        for k in ("lead_id", "email", "phone"):
            if s.get(k):
                prev = by.get((k, s[k]))
                if not prev or STAGE_RANK[s["stage"]] > STAGE_RANK[prev["stage"]]:
                    by[(k, s[k])] = s
    out = []
    for lead in leads:
        pii = lead.get("pii", {})
        match = by.get(("lead_id", lead["lead_id"])) or by.get(("email", pii.get("email", ""))) \
            or by.get(("phone", pii.get("phone", "")))
        out.append({**lead, "stage": match["stage"] if match else "new",
                    "value": match["value"] if match else 0.0,
                    "stage_ts": (match or {}).get("updated_ts")})
    return out


def quality_by_ad(leads: list[dict[str, Any]], spend_by_ad: dict[str, float] | None = None) -> list[dict[str, Any]]:
    """Leads, % basura, cualificados, ventas y coste por lead cualificado (si hay gasto) por anuncio."""
    agg: dict[str, dict[str, Any]] = {}
    for lead in leads:
        k = lead.get("ad_id") or "(orgánico/sin anuncio)"
        a = agg.setdefault(k, {"ad_id": k, "ad_name": lead.get("ad_name", ""), "leads": 0, "junk": 0,
                               "qualified": 0, "sales": 0, "revenue": 0.0})
        a["leads"] += 1
        st = lead.get("stage", "new")
        a["junk"] += st == "junk"
        a["qualified"] += STAGE_RANK.get(st, 0) >= STAGE_RANK["qualified"]
        a["sales"] += st == "sale"
        a["revenue"] += lead.get("value", 0.0) if st == "sale" else 0.0
    rows = []
    for a in agg.values():
        spend = (spend_by_ad or {}).get(a["ad_id"])
        a["junk_rate"] = round(a["junk"] / a["leads"], 3)
        a["qualified_rate"] = round(a["qualified"] / a["leads"], 3)
        a["spend"] = spend
        a["cpl"] = round(spend / a["leads"], 2) if spend else None
        a["cost_per_qualified"] = round(spend / a["qualified"], 2) if spend and a["qualified"] else None
        a["cost_per_sale"] = round(spend / a["sales"], 2) if spend and a["sales"] else None
        rows.append(a)
    return sorted(rows, key=lambda r: (-r["qualified"], r["junk_rate"]))


def to_crm_rows(leads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Agregado por anuncio en el formato de `--crm` (calidad de leads en el informe y el autopiloto)."""
    return [{"ad_id": r["ad_id"], "ad_name": r["ad_name"], "qualified": r["qualified"], "sales": r["sales"],
             "revenue": round(r["revenue"], 2)} for r in quality_by_ad(leads) if r["ad_id"].isdigit()]


# ---------------------------------------------------------------------------------------------- CAPI
def build_capi_events(leads: list[dict[str, Any]], crm_name: str = "CRM",
                      event_names: dict[str, str] | None = None, currency: str = "EUR",
                      now: int | None = None) -> dict[str, Any]:
    """Eventos de servidor (Conversions API) para las etapas avanzadas del CRM.

    Formato de «conversion leads»: action_source=system_generated, user_data.lead_id (+ em/ph hasheados),
    custom_data.lead_event_source. event_id determinista (lead+etapa) para que Meta deduplique reenvíos.
    Se omiten eventos de más de 7 días (Meta los rechaza) y leads sin identificador.
    """
    names = {**DEFAULT_EVENT_NAMES, **(event_names or {})}
    now = int(now or dt.datetime.now(dt.timezone.utc).timestamp())
    events, skipped = [], {"old": 0, "no_id": 0, "stage_not_sent": 0}
    for lead in leads:
        st = lead.get("stage", "new")
        if st not in names:
            skipped["stage_not_sent"] += 1
            continue
        t = int(lead.get("stage_ts") or now)
        if t > now:
            t = now
        if now - t > CAPI_MAX_AGE_DAYS * 86400:
            skipped["old"] += 1
            continue
        pii = lead.get("pii", {})
        ud: dict[str, Any] = {}
        if re.fullmatch(r"\d{6,20}", str(lead.get("lead_id", ""))):
            ud["lead_id"] = int(lead["lead_id"])
        if pii.get("email"):
            ud["em"] = [sha256(pii["email"])]
        if pii.get("phone"):
            ud["ph"] = [sha256(pii["phone"])]
        if not ud:
            skipped["no_id"] += 1
            continue
        cd: dict[str, Any] = {"event_source": "crm", "lead_event_source": str(crm_name)[:50]}
        if st == "sale" and lead.get("value"):
            cd.update(value=round(float(lead["value"]), 2), currency=currency)
        events.append({"event_name": names[st], "event_time": t, "action_source": "system_generated",
                       "event_id": sha256(f"{lead.get('lead_id') or pii.get('email')}:{st}")[:32],
                       "user_data": ud, "custom_data": cd})
    by_event: dict[str, int] = {}
    for e in events:
        by_event[e["event_name"]] = by_event.get(e["event_name"], 0) + 1
    return {"events": events, "count": len(events), "by_event": by_event, "skipped": skipped}


# ---------------------------------------------------------------------------------------------- webhooks
def verify_subscription(params: dict[str, str], verify_token: str) -> str | None:
    """GET de verificación del webhook: devuelve hub.challenge si el token coincide; si no, None."""
    if not verify_token:
        return None
    if params.get("hub.mode") == "subscribe" and hmac.compare_digest(str(params.get("hub.verify_token", "")),
                                                                     verify_token):
        ch = str(params.get("hub.challenge", ""))
        return ch if re.fullmatch(r"[A-Za-z0-9_\-]{1,128}", ch) else None
    return None


def verify_signature(body: bytes, header: str | None, app_secret: str) -> bool:
    """X-Hub-Signature-256: sha256=<HMAC del cuerpo con el app secret>. Sin secreto → rechaza (fail-closed)."""
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:].strip())


def parse_leadgen_webhook(payload: Any) -> list[dict[str, str]]:
    """Notificaciones `leadgen` de una página → [{leadgen_id, form_id, ad_id, page_id, created_time}].
    El webhook NO trae los datos del lead: hay que pedirlos con `client.lead(leadgen_id)`."""
    out = []
    if not isinstance(payload, dict) or payload.get("object") != "page":
        return out
    for entry in payload.get("entry") or []:
        for ch in (entry or {}).get("changes") or []:
            if not isinstance(ch, dict) or ch.get("field") != "leadgen":
                continue
            v = ch.get("value") or {}
            lid = str(v.get("leadgen_id", ""))
            if re.fullmatch(r"\d+", lid):
                out.append({"leadgen_id": lid, "form_id": str(v.get("form_id", "")), "ad_id": str(v.get("ad_id", "")),
                            "page_id": str(v.get("page_id", entry.get("id", ""))),
                            "created_time": str(v.get("created_time", ""))})
    return out
