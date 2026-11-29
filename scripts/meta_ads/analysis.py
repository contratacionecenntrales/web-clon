"""Análisis completo de un periodo: agrega, compara, decide y genera alertas.

Salida: dict serializable que consumen el dashboard HTML, el resumen Markdown y los agentes.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from .metrics import Row, aggregate, normalize, pct_change, totals
from .rules import KILL, SCALE, ITERATE, INSUFFICIENT, HOLD, decide

ACTION_ORDER = {KILL: 0, SCALE: 1, ITERATE: 2, HOLD: 3, INSUFFICIENT: 4}


def _is_retargeting(name: str) -> bool:
    n = name.upper()
    return any(t in n for t in ("RTG", "RETARG", "REMARK", "_WARM", "_HOT"))


def analyze(current_raw: list[dict], previous_raw: list[dict] | None, account: dict[str, Any],
            rules: dict[str, Any], daily_raw: list[dict] | None = None) -> dict[str, Any]:
    event = account.get("conversion_event", "purchase")
    kpi = account.get("kpi", {})
    cur_rows = [normalize(r, event) for r in current_raw]
    prev_rows = [normalize(r, event) for r in (previous_raw or [])]

    level = cur_rows[0].level if cur_rows else "ad"
    cur = aggregate(cur_rows)
    prev = {r.id: r for r in aggregate(prev_rows)}
    tot, tot_prev = totals(cur), (totals(prev.values()) if prev else None)

    # Serie diaria: desde --daily o derivada de filas con date_start distintas.
    daily_src = [normalize(r, event, level="account") for r in daily_raw] if daily_raw else cur_rows
    by_day: dict[str, Row] = {}
    if len({r.date for r in daily_src}) > 1:
        groups: dict[str, list[Row]] = defaultdict(list)
        for r in daily_src:
            groups[r.date].append(r)
        by_day = {d: totals(rs) for d, rs in sorted(groups.items())}

    items = []
    for r in cur:
        p = prev.get(r.id)
        dec = decide(r, p, kpi, rules, retargeting=_is_retargeting(r.adset_name or r.campaign_name or r.name))
        m = r.metrics()
        m.update({
            "decision": dec.action, "reasons": dec.reasons, "suggested": dec.suggested,
            "fatigue": dec.fatigue, "fatigue_signals": dec.fatigue_signals,
            "delta": {k: pct_change(getattr(r, k), getattr(p, k)) if p else None
                      for k in ("spend", "cpa", "roas", "ctr_link", "cpm", "frequency", "hook_rate")},
        })
        items.append(m)
    items.sort(key=lambda x: (ACTION_ORDER.get(x["decision"], 9), -x["spend"]))

    # Agregado por campaña (para el gráfico).
    camp: dict[str, Row] = {}
    for r in cur:
        key = r.campaign_id or r.id
        c = camp.setdefault(key, Row(level="campaign", id=key, name=r.campaign_name or r.name))
        for f in ("spend", "impressions", "reach", "link_clicks", "conversions", "conversion_value", "video_3s", "thruplays"):
            setattr(c, f, getattr(c, f) + getattr(r, f))

    alerts = []
    target_cpa = float(kpi.get("target_cpa") or 0)
    for it in items:
        if it["fatigue"]:
            alerts.append({"level": "serious", "text": f"Fatiga creativa en «{it['name']}»: " + "; ".join(it["fatigue_signals"])})
        if it["conversions"] == 0 and target_cpa and it["spend"] >= target_cpa:
            alerts.append({"level": "critical", "text": f"«{it['name']}» gastó {it['spend']:.2f} sin conversiones"})
        st = (it.get("status") or "").upper()
        if "LEARNING_LIMITED" in st or "LIMITED" in st:
            alerts.append({"level": "warning", "text": f"«{it['name']}» en aprendizaje limitado: consolidar o subir evento"})
    if tot_prev and tot.conversions == 0 and tot_prev.conversions > 0:
        alerts.append({"level": "critical", "text": "Conversiones a 0 en el periodo: revisar píxel/CAPI y eventos"})

    def kpi_block(t: Row, tp: Row | None) -> dict:
        out = {}
        for k in ("spend", "impressions", "reach", "frequency", "cpm", "ctr_link", "cpc_link", "conversions",
                  "cpa", "roas", "cvr", "hook_rate", "hold_rate", "conversion_value"):
            v = getattr(t, k)
            out[k] = {"value": v, "delta": pct_change(v, getattr(tp, k)) if tp else None}
        return out

    counts = defaultdict(int)
    for it in items:
        counts[it["decision"]] += 1

    return {
        "level": level,
        "account": {k: account.get(k) for k in ("account_name", "ad_account_id", "currency", "conversion_event")},
        "kpi_target": kpi,
        "period": {"since": min((r.date for r in cur_rows if r.date), default=""),
                   "until": max((r.date for r in cur_rows if r.date), default=""),
                   "has_comparison": bool(prev)},
        "kpis": kpi_block(tot, tot_prev),
        "daily": [{"date": d, "spend": r.spend, "conversions": r.conversions, "cpa": r.cpa, "roas": r.roas,
                   "ctr_link": r.ctr_link, "cpm": r.cpm} for d, r in by_day.items()],
        "campaigns": sorted([c.metrics() for c in camp.values()], key=lambda x: -x["spend"]),
        "items": items,
        "decision_counts": dict(counts),
        "alerts": alerts,
    }
