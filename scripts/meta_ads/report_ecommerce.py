"""Render HTML del bloque «Ecommerce · crecimiento rentable» del Command Center."""
from __future__ import annotations

from typing import Any

from .report_advanced import _e, _kv, _tag
from .report_html_base import fmt

CSS = """
.levers{list-style:none;margin:0;padding:0;display:grid;gap:8px}
.levers li{display:grid;grid-template-columns:auto 1fr;gap:4px 10px;align-items:start;padding:10px 12px;border-radius:8px;
background:var(--bg)}
.levers li b{font-size:13px}.levers li span{grid-column:2;font-size:13px;color:var(--text)}
.prio{display:inline-grid;place-items:center;width:22px;height:22px;border-radius:50%;font-size:12px;font-weight:700;
color:#fff;background:var(--neutral);grid-row:span 2}
.prio.p1{background:var(--critical)}.prio.p2{background:var(--good)}
.wf{display:grid;gap:4px;margin-bottom:8px}
.wf div{display:grid;grid-template-columns:minmax(150px,1fr) 2fr auto;gap:8px;align-items:center;font-size:13px}
.wf i{display:block;height:10px;border-radius:5px;background:var(--critical);opacity:.75}
.wf .pos i{background:var(--series);opacity:1}.wf .tot i{background:var(--good);opacity:1}
.wf b{font-variant-numeric:tabular-nums;text-align:right;min-width:80px}
.cal{list-style:none;margin:0;padding:0;font-size:13px}.cal li{padding:6px 0;border-top:1px solid var(--border)}
.cal small{display:block;color:var(--text2)}.cal .late{color:var(--critical)}
"""

ROLE_TAG = {"HÉROE": "good", "PUERTA DE ENTRADA": "good", "UPSELL/PACK": "neutral", "VOLUMEN SIN MARGEN": "bad",
            "COLA": "neutral"}


def _panel(title: str, sub: str, body: str, wide: bool = False) -> str:
    return (f'<div class="panel{" wide" if wide else ""}"><h3>{_e(title)}</h3>'
            f'<p class="sub">{_e(sub)}</p>{body}</div>')


def _levers(lv: list[dict]) -> str:
    if not lv:
        return ""
    items = "".join(f'<li><i class="prio p{_e(x["priority"])}" aria-label="prioridad {_e(x["priority"])}">'
                    f'{_e(x["priority"])}</i><b>{_e(x["lever"])}</b><span>{_e(x["action"])}</span></li>' for x in lv)
    return _panel("Palancas de crecimiento", "Priorizadas: primero lo que pierde dinero, luego lo que multiplica el "
                  "volumen. Toda subida de gasto la aprueba una persona.", f'<ol class="levers">{items}</ol>', True)


def _economics(ue: dict | None, cur: str) -> str:
    if not ue:
        return ""
    aov = ue["aov"] or 1
    rows = []
    for i, w in enumerate(ue["waterfall"]):
        v = w["value"]
        cls = "tot" if i == len(ue["waterfall"]) - 1 else ("pos" if i == 0 else "")
        rows.append(f'<div class="{cls}"><span>{_e(w["concept"])}</span>'
                    f'<i style="width:{max(1.0, min(100.0, abs(v) / aov * 100)):.1f}%"></i>'
                    f'<b>{fmt(v, "money", cur)}</b></div>')
    kv = _kv([("ROAS de equilibrio", fmt(ue.get("breakeven_roas"), "x")),
              ("ROAS objetivo", fmt(ue.get("target_roas"), "x")),
              ("CPA máximo", fmt(ue.get("breakeven_cpa"), "money", cur)),
              ("Margen de contribución", fmt((ue.get("contribution_margin_pct") or 0) * 100, "pct")),
              ("ROAS 1.er pedido con LTV", fmt(ue.get("ltv_breakeven_roas_first_order"), "x"))])
    notes = "".join(f'<p class="note">{_e(x)}</p>' for x in ue.get("warnings", []) + ue.get("assumptions", []))
    return _panel("Economía real por pedido", "Lo que queda de cada pedido medio: el ROAS de equilibrio sale de aquí, "
                  "no del margen bruto", f'<div class="wf">{"".join(rows)}</div>{kv}{notes}')


def _store(st: dict | None, cur: str) -> str:
    if not st:
        return ""
    items = [("Ingresos netos", fmt(st["net_revenue"], "money", cur)), ("Pedidos", fmt(st["orders"], "int")),
             ("Pedido medio", fmt(st["aov"], "money", cur)), ("Clientes nuevos", fmt(st["new_customers"], "int"))]
    if st.get("mer") is not None:
        items += [("MER (ingresos / gasto Meta)", fmt(st["mer"], "x")), ("Coste por cliente nuevo", fmt(st.get("nc_cac"), "money", cur)),
                  ("ROAS de clientes nuevos", fmt(st.get("nc_roas"), "x"))]
    if st.get("contribution_after_ads") is not None:
        good = st["contribution_after_ads"] >= 0
        items.append(("Beneficio tras publicidad", fmt(st["contribution_after_ads"], "money", cur) + " " +
                      _tag("good" if good else "bad", "rentable" if good else "pérdidas", "▲" if good else "▼")))
    if st.get("meta_attribution_share") is not None:
        items.append(("Ventas que se atribuye Meta", fmt(st["meta_attribution_share"] * 100, "pct")))
    label = {"critical": "crítico", "warning": "aviso", "good": "bien"}
    ins = "".join(f'<p class="note">{_tag({"critical": "bad", "good": "good"}.get(i["level"], "neutral"), label.get(i["level"], i["level"]))} '
                  f'{_e(i["text"])}</p>' for i in st.get("insights", []))
    return _panel("La verdad de la tienda", f"Pedidos reales {st['period']['since']} → {st['period']['until']} "
                  "(no lo que atribuye Meta)", _kv(items) + ins)


def _scale(sc: dict | None, cur: str) -> str:
    if not sc:
        return ""
    kind = {"ESCALAR": "good", "REDUCIR": "bad", "NO ESCALAR": "bad"}.get(sc.get("verdict"), "neutral")
    items = [("Veredicto", _tag(kind, sc.get("verdict", "—"))),
             ("Gasto actual / día", fmt(sc["current"]["daily_spend"], "money", cur)),
             ("Gasto objetivo / día", fmt(sc.get("target_daily_spend"), "money", cur)),
             ("Óptimo de beneficio", fmt(sc["optimal"]["daily_spend"], "money", cur)),
             ("Techo (ROAS = equilibrio)", fmt(sc["ceiling"]["daily_spend"], "money", cur))]
    rows = "".join(f'<tr><td>{s["day"]}</td><td>{fmt(s["daily_spend"], "money", cur)}</td>'
                   f'<td>{fmt(s["expected_roas"], "x")}</td><td class="l">{_e(s["move"])}</td></tr>'
                   for s in sc.get("schedule", []))
    table = ('<div class="scroll"><table class="mini"><thead><tr><th>Día</th><th>Gasto/día</th><th>ROAS esperado</th>'
             f'<th class="l">Movimiento</th></tr></thead><tbody>{rows}</tbody></table></div>') if rows else ""
    notes = "".join(f'<p class="note">{_e(x)}</p>' for x in sc.get("warnings", []) + sc.get("rules", [])
                    + sc.get("assumptions", []))
    return _panel("Plan de escalado", "Máximo volumen manteniendo margen: modelo de rendimientos decrecientes con la "
                  "elasticidad de tu cuenta", _kv(items) + table + notes)


def _offers(of: dict | None, cur: str) -> str:
    if not of:
        return ""
    rows = "".join(
        f'<tr><td class="l">{_e(o["offer"])}</td><td>{fmt(o["aov"], "money", cur)}</td>'
        f'<td>{fmt(o["contribution"], "money", cur)}</td><td>{fmt(o["breakeven_roas"], "x")}</td>'
        f'<td>{"—" if o.get("extra_orders_needed") is None else fmt(o["extra_orders_needed"] * 100, "pct")}</td></tr>'
        for o in of["offers"])
    note = ""
    if of.get("max_discount_at_current_roas") is not None:
        note = (f'<p class="note">Con tu ROAS actual ({fmt(of["current_roas"], "x")}) el descuento máximo sin perder '
                f'dinero es {fmt(of["max_discount_at_current_roas"] * 100, "pct")}. {_e(of.get("max_discount_note", ""))}</p>')
    return _panel("Laboratorio de ofertas", "La oferta que más vende no siempre es la que más deja: contribución por "
                  "pedido y pedidos extra necesarios para ganar lo mismo",
                  '<div class="scroll"><table class="mini"><thead><tr><th class="l">Oferta</th><th>Pedido</th>'
                  '<th>Contribución</th><th>ROAS equilibrio</th><th>Pedidos extra</th></tr></thead>'
                  f'<tbody>{rows}</tbody></table></div><p class="note">{_e(of.get("recommendation", ""))}</p>{note}')


def _products(pr: dict | None, cur: str) -> str:
    if not pr or not pr.get("products"):
        return ""
    rows = "".join(
        f'<tr><td class="l">{_e(p["product"])}</td><td>{_tag(ROLE_TAG.get(p["role"], "neutral"), p["role"])}</td>'
        f'<td>{fmt(p["revenue"], "money", cur)}</td><td>{fmt(p["revenue_share"] * 100, "pct")}</td>'
        f'<td>{fmt(p["units"], "int")}</td>'
        f'<td>{"—" if p["entry_repeat_rate"] is None else fmt(p["entry_repeat_rate"] * 100, "pct")}</td>'
        f'<td>{"—" if p["margin_pct"] is None else fmt(p["margin_pct"] * 100, "pct")}</td>'
        f'<td class="l">{_e(p["action"])}</td></tr>' for p in pr["products"][:12])
    return _panel("Productos: qué anunciar", f"{pr['total_products']} productos · los 3 primeros = "
                  f"{pr['hero_concentration'] * 100:.0f} % de los ingresos · recompra = clientes cuyo primer producto "
                  "fue este y volvieron a comprar",
                  '<div class="scroll"><table class="mini"><thead><tr><th class="l">Producto</th><th>Rol</th>'
                  '<th>Ingresos</th><th>% ingresos</th><th>Uds.</th><th>Recompra</th><th>Margen</th>'
                  f'<th class="l">Qué hacer</th></tr></thead><tbody>{rows}</tbody></table></div>', True)


def _calendar(cal: list | None) -> str:
    if not cal:
        return ""
    items = []
    for c in cal[:4]:
        nxt = [t for t in c["tasks"] if not t["overdue"]][:2]
        late = [t for t in c["tasks"] if t["overdue"] and c["days_left"] > 0][-1:]
        sub = "".join(f'<small class="late">Atrasado ({_e(t["date"])}): {_e(t["task"])}</small>' for t in late)
        sub += "".join(f'<small>{_e(t["date"])}: {_e(t["task"])}</small>' for t in nxt)
        when = "en curso" if c["days_left"] <= 0 else "en " + str(c["days_left"]) + " días"
        items.append(f'<li><b>{_e(c["event"])}</b> · {_e(c["date"])} · {when}{sub}</li>')
    return _panel("Calendario comercial", "Próximas fechas y su preparación (campañas siempre creadas en pausa)",
                  f'<ul class="cal">{"".join(items)}</ul>')


def render_growth(g: dict[str, Any] | None, cur: str) -> str:
    if not g:
        return ""
    blocks = [_levers(g.get("levers") or []), _economics(g.get("economics"), cur), _store(g.get("store"), cur),
              _scale(g.get("scale"), cur), _offers(g.get("offers"), cur), _products(g.get("products"), cur),
              _calendar(g.get("calendar"))]
    return (f'<section id="ecommerce"><h2>Ecommerce · crecimiento rentable</h2>'
            f'<div class="adv-grid">{"".join(b for b in blocks if b)}</div></section>')
