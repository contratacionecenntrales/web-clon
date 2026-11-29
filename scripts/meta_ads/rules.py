"""Motor de decisión: ESCALAR / MANTENER / ITERAR / PAUSAR / DATOS INSUFICIENTES + detección de fatiga.

Implementa `templates/criterios-decision.md` con los umbrales de `config/decision_rules.json`.
Todas las decisiones son PROPUESTAS: ninguna se ejecuta sin aprobación humana.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .metrics import Row, pct_change

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RULES_PATH = ROOT / "config" / "decision_rules.json"

SCALE, HOLD, ITERATE, KILL, INSUFFICIENT = "ESCALAR", "MANTENER", "ITERAR", "PAUSAR", "DATOS INSUFICIENTES"


def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_rules(path: str | Path | None = None, overrides: dict | None = None) -> dict[str, Any]:
    rules = json.loads(Path(path or DEFAULT_RULES_PATH).read_text(encoding="utf-8"))
    rules.pop("_doc", None)
    return _deep_merge(rules, overrides or {})


@dataclass
class Decision:
    action: str
    reasons: list[str] = field(default_factory=list)
    fatigue: bool = False
    fatigue_signals: list[str] = field(default_factory=list)
    suggested: str = ""


def detect_fatigue(cur: Row, prev: Row | None, rules: dict, retargeting: bool = False) -> list[str]:
    f = rules["fatigue"]
    signals: list[str] = []
    freq_limit = f["frequency_retargeting"] if retargeting else f["frequency_prospecting"]
    if cur.frequency >= freq_limit:
        signals.append(f"Frecuencia {cur.frequency:.2f} ≥ {freq_limit}")
    if prev is None:
        return signals
    ctr_ch = pct_change(cur.ctr_link, prev.ctr_link)
    if ctr_ch is not None and ctr_ch <= -f["ctr_drop_pct"]:
        signals.append(f"CTR link {ctr_ch:+.0f}% vs. periodo anterior")
    cpm_ch = pct_change(cur.cpm, prev.cpm)
    if cpm_ch is not None and cpm_ch >= f["cpm_rise_pct"]:
        signals.append(f"CPM {cpm_ch:+.0f}%")
    cpa_ch = pct_change(cur.cpa, prev.cpa)
    if cpa_ch is not None and cpa_ch >= f["cpa_rise_pct"]:
        signals.append(f"CPA {cpa_ch:+.0f}%")
    hr_ch = pct_change(cur.hook_rate, prev.hook_rate)
    if hr_ch is not None and hr_ch <= -f["hook_rate_drop_pct"]:
        signals.append(f"Hook rate {hr_ch:+.0f}%")
    return signals


def decide(cur: Row, prev: Row | None, kpi: dict, rules: dict, retargeting: bool = False) -> Decision:
    """kpi = {"type": "CPA"|"ROAS", "target_cpa": float, "target_roas": float}."""
    target_cpa = float(kpi.get("target_cpa") or 0)
    target_roas = float(kpi.get("target_roas") or 0)
    use_roas = str(kpi.get("type", "CPA")).upper() == "ROAS" and target_roas > 0
    md, k, s, it = rules["min_data"], rules["kill"], rules["scale"], rules["iterate"]

    fatigue = detect_fatigue(cur, prev, rules, retargeting)
    is_fatigued = len(fatigue) >= rules["fatigue"]["signals_required"]

    # Referencia de "CPA" para umbrales de gasto: si es ROAS sin CPA objetivo, usa gasto/conv. medio implícito.
    ref_cpa = target_cpa if target_cpa > 0 else None
    min_spend = ref_cpa * md["spend_multiple_of_target_cpa"] if ref_cpa else 0

    # 1) Corte por gasto sin conversión
    if ref_cpa and cur.conversions == 0 and cur.spend >= ref_cpa * k["spend_multiple_no_conversion"]:
        return Decision(KILL, [f"Gasto {cur.spend:.2f} ≥ {k['spend_multiple_no_conversion']}× CPA objetivo sin conversiones"],
                        is_fatigued, fatigue, "Pausar y reasignar presupuesto al ganador del mismo ad set/campaña.")

    # 2) Datos insuficientes
    if cur.impressions < md["min_impressions"] or (min_spend and cur.spend < min_spend and cur.conversions < 3):
        return Decision(INSUFFICIENT, [f"Impresiones {cur.impressions:.0f} / gasto {cur.spend:.2f} por debajo del mínimo"],
                        is_fatigued, fatigue, "Dejar correr sin editar hasta alcanzar el mínimo de datos.")

    reasons: list[str] = []
    # 3) Corte por eficiencia
    if use_roas and cur.roas is not None and cur.roas < target_roas * k["roas_fraction_of_target"] \
            and (not ref_cpa or cur.spend >= ref_cpa * k["spend_multiple_for_cpa_kill"]):
        return Decision(KILL, [f"ROAS {cur.roas:.2f} < {k['roas_fraction_of_target']:.0%} del objetivo {target_roas}"],
                        is_fatigued, fatigue, "Pausar; si el CTR es bueno, revisar landing/oferta antes de descartar el ángulo.")
    if not use_roas and ref_cpa and cur.cpa and cur.cpa > ref_cpa * k["cpa_multiple_of_target"] \
            and cur.spend >= ref_cpa * k["spend_multiple_for_cpa_kill"]:
        return Decision(KILL, [f"CPA {cur.cpa:.2f} > {k['cpa_multiple_of_target']}× objetivo ({ref_cpa}) tras gastar ≥ {k['spend_multiple_for_cpa_kill']}× CPA"],
                        is_fatigued, fatigue, "Pausar y lanzar nueva iteración del concepto con otro hook.")

    # 4) Escalado
    efficient = (cur.roas is not None and cur.roas >= target_roas * s["roas_multiple_of_target"]) if use_roas \
        else (ref_cpa is not None and cur.cpa is not None and cur.cpa <= ref_cpa * s["cpa_multiple_of_target"])
    if efficient and cur.conversions >= md["min_conversions_for_scale"] and not is_fatigued \
            and cur.frequency <= s["max_frequency"]:
        return Decision(SCALE, [
            (f"ROAS {cur.roas:.2f} ≥ {s['roas_multiple_of_target']}× objetivo" if use_roas
             else f"CPA {cur.cpa:.2f} ≤ {s['cpa_multiple_of_target']}× objetivo"),
            f"{cur.conversions:.0f} conversiones, frecuencia {cur.frequency:.2f}"],
            False, fatigue,
            f"Proponer +{s['budget_step_pct']}% de presupuesto (espera ≥ {s['min_hours_between_steps']} h entre subidas). Requiere aprobación.")

    # 5) Iteración creativa
    if is_fatigued:
        reasons.append("Fatiga: " + "; ".join(fatigue))
    if cur.ctr_link < it["min_ctr_link_pct"]:
        reasons.append(f"CTR link {cur.ctr_link:.2f}% < {it['min_ctr_link_pct']}% (hook/ángulo)")
    if cur.hook_rate is not None and cur.hook_rate < it["min_hook_rate_pct"]:
        reasons.append(f"Hook rate {cur.hook_rate:.1f}% < {it['min_hook_rate_pct']}% (primeros 3 s)")
    if cur.hold_rate is not None and cur.hold_rate < it["min_hold_rate_pct"]:
        reasons.append(f"Hold rate {cur.hold_rate:.1f}% < {it['min_hold_rate_pct']}% (cuerpo del video)")
    if cur.ctr_link >= it["min_ctr_link_pct"] and cur.link_clicks >= 50 and cur.cvr < it["min_cvr_pct"]:
        reasons.append(f"CVR {cur.cvr:.2f}% < {it['min_cvr_pct']}% con CTR sano (landing/oferta/tracking)")
    if reasons:
        return Decision(ITERATE, reasons, is_fatigued, fatigue,
                        "Crear nuevas variaciones (hook/formato) del concepto; mantener activo hasta que la iteración supere al control.")

    return Decision(HOLD, ["Dentro de objetivo, sin señales de escalado ni de fatiga"], is_fatigued, fatigue,
                    "Mantener sin cambios; reevaluar en 48–72 h.")
