"""Auditoría automática de un campaign spec (Agente 4, parte determinista)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

OBJECTIVES = {"OUTCOME_SALES", "OUTCOME_LEADS", "OUTCOME_ENGAGEMENT", "OUTCOME_TRAFFIC",
              "OUTCOME_AWARENESS", "OUTCOME_APP_PROMOTION"}
GOALS_BY_OBJECTIVE = {
    "OUTCOME_SALES": {"OFFSITE_CONVERSIONS", "VALUE", "LINK_CLICKS", "LANDING_PAGE_VIEWS", "CONVERSATIONS", "IMPRESSIONS", "REACH"},
    "OUTCOME_LEADS": {"OFFSITE_CONVERSIONS", "LEAD_GENERATION", "QUALITY_LEAD", "CONVERSATIONS", "LINK_CLICKS", "LANDING_PAGE_VIEWS"},
    "OUTCOME_TRAFFIC": {"LINK_CLICKS", "LANDING_PAGE_VIEWS", "IMPRESSIONS", "REACH", "CONVERSATIONS"},
    "OUTCOME_ENGAGEMENT": {"POST_ENGAGEMENT", "THRUPLAY", "CONVERSATIONS", "LINK_CLICKS", "IMPRESSIONS", "REACH"},
    "OUTCOME_AWARENESS": {"REACH", "IMPRESSIONS", "THRUPLAY"},
    "OUTCOME_APP_PROMOTION": {"APP_INSTALLS", "OFFSITE_CONVERSIONS", "VALUE", "LINK_CLICKS"},
}
CTAS = {"SHOP_NOW", "LEARN_MORE", "SIGN_UP", "SUBSCRIBE", "GET_OFFER", "BOOK_TRAVEL", "CONTACT_US", "DOWNLOAD",
        "APPLY_NOW", "GET_QUOTE", "ORDER_NOW", "WHATSAPP_MESSAGE", "SEND_MESSAGE", "BOOK_NOW", "BUY_NOW",
        "GET_STARTED", "SEE_MORE", "REQUEST_TIME", "INSTALL_APP", "WATCH_MORE", "DONATE_NOW", "NO_BUTTON"}
NAME_RE = re.compile(r"^[A-Z0-9]+(_[A-Za-z0-9\-]+){3,}$")

# (patrón, motivo). Riesgos habituales de rechazo por políticas de publicidad de Meta (ES/EN).
POLICY_PATTERNS: list[tuple[str, str]] = [
    (r"¿\s*(tienes|sufres|padeces|estás|eres|te sientes)\b", "Pregunta que puede afirmar atributos personales del usuario"),
    (r"\b(tu|tus)\s+(diabetes|deudas?|depresi[oó]n|ansiedad|sobrepeso|obesidad|calvicie|acn[eé]|enfermedad|divorcio|religi[oó]n)\b",
     "Referencia a atributo personal (salud/finanzas/vida privada)"),
    (r"\b(do you|are you)\s+(suffer|struggling|overweight|in debt|depressed)", "Personal attributes (EN)"),
    (r"garantizad[oa]s?|100\s?%\s*(seguro|efectivo|garantizado)|resultados? asegurados?", "Promesa de resultado garantizado"),
    (r"\bcura(r|s)?\b|\bmilagro(so)?\b", "Claim de salud no permitido"),
    (r"pierde\s+\d+\s*(kg|kilos|libras)|adelgaza\s+\d+", "Pérdida de peso con cifra/plazo"),
    (r"gana(r|s)?\s+[\d.,]+\s*(€|\$|euros|d[oó]lares).{0,25}(al|por|cada)\s+(d[ií]a|mes|semana)", "Promesa de ingresos"),
    (r"\bsin riesgo\b|\bdinero f[aá]cil\b|hazte rico", "Claim financiero engañoso"),
    (r"antes\s+y\s+despu[eé]s|before\s+and\s+after", "Antes/después: revisar que no sea engañoso"),
    (r"\b(solo hoy|últimas? \d+ unidades|quedan \d+)\b", "Urgencia: verificar que sea real y demostrable"),
]


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    policy: list[str] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        if self.errors:
            return "BLOQUEADO"
        return "APROBADO CON CAMBIOS" if (self.warnings or self.policy) else "APROBADO"

    def as_dict(self) -> dict[str, Any]:
        return {"verdict": self.verdict, "all_paused": not any("PAUSED" in e for e in self.errors),
                "errors": self.errors, "warnings": self.warnings, "policy_risks": self.policy}


def _texts(c: dict) -> list[tuple[str, str]]:
    return [(k, str(c.get(k, ""))) for k in ("hook", "primary_text", "headline", "description") if c.get(k)]


def validate_spec(spec: dict[str, Any], account: dict[str, Any] | None = None) -> Report:
    r = Report()
    account = account or {}
    camp = spec.get("campaign") or {}
    adsets = spec.get("adsets") or []
    creatives = spec.get("creatives") or []
    ads = spec.get("ads") or []
    meta = spec.get("meta") or {}
    kpi = spec.get("kpi") or account.get("kpi") or {}

    for k in ("meta", "account_id", "campaign", "adsets", "creatives", "ads"):
        if not spec.get(k):
            r.errors.append(f"Falta '{k}' en el spec")

    # ---------- A. Seguridad de gasto
    def need_paused(obj: dict, label: str) -> None:
        if str(obj.get("status", "")).upper() != "PAUSED":
            r.errors.append(f"{label}: status='{obj.get('status')}' — debe ser PAUSED")

    need_paused(camp, f"Campaña '{camp.get('name')}'")
    for a in adsets:
        need_paused(a, f"Ad set '{a.get('name')}'")
    for ad in ads:
        need_paused(ad, f"Anuncio '{ad.get('name')}'")

    if not re.match(r"^act_\d+$", str(spec.get("account_id", ""))):
        r.errors.append("account_id debe tener formato act_<números>")
    if account.get("ad_account_id") and spec.get("account_id") != account["ad_account_id"]:
        r.errors.append(f"account_id {spec.get('account_id')} ≠ cuenta configurada {account['ad_account_id']}")
    if account.get("currency") and meta.get("currency") and meta["currency"] != account["currency"]:
        r.errors.append(f"Moneda del spec {meta['currency']} ≠ moneda de la cuenta {account['currency']}")

    cbo = bool(camp.get("daily_budget") or camp.get("lifetime_budget"))
    if camp.get("lifetime_budget") and not camp.get("end_time"):
        r.errors.append("Campaña con lifetime_budget sin end_time")
    total_daily = float(camp.get("daily_budget") or 0)
    for a in adsets:
        has_budget = bool(a.get("daily_budget") or a.get("lifetime_budget"))
        if cbo and has_budget:
            r.errors.append(f"Ad set '{a.get('name')}' tiene presupuesto pero la campaña usa CBO")
        if not cbo and not has_budget:
            r.errors.append(f"Ad set '{a.get('name')}' sin presupuesto y la campaña no usa CBO")
        if a.get("lifetime_budget") and not a.get("end_time"):
            r.errors.append(f"Ad set '{a.get('name')}' con lifetime_budget sin end_time")
        if not cbo:
            total_daily += float(a.get("daily_budget") or 0)

    approved = float(meta.get("approved_budget_daily") or 0)
    if not approved:
        r.errors.append("meta.approved_budget_daily no definido: el humano debe aprobar un presupuesto diario")
    elif total_daily > approved + 1e-9:
        r.errors.append(f"Presupuesto diario total {total_daily:.2f} > aprobado {approved:.2f}")
    max_acc = (account.get("budget") or {}).get("max_daily_account")
    if max_acc and total_daily > float(max_acc):
        r.errors.append(f"Presupuesto diario total {total_daily:.2f} > tope de cuenta {max_acc}")
    max_as = (account.get("budget") or {}).get("max_daily_per_adset")
    for a in adsets:
        if max_as and float(a.get("daily_budget") or 0) > float(max_as):
            r.errors.append(f"Ad set '{a.get('name')}' supera el tope por ad set ({max_as})")

    # ---------- B. Coherencia estratégica
    objective = camp.get("objective")
    if objective not in OBJECTIVES:
        r.errors.append(f"Objetivo '{objective}' no válido (usa objetivos ODAX OUTCOME_*)")
    target_cpa = float(kpi.get("target_cpa") or 0)
    for a in adsets:
        goal = a.get("optimization_goal")
        if objective in GOALS_BY_OBJECTIVE and goal not in GOALS_BY_OBJECTIVE[objective]:
            r.errors.append(f"Ad set '{a.get('name')}': optimization_goal {goal} incompatible con {objective}")
        if goal in {"OFFSITE_CONVERSIONS", "VALUE"}:
            po = a.get("promoted_object") or {}
            if not (po.get("pixel_id") and po.get("custom_event_type")):
                r.errors.append(f"Ad set '{a.get('name')}': falta promoted_object.pixel_id/custom_event_type")
        if objective == "OUTCOME_SALES" and goal in {"LINK_CLICKS", "LANDING_PAGE_VIEWS", "IMPRESSIONS", "REACH"}:
            r.warnings.append(f"Ad set '{a.get('name')}': campaña de ventas optimizando a {goal} (señal débil)")
        if not cbo and target_cpa and float(a.get("daily_budget") or 0) < target_cpa:
            r.warnings.append(f"Ad set '{a.get('name')}': presupuesto diario < 1× CPA objetivo ({target_cpa}); aprendizaje lento")
        bid = a.get("bid_amount")
        if bid and target_cpa and not (0.5 * target_cpa <= float(bid) <= 3 * target_cpa):
            r.warnings.append(f"Ad set '{a.get('name')}': bid_amount {bid} fuera de 0.5–3× CPA objetivo")
        t = a.get("targeting") or {}
        if not t.get("geo_locations"):
            r.errors.append(f"Ad set '{a.get('name')}': targeting.geo_locations obligatorio")
        if camp.get("special_ad_categories") and (t.get("genders") or (t.get("age_min", 18) > 18)
                                                  or (t.get("age_max", 65) < 65)):
            r.errors.append(f"Ad set '{a.get('name')}': categoría especial no permite segmentar por edad/género")
    if target_cpa and total_daily and len(adsets) > max(1, int(total_daily / target_cpa)) + 1:
        r.warnings.append(f"{len(adsets)} ad sets para {total_daily:.0f}/día con CPA {target_cpa}: señal fragmentada, consolida")

    # Nomenclatura
    for label, name in [("Campaña", camp.get("name", ""))] + [("Ad set", a.get("name", "")) for a in adsets]:
        if name and not NAME_RE.match(name):
            r.warnings.append(f"{label} '{name}' no sigue la convención [OBJ]_[ETAPA]_[MERCADO]_[CONCEPTO]_[FECHA]")

    # Referencias
    adset_keys = {a.get("key") for a in adsets}
    creative_keys = {c.get("key") for c in creatives}
    for ad in ads:
        if ad.get("adset_key") not in adset_keys:
            r.errors.append(f"Anuncio '{ad.get('name')}' referencia adset_key inexistente '{ad.get('adset_key')}'")
        if ad.get("creative_key") not in creative_keys:
            r.errors.append(f"Anuncio '{ad.get('name')}' referencia creative_key inexistente '{ad.get('creative_key')}'")
    for k in adset_keys:
        n = sum(1 for ad in ads if ad.get("adset_key") == k)
        if n < 2:
            r.warnings.append(f"Ad set '{k}' con {n} anuncio(s): mínimo recomendado 3")
        elif n > 8:
            r.warnings.append(f"Ad set '{k}' con {n} anuncios: > 8 diluye el gasto entre variaciones")

    # ---------- C/D. Creatividades, políticas, URLs
    for c in creatives:
        name = c.get("name", c.get("key"))
        link = str(c.get("link", ""))
        if not link.startswith("https://"):
            r.errors.append(f"Creative '{name}': link debe ser https:// ({link or 'vacío'})")
        if "utm_" not in link and "utm_" not in str(c.get("url_tags", "")):
            r.warnings.append(f"Creative '{name}': sin UTMs (url_tags)")
        if str(c.get("cta", "")).upper() not in CTAS:
            r.errors.append(f"Creative '{name}': CTA '{c.get('cta')}' no válido")
        if len(str(c.get("headline", ""))) > 40:
            r.warnings.append(f"Creative '{name}': headline > 40 caracteres (se truncará)")
        first_line = str(c.get("primary_text", "")).split("\n")[0]
        if len(first_line) > 125:
            r.warnings.append(f"Creative '{name}': primera línea > 125 caracteres (corte en 'Ver más')")
        if len(str(c.get("description", ""))) > 30:
            r.warnings.append(f"Creative '{name}': descripción > 30 caracteres")
        if not (c.get("image_hash") or c.get("image_url") or c.get("video_id")):
            r.warnings.append(f"Creative '{name}': sin asset (image_hash/image_url/video_id); requiere producción antes de crear el anuncio")
        for field_name, text in _texts(c):
            for pat, why in POLICY_PATTERNS:
                m = re.search(pat, text, re.I)
                if m:
                    r.policy.append(f"Creative '{name}' · {field_name}: «{m.group(0)}» → {why}")
    return r
