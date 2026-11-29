#!/usr/bin/env python3
"""Genera datos de EJEMPLO (ficticios) con el formato de insights de Meta para probar el Command Center.

No representan ninguna cuenta real. Uso: python3 scripts/make_sample_data.py
"""
from __future__ import annotations

import datetime as dt
import json
import random
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "sample"

# (campaign, adset, ad, cpm, ctr%, cvr%, aov, hook%, hold%, daily_spend, freq, drift_prev)
ADS = [
    ("SALES_SCALE_ES_GANADORES_20261101", "SCALE_ES_BROAD_ADV", "VID_DOLOR_HOOK1", 9.5, 1.6, 3.9, 62, 34, 14, 120, 1.9, 1.0),
    ("SALES_SCALE_ES_GANADORES_20261101", "SCALE_ES_BROAD_ADV", "UGC_PRUEBA_SOCIAL_V2", 10.2, 1.3, 2.9, 60, 29, 11, 90, 3.4, 0.7),
    ("SALES_TEST_ES_CONCEPTOS_20261115", "TEST_ES_MECANISMO", "IMG_MECANISMO_A", 8.8, 0.6, 1.8, 58, 0, 0, 40, 1.4, 1.0),
    ("SALES_TEST_ES_CONCEPTOS_20261115", "TEST_ES_OBJECION", "VID_OBJECION_PRECIO", 9.1, 1.2, 2.6, 61, 22, 9, 40, 1.3, 1.0),
    ("SALES_TEST_ES_CONCEPTOS_20261115", "TEST_ES_URGENCIA", "CAR_OFERTA_BF", 11.0, 0.9, 0.0, 0, 0, 0, 40, 1.2, 1.0),
    ("SALES_RTG_ES_WARM_20261020", "RTG_ES_VISITANTES_30D", "VID_TESTIMONIO_RTG", 16.5, 1.9, 4.8, 66, 38, 16, 25, 5.1, 1.0),
]


def rows_for(start: dt.date, days: int, prev: bool, seed: int) -> list[dict]:
    rnd = random.Random(seed)
    out = []
    for ci, (camp, adset, ad, cpm, ctr, cvr, aov, hook, hold, spend, freq, drift) in enumerate(ADS):
        for d in range(days):
            day = start + dt.timedelta(days=d)
            s = spend * rnd.uniform(0.85, 1.15)
            # En el periodo anterior el anuncio fatigado rendía mejor (drift < 1 = hoy peor).
            k = (1 / drift) if prev else 1.0
            f_cpm = cpm * (0.8 if prev and drift < 1 else 1.0)
            impr = s / f_cpm * 1000
            reach = impr / (freq * (0.6 if prev else 1.0))  # simplificado: frecuencia objetivo del periodo
            clicks = impr * ctr * k / 100 * rnd.uniform(0.9, 1.1)
            conv = round(clicks * cvr * k / 100 * rnd.uniform(0.8, 1.2))
            row = {
                "campaign_id": "2385" + str(sorted({a[0] for a in ADS}).index(camp)).zfill(3), "campaign_name": camp,
                "adset_id": "", "adset_name": adset,
                "ad_id": f"2387{ci:03d}", "ad_name": ad,
                "date_start": day.isoformat(), "date_stop": day.isoformat(),
                "spend": f"{s:.2f}", "impressions": str(int(impr)), "reach": str(int(reach)),
                "inline_link_clicks": str(int(clicks)),
                "actions": [{"action_type": "link_click", "value": str(int(clicks))}],
                "action_values": [], "effective_status": "ACTIVE",
            }
            if conv:
                row["actions"].append({"action_type": "omni_purchase", "value": str(conv)})
                row["action_values"].append({"action_type": "omni_purchase", "value": f"{conv * aov:.2f}"})
            if hook:
                v3 = impr * hook * (k if drift < 1 else 1) / 100
                row["actions"].append({"action_type": "video_view", "value": str(int(v3))})
                row["video_thruplay_watched_actions"] = [{"action_type": "video_view", "value": str(int(v3 * hold / 100))}]
            out.append(row)
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    until = dt.date(2026, 11, 28)
    cur_start = until - dt.timedelta(days=6)
    prev_start = cur_start - dt.timedelta(days=7)
    for name, rows in (("insights_current.json", rows_for(cur_start, 7, False, 7)),
                       ("insights_previous.json", rows_for(prev_start, 7, True, 3))):
        ids = {}
        for r in rows:
            r["adset_id"] = ids.setdefault(r["adset_name"], f"2386{len(ids):03d}")
        (OUT / name).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "account_sample.json").write_text(json.dumps({
        "account_name": "Cuenta DEMO (datos ficticios)", "ad_account_id": "act_000000000",
        "currency": "EUR", "conversion_event": "purchase",
        "kpi": {"type": "CPA", "target_cpa": 22.0, "target_roas": 2.8, "breakeven_roas": 1.7},
        "budget": {"max_daily_account": 400, "max_daily_per_adset": 150}, "decision_rules_overrides": {},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Datos de ejemplo en {OUT}")


if __name__ == "__main__":
    main()
