"""Auditoría automática de un campaign spec (Agente 4, parte determinista)."""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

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
# Marcadores de texto pendiente: SOLO en mayúsculas (en español «todo» o «pendiente» son palabras normales)
PLACEHOLDER_RE = re.compile(r"\b(PENDIENTE|TODO|XXX)\b|(?i:\blorem\b|\btbd\b)|"
                            r"\{\{\s*(?!campaign\.|adset\.|ad\.|placement|site_source|product\.)")
NAME_RE = re.compile(r"^[A-Z0-9]+(_[A-Za-z0-9\-]+){3,}$")

# Políticas de Meta: ver policy.py (normaliza el texto y separa riesgos BLOQUEANTES de avisos)
from .policy import POLICY_PATTERNS, SENSITIVE_INTERESTS, VALID_SPECIAL, scan, special_categories_needed  # noqa: E402

__all__ = ["POLICY_PATTERNS", "Report", "validate_spec"]   # POLICY_PATTERNS se reexporta por compatibilidad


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


def _f(v: Any) -> float:
    try:
        f = float(v) if v is not None and not isinstance(v, bool) else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return f if math.isfinite(f) else 0.0


def _lifetime_daily(obj: dict, r: "Report") -> float:
    """lifetime_budget prorrateado por día (start_time→end_time) para aplicarle los mismos topes que al diario."""
    lt = _f(obj.get("lifetime_budget"))
    if not lt:
        return 0.0
    try:
        end = dt.datetime.fromisoformat(str(obj.get("end_time")).replace("Z", "+00:00"))
        start = dt.datetime.fromisoformat(str(obj.get("start_time")).replace("Z", "+00:00")) if obj.get("start_time") \
            else dt.datetime.now(end.tzinfo)
        days = max(1.0, (end - start).total_seconds() / 86400)
    except (TypeError, ValueError):
        return lt                       # sin fechas válidas: se trata como si se gastara en 1 día (prudente)
    return lt / days


def _texts(c: dict) -> list[tuple[str, str]]:
    return [(k, str(c.get(k, ""))) for k in ("hook", "primary_text", "headline", "description") if c.get(k)]


ASSET_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff"}


def assets_dir() -> Path:
    """Única carpeta desde la que se suben imágenes locales (evita que un spec suba archivos arbitrarios del equipo)."""
    return Path(os.environ.get("META_ADS_ASSETS_DIR") or ROOT / "assets").resolve()


def resolve_asset_path(value: Any) -> Path | None:
    """Ruta de image_path dentro de assets/ (relativa a esa carpeta o al repo); None si sale de ella."""
    base = assets_dir()
    raw = Path(str(value))
    for cand in ([raw] if raw.is_absolute() else [base / raw, ROOT / raw]):
        try:
            p = cand.resolve()
        except (OSError, RuntimeError):
            continue
        if p == base or base in p.parents:
            return p
    return None


def has_asset(c: dict[str, Any]) -> bool:
    if str(c.get("format", "")) == "CATALOG":       # Meta usa las imágenes del catálogo
        return True
    return bool(c.get("image_hash") or c.get("image_url") or c.get("video_id") or c.get("image_path")
                or c.get("video_file_url"))


def asset_problems(c: dict[str, Any]) -> list[str]:
    out = []
    if c.get("image_path"):
        p = resolve_asset_path(c["image_path"])
        if p is None:
            out.append(f"image_path fuera de la carpeta de assets ({assets_dir()}): no se sube")
        elif p.suffix.lower() not in ASSET_EXT:
            out.append(f"image_path con formato no admitido ({p.suffix or 'sin extensión'})")
        elif not p.is_file():
            out.append(f"image_path no existe: {p.name}")
    if c.get("video_file_url"):
        u = urllib.parse.urlparse(str(c["video_file_url"]))
        if u.scheme != "https" or not u.netloc:
            out.append("video_file_url debe ser una URL pública https")
    return out


def validate_spec(spec: dict[str, Any], account: dict[str, Any] | None = None) -> Report:
    r = Report()
    if not isinstance(spec, dict):
        r.errors.append("El spec debe ser un objeto JSON")
        return r
    account = account if isinstance(account, dict) else {}

    def as_dict(v: Any) -> dict:
        return v if isinstance(v, dict) else {}

    def as_list(name: str) -> list[dict]:
        v = spec.get(name) or []
        if not isinstance(v, list):
            r.errors.append(f"'{name}' debe ser una lista")
            return []
        bad = [x for x in v if not isinstance(x, dict)]
        if bad:
            r.errors.append(f"'{name}' contiene {len(bad)} elemento(s) que no son objetos")
        return [x for x in v if isinstance(x, dict)]

    camp = as_dict(spec.get("campaign"))
    adsets, creatives, ads = as_list("adsets"), as_list("creatives"), as_list("ads")
    meta = as_dict(spec.get("meta"))
    kpi = as_dict(spec.get("kpi")) or as_dict(account.get("kpi"))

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
    total_daily = _f(camp.get("daily_budget")) + _lifetime_daily(camp, r)
    for a in adsets:
        has_budget = bool(a.get("daily_budget") or a.get("lifetime_budget"))
        if cbo and has_budget:
            r.errors.append(f"Ad set '{a.get('name')}' tiene presupuesto pero la campaña usa CBO")
        if not cbo and not has_budget:
            r.errors.append(f"Ad set '{a.get('name')}' sin presupuesto y la campaña no usa CBO")
        if a.get("lifetime_budget") and not a.get("end_time"):
            r.errors.append(f"Ad set '{a.get('name')}' con lifetime_budget sin end_time")
        if not cbo:
            total_daily += _f(a.get("daily_budget")) + _lifetime_daily(a, r)

    if "spend_cap" in camp:
        cap = camp.get("spend_cap")
        if isinstance(cap, bool) or not isinstance(cap, (int, float)) or cap <= 0:
            r.errors.append("campaign.spend_cap debe ser un importe > 0 (tope de gasto total de la campaña)")
        elif cap < total_daily:
            r.warnings.append(f"spend_cap {cap:.2f} < presupuesto diario {total_daily:.2f}: la campaña se cortará el "
                              "primer día")
    approved = _f(meta.get("approved_budget_daily"))
    acc_cap = _f(as_dict(account.get("budget")).get("max_daily_account"))
    if acc_cap and approved > acc_cap:
        r.errors.append(f"approved_budget_daily {approved:.2f} supera el tope de la cuenta ({acc_cap:.2f}): el aprobado no "
                        "puede declararlo el propio spec por encima de la configuración")
    if not acc_cap:
        r.warnings.append("Sin topes de cuenta (account.budget.max_daily_account): el presupuesto «aprobado» solo lo "
                          "declara el spec. Configura topes en config/account.json")
    if not approved:
        r.errors.append("meta.approved_budget_daily no definido: el humano debe aprobar un presupuesto diario")
    elif total_daily > approved + 1e-9:
        r.errors.append(f"Presupuesto diario total {total_daily:.2f} > aprobado {approved:.2f}")
    max_acc = as_dict(account.get("budget")).get("max_daily_account")
    if max_acc and total_daily > _f(max_acc):
        r.errors.append(f"Presupuesto diario total {total_daily:.2f} > tope de cuenta {max_acc}")
    max_as = as_dict(account.get("budget")).get("max_daily_per_adset")
    for a in adsets:
        if max_as and _f(a.get("daily_budget")) > _f(max_as):
            r.errors.append(f"Ad set '{a.get('name')}' supera el tope por ad set ({max_as})")

    # ---------- B. Coherencia estratégica
    objective = camp.get("objective") if isinstance(camp.get("objective"), str) else str(camp.get("objective"))
    if objective not in OBJECTIVES:
        r.errors.append(f"Objetivo '{objective}' no válido (usa objetivos ODAX OUTCOME_*)")
    target_cpa = _f(kpi.get("target_cpa"))
    for a in adsets:
        goal = a.get("optimization_goal") if isinstance(a.get("optimization_goal"), str) else str(a.get("optimization_goal"))
        if objective in GOALS_BY_OBJECTIVE and goal not in GOALS_BY_OBJECTIVE[objective]:
            r.errors.append(f"Ad set '{a.get('name')}': optimization_goal {goal} incompatible con {objective}")
        if goal in {"OFFSITE_CONVERSIONS", "VALUE"}:
            po = a.get("promoted_object") if isinstance(a.get("promoted_object"), dict) else {}
            if po.get("product_set_id"):            # catálogo dinámico: el conjunto de productos sustituye al píxel
                if not re.fullmatch(r"\d+", str(po["product_set_id"])) or not po.get("custom_event_type"):
                    r.errors.append(f"Ad set '{a.get('name')}': catálogo requiere promoted_object.product_set_id "
                                    "numérico y custom_event_type")
            elif not (po.get("pixel_id") and po.get("custom_event_type")):
                r.errors.append(f"Ad set '{a.get('name')}': falta promoted_object.pixel_id/custom_event_type")
        if goal in {"LEAD_GENERATION", "QUALITY_LEAD"}:
            po = a.get("promoted_object") if isinstance(a.get("promoted_object"), dict) else {}
            if not str(po.get("page_id") or spec.get("page_id") or "").strip():
                r.errors.append(f"Ad set '{a.get('name')}': formulario instantáneo requiere promoted_object.page_id")
            if a.get("destination_type") not in (None, "ON_AD", "LEAD_FROM_MESSENGER", "LEAD_FROM_IG_DIRECT"):
                r.warnings.append(f"Ad set '{a.get('name')}': destination_type {a.get('destination_type')} inusual para formulario")
            for ad in ads:
                if str(ad.get("adset_key")) == str(a.get("key")):
                    cr = next((c for c in creatives if str(c.get("key")) == str(ad.get("creative_key"))), None)
                    fid = str((cr or {}).get("lead_gen_form_id") or "")
                    if cr is not None and not re.fullmatch(r"\d{5,}", fid):
                        r.errors.append(f"Anuncio '{ad.get('name')}': falta lead_gen_form_id válido (ID numérico del "
                                        "formulario instantáneo)")
        if objective == "OUTCOME_SALES" and goal in {"LINK_CLICKS", "LANDING_PAGE_VIEWS", "IMPRESSIONS", "REACH"}:
            r.warnings.append(f"Ad set '{a.get('name')}': campaña de ventas optimizando a {goal} (señal débil)")
        if not cbo and target_cpa and _f(a.get("daily_budget")) < target_cpa:
            r.warnings.append(f"Ad set '{a.get('name')}': presupuesto diario < 1× CPA objetivo ({target_cpa}); aprendizaje lento")
        bid = a.get("bid_amount")
        if bid and target_cpa and not (0.5 * target_cpa <= _f(bid) <= 3 * target_cpa):
            r.warnings.append(f"Ad set '{a.get('name')}': bid_amount {bid} fuera de 0.5–3× CPA objetivo")
        t = a.get("targeting") if isinstance(a.get("targeting"), dict) else {}
        if not t.get("geo_locations"):
            r.errors.append(f"Ad set '{a.get('name')}': targeting.geo_locations obligatorio")
        if camp.get("special_ad_categories") and (t.get("genders") or _f(t.get("age_min", 18)) > 18
                                                  or _f(t.get("age_max", 65)) < 65):
            r.errors.append(f"Ad set '{a.get('name')}': categoría especial no permite segmentar por edad/género")
    if target_cpa and total_daily and len(adsets) > max(1, int(total_daily / target_cpa)) + 1:
        r.warnings.append(f"{len(adsets)} ad sets para {total_daily:.0f}/día con CPA {target_cpa}: señal fragmentada, consolida")

    # Nomenclatura
    for label, name in [("Campaña", camp.get("name", ""))] + [("Ad set", a.get("name", "")) for a in adsets]:
        if name and not isinstance(name, str):
            r.errors.append(f"{label}: 'name' debe ser texto")
        elif name and not NAME_RE.match(name):
            r.warnings.append(f"{label} '{name}' no sigue la convención [OBJ]_[ETAPA]_[MERCADO]_[CONCEPTO]_[FECHA]")

    # Referencias
    adset_keys = {str(a.get("key")) for a in adsets}
    creative_keys = {str(c.get("key")) for c in creatives}
    for ad in ads:
        if str(ad.get("adset_key")) not in adset_keys:
            r.errors.append(f"Anuncio '{ad.get('name')}' referencia adset_key inexistente '{ad.get('adset_key')}'")
        if str(ad.get("creative_key")) not in creative_keys:
            r.errors.append(f"Anuncio '{ad.get('name')}' referencia creative_key inexistente '{ad.get('creative_key')}'")
    for k in adset_keys:
        n = sum(1 for ad in ads if str(ad.get("adset_key")) == k)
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
        if not has_asset(c):
            r.warnings.append(f"Creative '{name}': sin asset (image_hash/image_url/video_id/image_path/video_file_url); "
                              "requiere producción antes de crear el anuncio")
        for prob in asset_problems(c):
            r.errors.append(f"Creative '{name}': {prob}")
        for field_name, text in _texts(c):
            for hit in scan(text):
                msg = f"Creative '{name}' · {field_name}: «{hit['match']}» → {hit['why']}"
                if hit["level"] == "BLOCK":
                    r.errors.append("POLÍTICA (bloqueante) " + msg)
                else:
                    r.policy.append(msg)
    # ---------- E. Integridad del spec
    for label, coll, key in (("adset", adsets, "key"), ("creative", creatives, "key"), ("anuncio", ads, "name")):
        seen: set = set()
        for o in coll:
            v = str(o.get(key))
            if v in seen:
                r.errors.append(f"{label} duplicado: {key}='{v}'")
            seen.add(v)
    for label, obj, keys in [("Campaña", camp, ("daily_budget", "lifetime_budget"))] + \
            [(f"Ad set '{a.get('name')}'", a, ("daily_budget", "lifetime_budget", "bid_amount")) for a in adsets]:
        for k in keys:
            v = obj.get(k)
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0):
                r.errors.append(f"{label}: {k} debe ser un número > 0 en unidades de moneda (valor: {v!r})")
    for a in adsets:
        t = a.get("targeting") if isinstance(a.get("targeting"), dict) else {}
        amin, amax = t.get("age_min", 18), t.get("age_max", 65)
        if not isinstance(amin, int) or not isinstance(amax, int) or amin < 13 or amax > 65 or amin > amax:
            r.errors.append(f"Ad set '{a.get('name')}': rango de edad no válido ({amin}-{amax}); Meta admite 13–65")
        elif amin < 18:
            r.warnings.append(f"Ad set '{a.get('name')}': edad mínima {amin} < 18 (muchos productos lo prohíben)")
        for k in ("start_time", "end_time"):
            if a.get(k):
                try:
                    when = dt.datetime.fromisoformat(str(a[k]).replace("Z", "+00:00"))
                    now = dt.datetime.now(when.tzinfo) if when.tzinfo else dt.datetime.now()
                    if k == "end_time" and when <= now:
                        r.errors.append(f"Ad set '{a.get('name')}': end_time en el pasado")
                    if k == "start_time" and when < now - dt.timedelta(minutes=5):
                        r.warnings.append(f"Ad set '{a.get('name')}': start_time en el pasado (empezaría al activar)")
                except ValueError:
                    r.errors.append(f"Ad set '{a.get('name')}': {k} no es una fecha ISO-8601 válida")
    cats = camp.get("special_ad_categories") or []
    if not isinstance(cats, list):
        r.errors.append("special_ad_categories debe ser una lista")
        cats = []
    bad = [c for c in cats if c not in VALID_SPECIAL]
    if bad:
        r.errors.append(f"Categorías especiales no válidas: {bad} (válidas: {sorted(VALID_SPECIAL)})")
    acc_cats = set(account.get("special_ad_categories") or []) if isinstance(account.get("special_ad_categories"), list) else set()
    missing_acc = acc_cats - set(cats)
    if missing_acc:
        r.errors.append(f"La cuenta declara categorías especiales {sorted(missing_acc)} que el spec omite")
    copy_text = " ".join(str(c.get(k, "")) for c in creatives for k in ("hook", "primary_text", "headline", "description"))
    needed = special_categories_needed(copy_text, camp.get("name"), spec.get("meta", {}).get("brief_ref") if isinstance(
        spec.get("meta"), dict) else "")
    undeclared = needed - set(cats)
    if undeclared:
        r.errors.append(f"El contenido parece de categoría especial {sorted(undeclared)} sin declararla en "
                        "special_ad_categories (Meta lo exige y restringe la segmentación)")
    if cats:
        for a in adsets:
            t = a.get("targeting") if isinstance(a.get("targeting"), dict) else {}
            geo = t.get("geo_locations") if isinstance(t.get("geo_locations"), dict) else {}
            if geo.get("zips"):
                r.errors.append(f"Ad set '{a.get('name')}': categoría especial no permite segmentar por código postal")
            for loc in (geo.get("custom_locations") or []) + (geo.get("cities") or []):
                if isinstance(loc, dict) and loc.get("radius") is not None and _f(loc.get("radius")) < 15:
                    r.errors.append(f"Ad set '{a.get('name')}': categoría especial exige radio ≥ 15 km")
            ints = json.dumps(t.get("flexible_spec") or t.get("interests") or [], ensure_ascii=False)
            if SENSITIVE_INTERESTS.search(ints):
                r.errors.append(f"Ad set '{a.get('name')}': intereses sensibles no permitidos con categoría especial")
    for label, obj in [("Campaña", camp)] + [(f"Ad set '{a.get('name')}'", a) for a in adsets] + \
            [(f"Anuncio '{ad.get('name')}'", ad) for ad in ads]:
        for k in ("effective_status", "configured_status", "status_option"):
            if str(obj.get(k, "")).upper() in ("ACTIVE", "ENABLED", "INHERITED_FROM_SOURCE"):
                r.errors.append(f"{label}: {k}={obj.get(k)} no permitido (todo se crea en PAUSED)")
    if camp.get("special_ad_categories") and not camp.get("special_ad_category_country"):
        r.warnings.append("Categoría especial declarada sin special_ad_category_country (Meta lo exige: p. ej. [\"ES\"])")
    if spec.get("page_id") in (None, "", "000000000000000"):
        has_assets = any(has_asset(c) for c in creatives)
        (r.errors if has_assets else r.warnings).append(
            "page_id vacío o de ejemplo: obligatorio para crear las creatividades (Meta fallaría a mitad de creación)")
    for c in creatives:
        if (c.get("video_id") or c.get("video_file_url")) and not (c.get("image_hash") or c.get("image_url")
                                                                   or c.get("image_path")):
            r.errors.append(f"Creative '{c.get('name', c.get('key'))}': vídeo sin miniatura (image_hash o image_url): "
                            "Meta lo rechaza")
    for c in creatives:
        name = c.get("name", c.get("key"))
        for k in ("hook", "primary_text", "headline", "description", "link"):
            if c.get(k) and PLACEHOLDER_RE.search(str(c[k])):
                r.errors.append(f"Creative '{name}': {k} contiene texto pendiente/placeholder")
        if not str(c.get("primary_text", "")).strip() or not str(c.get("headline", "")).strip():
            r.errors.append(f"Creative '{name}': primary_text y headline son obligatorios")
        fmt_ = str(c.get("format", ""))
        if fmt_.startswith("VIDEO") and (c.get("image_hash") or c.get("image_url")) and not c.get("video_id"):
            r.warnings.append(f"Creative '{name}': formato {fmt_} pero solo hay imagen")
        if "{{product." in " ".join(str(c.get(k, "")) for k in ("hook", "primary_text", "headline", "description")) \
                and fmt_ != "CATALOG":
            r.errors.append(f"Creative '{name}': {{{{product.*}}}} solo funciona en creatividades de catálogo (CATALOG)")
        if fmt_ == "CATALOG":
            cat = spec.get("catalog") if isinstance(spec.get("catalog"), dict) else {}
            if not (re.fullmatch(r"\d+", str(cat.get("catalog_id", ""))) and
                    re.fullmatch(r"\d+", str(cat.get("product_set_id", "")))):
                r.errors.append(f"Creative '{name}': catálogo dinámico requiere spec.catalog.catalog_id y "
                                "product_set_id numéricos")
            elif str((camp.get("promoted_object") or {}).get("product_catalog_id", "")) != str(cat["catalog_id"]):
                r.errors.append("Campaña de catálogo: campaign.promoted_object.product_catalog_id debe ser el catálogo")
            for ad in ads:
                if str(ad.get("creative_key")) == str(c.get("key")):
                    a = next((x for x in adsets if str(x.get("key")) == str(ad.get("adset_key"))), {})
                    if str((a.get("promoted_object") or {}).get("product_set_id", "")) != str(cat.get("product_set_id")):
                        r.errors.append(f"Anuncio '{ad.get('name')}': su ad set debe promocionar el mismo product_set_id")
        if fmt_ == "CAROUSEL":
            r.warnings.append(f"Creative '{name}': carrusel — create_from_spec crea anuncio de enlace simple; "
                              "créalo vía MCP/Ads Manager con child_attachments")
    return r
