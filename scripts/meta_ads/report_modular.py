"""Render HTML del bloque «Creatividades por piezas» (gancho × desarrollo × CTA) del Command Center."""
from __future__ import annotations

from typing import Any

from .report_advanced import _e, _tag
from .report_html_base import fmt

VERDICT_TAG = {"GANADOR": ("good", "▲"), "PERDEDOR": ("bad", "▼"), "No concluyente": ("neutral", ""),
               "Datos insuficientes": ("neutral", "…"), "Sin comparación": ("neutral", "")}
DIM_TITLE = {"hook": ("Ganchos (0-5 s)", "¿Paran el scroll?"), "body": ("Desarrollos", "¿Convencen y llevan al clic?"),
             "cta": ("CTA", "¿Cierran la venta?")}
VC_TAG = {"BATE AL CONTROL": ("good", "▲"), "PEOR QUE EL CONTROL": ("bad", "▼"), "No concluyente": ("neutral", ""),
          "Datos insuficientes": ("neutral", "…")}


def _versus(vc: dict[str, Any] | None, cur: str) -> str:
    if not vc:
        return ""
    if not vc.get("found"):
        return f'<div class="panel wide"><h3>Control vs. retadores</h3><p class="note">{_e(vc["note"])}</p></div>'
    rows = "".join(
        f'<tr><td class="l"><b>{_e(r["code"])}</b></td>'
        f'<td>{_tag(VC_TAG[r["verdict"]][0], r["verdict"], VC_TAG[r["verdict"]][1])}</td>'
        f'<td>{fmt(r["cpa"], "money", cur) if r["cpa"] else "—"}</td><td>{fmt(r["conversions"], "int")}</td>'
        f'<td>{fmt(r["impressions"], "int")}</td><td>{fmt(r["spend"], "money", cur)}</td></tr>' for r in vc["rows"][:15])
    return (f'<div class="panel wide"><h3>Control vs. retadores</h3><p class="sub">Control <b>{_e(vc["control"])}</b> · '
            f'CPA {fmt(vc["control_cpa"], "money", cur) if vc["control_cpa"] else "—"} · '
            f'{fmt(vc["control_conversions"], "int")} conversiones. Solo lo sustituye quien lo bata con significancia '
            '(y lo aprueba una persona).</p><div class="scroll"><table class="mini"><thead><tr><th class="l">Retador</th>'
            '<th>Veredicto</th><th>CPA</th><th>Conv.</th><th>Impr.</th><th>Gasto</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div></div>')


def _dim(key: str, d: dict[str, Any], cur: str) -> str:
    title, q = DIM_TITLE[key]
    rows = "".join(
        f'<tr><td class="l"><b>{_e(r["id"])}</b></td>'
        f'<td>{_tag(VERDICT_TAG[r["verdict"]][0], r["verdict"], VERDICT_TAG[r["verdict"]][1])}</td>'
        f'<td>{fmt(r["rate_pct"], "pct") if r["rate_pct"] is not None else "—"}</td>'
        f'<td>{fmt(r["ci_low_pct"], "pct") if r["ci_low_pct"] is not None else "—"}</td>'
        f'<td>{fmt(r["impressions"], "int")}</td><td>{fmt(r["spend"], "money", cur)}</td>'
        f'<td>{fmt(r["cpa"], "money", cur) if r["cpa"] else "—"}</td></tr>' for r in d["rows"][:15])
    more = f'<p class="note">+{len(d["rows"]) - 15} más en el JSON del informe.</p>' if len(d["rows"]) > 15 else ""
    top = (f'<p class="note">Mejores (por límite inferior de confianza): <b>{_e(", ".join(d["top"]))}</b></p>'
           if d["top"] else "")
    wide = " wide" if key == "hook" else ""
    return (f'<div class="panel{wide}"><h3>{_e(title)}</h3><p class="sub">{_e(q)} Métrica: {_e(d["metric"])} · '
            f'{d["insufficient"]} sin muestra mínima</p>{top}<div class="scroll"><table class="mini"><thead><tr>'
            '<th class="l">Pieza</th><th>Veredicto</th><th>Tasa</th><th>Mínimo probable</th><th>Impr.</th>'
            f'<th>Gasto</th><th>CPA</th></tr></thead><tbody>{rows}</tbody></table></div>{more}</div>')


def render_modular(md: dict[str, Any] | None, cur: str) -> str:
    if not md:
        return ""
    steps = "".join(f"<li>{_e(s)}</li>" for s in md["next_steps"])
    ctrl = md.get("control")
    in_test = bool((md.get("versus_control") or {}).get("found"))
    label = "Mejor anuncio del periodo (con ≥ 10 conversiones)" if in_test else "Control actual"
    ctrl_html = (f'<p class="note">{label}: <b>{_e(ctrl["name"])}</b> · CPA {fmt(ctrl["cpa"], "money", cur)} · '
                 f'{fmt(ctrl["conversions"], "int")} conversiones</p>' if ctrl else "")
    head = (f'<div class="panel wide"><h3>Siguiente paso</h3><p class="sub">{md["ads"]} anuncios con código de piezas · '
            f'significancia {md["level"] * 100:.0f} % con corrección {_e(md["correction"])}. Crear fases = EN PAUSA; '
            f'activar o subir gasto lo aprueba una persona.</p>{ctrl_html}<ol class="levers">{steps}</ol></div>')
    dims = _versus(md.get("versus_control"), cur) + "".join(_dim(k, md["dimensions"][k], cur) for k in ("hook", "body", "cta"))
    return (f'<section id="modular"><h2>Creatividades por piezas · gancho × desarrollo × CTA</h2>'
            f'<div class="adv-grid">{head}{dims}</div></section>')
