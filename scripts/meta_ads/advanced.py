"""Métricas avanzadas: embudo, rentabilidad (POAS), ritmo mensual, concentración, análisis creativo por
ángulo/formato/hook, confianza estadística, elasticidad del escalado, retención de video y desgloses.

Todo es determinista y serializable (lo consumen el dashboard HTML, la app web y los agentes).
"""
from __future__ import annotations

import calendar
import datetime as dt
import math
import re
from collections import defaultdict
from typing import Any, Iterable

from .metrics import ADDITIVE, BREAKDOWN_KEYS, Row

DEFAULT_BENCH = {
    "landing_page_view_rate_pct": 70, "add_to_cart_rate_pct": 6, "initiate_checkout_rate_pct": 40,
    "purchase_from_checkout_pct": 45, "lead_from_lpv_pct": 8, "min_clicks_for_confidence": 30,
    "confidence_level": 0.95, "elasticity_min_days": 10, "elasticity_threshold": 0.3,
    "elasticity_min_spend_cv": 0.15,
}
FORMAT_TOKENS = {"VID": "Video", "VIDEO": "Video", "REEL": "Video", "IMG": "Imagen", "IMAGE": "Imagen",
                 "IMAGEN": "Imagen", "EST": "Imagen", "CAR": "Carrusel", "CAROUSEL": "Carrusel", "CARRUSEL": "Carrusel",
                 "UGC": "UGC", "COL": "Colección", "DPA": "Catálogo", "CAT": "Catálogo"}
ANGLE_PATTERNS = [
    ("Dolor", r"DOLOR(ES)?|PAIN|PROBLEMAS?"), ("Deseo", r"DESEOS?|DESIRE|SUENOS?|DREAMS?"),
    ("Prueba social", r"PRUEBA_?SOCIAL|SOCIAL_?PROOF|TESTIMONIOS?|TESTIMONIALS?|RESENAS?|REVIEWS?|UGC_?PS"),
    ("Objeción", r"OBJECION(ES)?|OBJECTIONS?|PRECIO|PRICE|FAQ"),
    ("Mecanismo", r"MECANISMO|MECHANISM|COMO_?FUNCIONA|DEMO"),
    ("Urgencia/oferta", r"URGENCIA|URGENCY|OFERTAS?|OFFERS?|PROMO|DESCUENTOS?|BF|BLACK_?FRIDAY|SALE"),
]
BREAKDOWN_LABELS = {"publisher_platform": "Plataforma", "platform_position": "Ubicación", "impression_device": "Dispositivo",
                    "device_platform": "Sistema", "age": "Edad", "gender": "Sexo", "country": "País", "region": "Región"}


def _sum_rows(rows: Iterable[Row], name: str = "") -> Row:
    t = Row(level="group", id=name, name=name)
    for r in rows:
        for f in ADDITIVE:
            setattr(t, f, getattr(t, f) + getattr(r, f))
    return t


def _pct(a: float, b: float) -> float | None:
    return a / b * 100 if b else None


def _stats(r: Row) -> dict[str, Any]:
    return {"spend": r.spend, "impressions": r.impressions, "link_clicks": r.link_clicks, "conversions": r.conversions,
            "conversion_value": r.conversion_value, "cpa": r.cpa, "roas": r.roas, "ctr_link": r.ctr_link, "cpm": r.cpm,
            "cvr": r.cvr, "hook_rate": r.hook_rate, "hold_rate": r.hold_rate}


# ------------------------------------------------------------------------------------------------ embudo
def funnel(tot: Row, prev: Row | None, bench: dict, event: str) -> dict[str, Any]:
    is_lead = event in ("lead", "complete_registration", "schedule", "messaging")
    conv_label = {"purchase": "Compras", "lead": "Leads"}.get(event, "Conversiones")
    raw_steps = [
        ("impressions", "Impresiones", None, None),
        ("link_clicks", "Clics en el enlace", "ctr_link", None),
        ("landing_page_views", "Visitas a la landing", "lpv", bench["landing_page_view_rate_pct"]),
    ]
    if not is_lead:
        raw_steps += [("add_to_cart", "Añadir al carrito", "atc", bench["add_to_cart_rate_pct"]),
                      ("initiate_checkout", "Pago iniciado", "ic", bench["initiate_checkout_rate_pct"])]
    raw_steps.append(("conversions", conv_label, "conv",
                      bench["lead_from_lpv_pct"] if is_lead else bench["purchase_from_checkout_pct"]))

    steps: list[dict[str, Any]] = []
    prev_count = prev_prev = None
    for field, label, _key, bm in raw_steps:
        count = getattr(tot, field)
        pcount = getattr(prev, field) if prev else None
        if field not in ("impressions", "link_clicks", "conversions") and not count:
            continue                       # paso sin datos (p. ej. sin píxel de ATC)
        rate = _pct(count, prev_count) if prev_count is not None else None
        prate = _pct(pcount, prev_prev) if (prev and prev_prev is not None and pcount is not None) else None
        if field == "conversions" and not is_lead and not any(s["field"] == "initiate_checkout" for s in steps):
            bm = None                      # sin pago iniciado la referencia no es comparable
        steps.append({
            "field": field, "label": label, "count": count,
            "rate_from_previous_pct": rate, "rate_delta_pp": (rate - prate) if rate is not None and prate is not None else None,
            "rate_from_impressions_pct": _pct(count, tot.impressions) if field != "impressions" else 100.0,
            "cost_per": tot.spend / count if count else None,
            "benchmark_pct": bm, "below_benchmark": bool(bm and rate is not None and rate < bm),
        })
        prev_count = count
        prev_prev = pcount
    weak = [s for s in steps if s["below_benchmark"]]
    worst = min(weak, key=lambda s: s["rate_from_previous_pct"] / s["benchmark_pct"]) if weak else None
    return {"steps": steps, "worst_step": worst["label"] if worst else None,
            "worst_gap_pct": (worst["rate_from_previous_pct"] / worst["benchmark_pct"] * 100 - 100) if worst else None}


# ------------------------------------------------------------------------------------------------ rentabilidad
def economics(tot: Row, items: list[dict], margin: float | None, target_cpa: float | None,
              kill_label: str = "PAUSAR") -> dict[str, Any]:
    out: dict[str, Any] = {"gross_margin": margin, "revenue": tot.conversion_value, "spend": tot.spend,
                           "roas": tot.roas, "aov": tot.aov}
    if margin:
        gp = tot.conversion_value * margin
        out.update({
            "gross_profit": gp, "contribution": gp - tot.spend, "poas": gp / tot.spend if tot.spend else None,
            "breakeven_roas": 1 / margin, "breakeven_cpa": (tot.aov * margin) if tot.aov else None,
            "contribution_per_conversion": (gp - tot.spend) / tot.conversions if tot.conversions else None,
            "profitable": gp >= tot.spend,
        })
    if target_cpa:
        out["excess_cost_over_target"] = sum(max(0.0, i["spend"] - i["conversions"] * target_cpa) for i in items)
        out["target_cpa"] = target_cpa
    out["spend_on_kill"] = sum(i["spend"] for i in items if i.get("decision") == kill_label)
    return out


# ------------------------------------------------------------------------------------------------ ritmo
def pacing(tot: Row, since: str, until: str, margin: float | None) -> dict[str, Any] | None:
    try:
        s, u = dt.date.fromisoformat(since), dt.date.fromisoformat(until)
    except (TypeError, ValueError):
        return None
    days = (u - s).days + 1
    if days <= 0:
        return None
    dim = calendar.monthrange(u.year, u.month)[1]
    f = dim / days
    proj = {"days_in_period": days, "month": u.strftime("%Y-%m"), "days_in_month": dim,
            "daily_spend": tot.spend / days, "daily_conversions": tot.conversions / days,
            "month_spend": tot.spend * f, "month_conversions": tot.conversions * f,
            "month_revenue": tot.conversion_value * f}
    if margin:
        proj["month_contribution"] = (tot.conversion_value * margin - tot.spend) * f
    return proj


# ------------------------------------------------------------------------------------------------ concentración
def concentration(items: list[dict]) -> dict[str, Any]:
    spends = sorted((i["spend"] for i in items), reverse=True)
    total = sum(spends)
    n = len(spends)
    if not total or not n:
        return {"n": n}
    acc, n80 = 0.0, 0
    for sp in spends:
        acc += sp
        n80 += 1
        if acc >= 0.8 * total:
            break
    top_k = max(1, math.ceil(n * 0.2))
    by_spend = sorted(items, key=lambda i: -i["spend"])
    tot_conv = sum(i["conversions"] for i in items)
    hhi = sum((sp / total) ** 2 for sp in spends)
    return {"n": n, "ads_for_80pct_spend": n80, "top20_count": top_k,
            "top20_spend_share_pct": sum(i["spend"] for i in by_spend[:top_k]) / total * 100,
            "top20_conversion_share_pct": (sum(i["conversions"] for i in by_spend[:top_k]) / tot_conv * 100) if tot_conv else None,
            "hhi": hhi, "effective_ads": (1 / hhi) if hhi else None,
            "pareto": _pareto(by_spend, total)}


def _pareto(by_spend: list[dict], total: float, limit: int = 50) -> list[dict[str, Any]]:
    out, acc = [], 0.0
    for i in by_spend[:limit]:                     # O(n) y acotado: el HTML no crece sin límite con miles de anuncios
        acc += i["spend"]
        out.append({"name": i["name"], "spend": i["spend"], "cum_share_pct": acc / total * 100})
    return out


# ------------------------------------------------------------------------------------------------ creativo
def parse_creative_name(name: str) -> dict[str, str | None]:
    up = re.sub(r"[^A-Z0-9_]+", "_", (name or "").upper())
    toks = [t for t in up.split("_") if t]
    fmt = next((FORMAT_TOKENS[t] for t in toks if t in FORMAT_TOKENS), None)
    angle = next((label for label, pat in ANGLE_PATTERNS if re.search(rf"(^|_)({pat})(?=_|$|\d)", up)), None)
    hook = next((t for t in toks if re.fullmatch(r"H\d{1,2}|HOOK\d{1,2}", t)), None)
    if hook:
        hook = "H" + re.sub(r"\D", "", hook)
    return {"format": fmt, "angle": angle, "hook": hook}


def creative_dimensions(rows: list[Row]) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, dict[str, list[Row]]] = {"angle": defaultdict(list), "format": defaultdict(list),
                                               "hook": defaultdict(list)}
    for r in rows:
        meta = parse_creative_name(r.name)
        for dim in groups:
            groups[dim][meta[dim] or "Sin clasificar"].append(r)
    total = sum(r.spend for r in rows) or 1
    out: dict[str, list[dict[str, Any]]] = {}
    for dim, g in groups.items():
        lst = []
        for key, rs in g.items():
            t = _sum_rows(rs, key)
            lst.append({"key": key, "ads": len(rs), "share_of_spend_pct": t.spend / total * 100, **_stats(t)})
        out[dim] = sorted(lst, key=lambda x: -x["spend"])
    return out


# ------------------------------------------------------------------------------------------------ estadística
def _z_crit(level: float) -> float:
    return {0.9: 1.6449, 0.95: 1.96, 0.99: 2.5758}.get(round(level, 2), 1.96)


def wilson(successes: float, n: float, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    p = min(1.0, max(0.0, successes / n))
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def two_prop_p_value(x1: float, n1: float, x2: float, n2: float) -> float | None:
    if n1 <= 0 or n2 <= 0:
        return None
    p = (x1 + x2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se == 0:
        return None
    z = (x1 / n1 - x2 / n2) / se
    return math.erfc(abs(z) / math.sqrt(2))


def confidence(items: list[dict], bench: dict) -> dict[str, Any]:
    """CVR (conversiones / clics) de cada anuncio con IC de Wilson y test vs. el resto de anuncios de PROSPECCIÓN.

    Corrección de Holm-Bonferroni por comparaciones múltiples: con 6 anuncios, un p = 0,034 aislado ya no es
    significativo. El retargeting se excluye de la referencia (convierte más por naturaleza y sesgaría el test).
    """
    level = float(bench["confidence_level"])
    z = _z_crit(level)
    alpha = 1 - level
    min_clicks = bench["min_clicks_for_confidence"]
    from .analysis import is_retargeting
    prospecting = [i for i in items if not is_retargeting(i.get("adset_name", ""), i.get("campaign_name", ""), i["name"])]
    tot_c = sum(i["link_clicks"] for i in prospecting)
    tot_x = sum(min(i["conversions"], i["link_clicks"]) for i in prospecting)
    rows, tested = [], []
    for i in items:
        n, x = i["link_clicks"], min(i["conversions"], i["link_clicks"])
        rtg = i not in prospecting
        base = {"name": i["name"], "clicks": n, "conversions": i["conversions"], "cvr_pct": i["cvr"],
                "ci_low_pct": None, "ci_high_pct": None, "p_value": None, "p_adjusted": None, "retargeting": rtg}
        if n < min_clicks:
            rows.append({**base, "verdict": "Datos insuficientes"})
            continue
        lo, hi = wilson(x, n, z)
        base.update({"cvr_pct": x / n * 100, "ci_low_pct": lo * 100, "ci_high_pct": hi * 100})
        if rtg:
            rows.append({**base, "verdict": "No comparable (retargeting)"})
            continue
        rest_n, rest_x = tot_c - n, tot_x - x
        pv = two_prop_p_value(x, n, max(0.0, rest_x), rest_n) if rest_n > 0 else None
        base.update({"p_value": pv, "rest_cvr_pct": rest_x / rest_n * 100 if rest_n > 0 else None})
        rows.append(base)
        if pv is not None:
            tested.append(base)
    # Holm-Bonferroni
    m = len(tested)
    for rank, r in enumerate(sorted(tested, key=lambda r: r["p_value"])):
        r["p_adjusted"] = min(1.0, r["p_value"] * (m - rank))
    running = 0.0
    for r in sorted(tested, key=lambda r: r["p_value"]):
        running = max(running, r["p_adjusted"])
        r["p_adjusted"] = running
    for r in rows:
        if "verdict" in r:
            continue
        if r["p_adjusted"] is not None and r["p_adjusted"] < alpha and r.get("rest_cvr_pct") is not None:
            r["verdict"] = "Significativamente mejor" if r["cvr_pct"] > r["rest_cvr_pct"] else "Significativamente peor"
        else:
            r["verdict"] = "No concluyente"
    order = {"Significativamente mejor": 0, "No concluyente": 1, "Significativamente peor": 2,
             "No comparable (retargeting)": 3, "Datos insuficientes": 4}
    rows.sort(key=lambda r: (order[r["verdict"]], -(r["cvr_pct"] or 0)))
    return {"level": level, "min_clicks": min_clicks, "correction": "Holm-Bonferroni", "tests": m, "rows": rows}


# ------------------------------------------------------------------------------------------------ elasticidad
def elasticity(daily: list[dict], bench: dict) -> dict[str, Any]:
    pts = [(d["spend"], d["cpa"]) for d in daily if d.get("spend") and d.get("cpa")]
    need = bench["elasticity_min_days"]
    if len(pts) < need:  # nota: días sin conversiones se excluyen (sesga el CPA a la baja; se avisa en «days»)
        return {"available": False, "days": len(pts), "min_days": need,
                "interpretation": f"Se necesitan ≥ {need} días con conversiones para estimarla"}
    xs = [math.log(p[0]) for p in pts]
    ys = [math.log(p[1]) for p in pts]
    n = len(pts)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    spends = [p[0] for p in pts]
    mean_sp = sum(spends) / n
    cv = (sum((x - mean_sp) ** 2 for x in spends) / max(1, n - 1)) ** 0.5 / mean_sp if mean_sp else 0
    if sxx == 0:
        return {"available": False, "days": n, "min_days": need,
                "interpretation": "El gasto diario no varió: no se puede estimar la elasticidad"}
    e = sxy / sxx
    r = sxy / math.sqrt(sxx * syy) if syy else 0.0
    resid = sum((y - (my + e * (x - mx))) ** 2 for x, y in zip(xs, ys))
    se = math.sqrt(resid / max(1, n - 2) / sxx) if n > 2 else float("inf")
    t = {5: 3.18, 6: 2.78, 7: 2.57, 8: 2.45, 9: 2.36, 10: 2.31}.get(n, 2.0 if n > 30 else 2.2)
    ci = (e - t * se, e + t * se)
    th = bench["elasticity_threshold"]
    min_cv = float(bench.get("elasticity_min_spend_cv", 0.15))
    if cv < min_cv or (ci[0] < th < ci[1]) or (ci[0] < 0 < ci[1] and ci[1] - ci[0] > 2 * th):
        why = (f"el gasto apenas varió (CV {cv:.0%} < {min_cv:.0%})" if cv < min_cv
               else f"intervalo {ci[0]:+.2f} a {ci[1]:+.2f}")
        txt = (f"No concluyente ({why}). No uses este dato para escalar: prueba subidas graduales de +15–20 % "
               "y vuelve a medir con más días")
        return {"available": True, "conclusive": False, "days": n, "elasticity": e, "ci95": ci, "spend_cv": cv,
                "correlation": r, "cpa_change_per_10pct_spend_pct": ((1.1 ** e) - 1) * 100, "interpretation": txt,
                "points": [{"spend": a, "cpa": b} for a, b in pts]}
    if e > th:
        txt = (f"Rendimientos decrecientes: +10 % de gasto ≈ {((1.1 ** e) - 1) * 100:+.1f} % de CPA. "
               "Escala con prudencia o amplía audiencia/creatividades")
    elif e < -th:
        txt = "El CPA baja en los días de más gasto: el algoritmo aprovecha el volumen, margen para escalar"
    else:
        txt = "CPA estable ante cambios de gasto: escalado vertical viable (+15–20 % cada 48–72 h)"
    return {"available": True, "conclusive": True, "days": n, "elasticity": e, "ci95": ci, "spend_cv": cv,
            "correlation": r,
            "cpa_change_per_10pct_spend_pct": ((1.1 ** e) - 1) * 100, "interpretation": txt,
            "points": [{"spend": a, "cpa": b} for a, b in pts]}


# ------------------------------------------------------------------------------------------------ video
def video_retention(tot: Row) -> dict[str, Any] | None:
    if not tot.video_3s:
        return None
    steps = [("3 s", tot.video_3s), ("25 %", tot.video_p25), ("50 %", tot.video_p50), ("75 %", tot.video_p75),
             ("100 %", tot.video_p100)]
    steps = [(k, v) for k, v in steps if v or k == "3 s"]
    return {"hook_rate_pct": tot.hook_rate, "hold_rate_pct": tot.hold_rate, "thruplays": tot.thruplays,
            "curve": [{"step": k, "views": v, "pct_of_3s": v / tot.video_3s * 100,
                       "pct_of_impressions": v / tot.impressions * 100 if tot.impressions else None} for k, v in steps]}


# ------------------------------------------------------------------------------------------------ desgloses
def breakdowns(rows: list[Row], ref_cpa: float | None) -> list[dict[str, Any]]:
    out = []
    for key in BREAKDOWN_KEYS:
        groups: dict[str, list[Row]] = defaultdict(list)
        for r in rows:
            if key in r.extra:
                groups[r.extra[key]].append(r)
        if len(groups) < 2:
            continue
        total = sum(sum(x.spend for x in rs) for rs in groups.values()) or 1
        lst = []
        for val, rs in groups.items():
            t = _sum_rows(rs, val)
            item = {"key": val, "share_of_spend_pct": t.spend / total * 100, **_stats(t)}
            if ref_cpa and t.spend >= ref_cpa:
                item["vs_target"] = ("mejor" if t.cpa and t.cpa <= ref_cpa * 0.9 else
                                     "peor" if (t.cpa is None or t.cpa > ref_cpa * 1.2) else "en objetivo")
            lst.append(item)
        lst.sort(key=lambda x: -x["spend"])
        out.append({"dimension": key, "label": BREAKDOWN_LABELS.get(key, key), "groups": lst})
    return out


# ------------------------------------------------------------------------------------------------ calidad de leads
def lead_quality(items: list[dict], crm: list[dict] | None, target_cpa: float | None) -> dict[str, Any] | None:
    """Cruza leads de Meta con resultados del CRM (cualificados, ventas, ingresos) por anuncio.

    Un lead barato que no se cualifica es caro: se mide coste por lead cualificado (CPQL), tasa de calidad,
    coste por venta y ROAS real del CRM. Señala anuncios con leads baratos pero de baja calidad.
    """
    if not crm:
        return None
    by_id = {str(c["ad_id"]): c for c in crm if c.get("ad_id")}
    by_name = {str(c["ad_name"]).strip().lower(): c for c in crm if c.get("ad_name")}
    rows, matched = [], 0
    tq = ts = trev = tleads = tspend = 0.0
    for i in items:
        c = by_id.get(str(i.get("id"))) or by_name.get(str(i.get("name", "")).strip().lower())
        if c:
            matched += 1
        q, sales, rev = (c or {}).get("qualified", 0.0), (c or {}).get("sales", 0.0), (c or {}).get("revenue", 0.0)
        leads = i["conversions"]
        tq, ts, trev, tleads, tspend = tq + q, ts + sales, trev + rev, tleads + leads, tspend + i["spend"]
        rows.append({"name": i["name"], "leads": leads, "qualified": q, "sales": sales, "revenue": rev, "spend": i["spend"],
                     "cpl": i["spend"] / leads if leads else None, "cpql": i["spend"] / q if q else None,
                     "cost_per_sale": i["spend"] / sales if sales else None,
                     "quality_rate_pct": q / leads * 100 if leads else None,
                     "crm_roas": rev / i["spend"] if i["spend"] and rev else None, "matched": bool(c)})
    avg_q = tq / tleads * 100 if tleads else None
    flags = []
    for r in rows:
        if r["matched"] and r["leads"] >= 10 and avg_q and r["quality_rate_pct"] is not None \
                and r["quality_rate_pct"] < avg_q * 0.5:
            flags.append({"name": r["name"], "text": f"Leads baratos pero malos: calidad {r['quality_rate_pct']:.0f} % "
                                                     f"vs. media {avg_q:.0f} %. Endurece el formulario (preguntas de "
                                                     "cualificación, intención alta) o cambia el ángulo."})
    rows.sort(key=lambda r: (r["cpql"] is None, r["cpql"] or 0))
    return {"matched_ads": matched, "total_ads": len(items), "leads": tleads, "qualified": tq, "sales": ts,
            "revenue": trev, "cpql": tspend / tq if tq else None, "cost_per_sale": tspend / ts if ts else None,
            "quality_rate_pct": avg_q, "lead_to_sale_pct": ts / tleads * 100 if tleads else None,
            "crm_roas": trev / tspend if tspend and trev else None, "rows": rows, "flags": flags,
            "target_cpl": target_cpa}


# ------------------------------------------------------------------------------------------------ orquestación
def resolve_margin(account: dict) -> float | None:
    """Margen sobre el valor que reporta Meta. Ecommerce: margen de CONTRIBUCIÓN real (IVA, producto, envío,
    comisiones, devoluciones) de account.ecommerce. Si no: gross_margin, kpi.gross_margin o 1 / kpi.breakeven_roas."""
    from .ecommerce import contribution_margin
    cm = contribution_margin(account)
    if cm:
        return cm
    kpi = account.get("kpi") or {}
    for v in (account.get("gross_margin"), kpi.get("gross_margin")):
        try:
            m = float(v)
        except (TypeError, ValueError):
            continue
        m = m / 100 if m > 1 else m
        if 0 < m <= 1:
            return m
    try:
        be = float(kpi.get("breakeven_roas"))
        return 1 / be if be > 0 else None
    except (TypeError, ValueError):
        return None


def build_advanced(cur_rows_raw: list[Row], items: list[dict], tot: Row, tot_prev: Row | None, daily: list[dict],
                   period: dict, account: dict, rules: dict, ref_cpa: float | None,
                   breakdown_rows: list[Row] | None = None, crm: list[dict] | None = None) -> dict[str, Any]:
    bench = {**DEFAULT_BENCH, **{k: v for k, v in (rules.get("benchmarks") or {}).items() if not k.startswith("_")}}
    event = account.get("conversion_event") or "purchase"
    margin = resolve_margin(account)
    target_cpa = float((account.get("kpi") or {}).get("target_cpa") or 0) or ref_cpa
    ad_rows = [r for r in cur_rows_raw if r.level == "ad"]
    from .metrics import aggregate
    ads = aggregate(ad_rows) if ad_rows else []
    return {
        "funnel": funnel(tot, tot_prev, bench, event),
        "economics": economics(tot, items, margin, target_cpa),
        "pacing": pacing(tot, period.get("since", ""), period.get("until", ""), margin),
        "concentration": concentration(items),
        "creative": creative_dimensions(ads) if ads else None,
        "confidence": confidence(items, bench),
        "elasticity": elasticity(daily, bench),
        "video": video_retention(tot),
        "breakdowns": breakdowns(breakdown_rows or [r for r in cur_rows_raw if r.extra], ref_cpa),
        "lead_quality": lead_quality(items, crm, target_cpa),
        "benchmarks": bench,
    }
