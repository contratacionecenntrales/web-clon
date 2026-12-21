"""Motor ecommerce: la parte calculable de una agencia de crecimiento para marcas de ecommerce.

Principio: Meta optimiza ROAS «reportado»; la marca vive del BENEFICIO DE CONTRIBUCIÓN real. Aquí se calcula:

  unit_economics()   Margen de contribución por pedido (IVA, coste de producto, envío, comisiones, logística,
                     devoluciones) → ROAS y CPA de equilibrio REALES, objetivos con beneficio y LTV a 12 meses.
  load_orders()      Pedidos exportados de Shopify / WooCommerce / JSON de API (datos personales → hash).
  store_metrics()    La verdad de la caja: ingresos netos, MER, clientes nuevos, nc-CAC, nc-ROAS, beneficio tras
                     publicidad y brecha de atribución Meta vs. tienda.
  products()         Productos héroe, puertas de entrada (los que compran los clientes nuevos y repiten más),
                     candidatos a bundle/upsell y cola larga → qué anunciar.
  offer_lab()        Qué oferta conviene: descuento, envío gratis, pack, regalo… con su impacto en el margen y el
                     ROAS de equilibrio, y el descuento máximo que aguanta el ROAS actual.
  scale_plan()       Escalado rápido sin quemar margen: gasto óptimo (ROAS marginal = equilibrio), techo de
                     gasto, calendario de subidas vertical + horizontal y ritmo de creatividades necesario.
  promo_calendar()   Fechas comerciales con su preparación (creatividades, calentamiento, picos, cierre).
  lift_test_design() / lift_read()   Prueba de incrementalidad del escalado: ¿el euro extra trae ventas extra en la
                     TIENDA? ROAS incremental con intervalo al 95 % frente al ROAS de equilibrio.

Todo es determinista y explicable; cualquier valor supuesto se devuelve en `assumptions` para que se vea.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import math
import re
from collections import defaultdict
from typing import Any

from .leads import _key, parse_amount

# ------------------------------------------------------------------------------------------------ economía
DEFAULTS = {
    "prices_include_vat": True, "vat_rate": 0.21, "shipping_charged": 0.0, "shipping_cost": 0.0,
    "payment_fee_pct": 0.02, "payment_fee_fixed": 0.25, "fulfilment_cost": 0.0, "return_rate": 0.0,
    "return_cost": 0.0, "restock_rate": 0.8, "repeat_orders_12m": 1.0, "profit_share_target": 0.35,
}
ECOM_FIELDS = set(DEFAULTS) | {"aov", "cogs_pct", "cogs_per_order", "sku_cogs", "catalog_id", "product_set_id",
                               "platform", "monthly_revenue_goal", "other_channels_share"}


class EcomError(ValueError):
    pass


def _n(x: float, dec: int = 0) -> str:
    """Número en formato español (1.736 / 1.736,50) para los textos."""
    return f"{x:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _f(e: dict, k: str, lo: float = 0.0, hi: float | None = None) -> float:
    v = e.get(k, DEFAULTS.get(k))
    if v is None:
        raise EcomError(f"Falta ecommerce.{k}")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise EcomError(f"ecommerce.{k} debe ser un número")
    v = float(v)
    if k.endswith(("_pct", "_rate", "_share", "share_target")) and 1 < v <= 100:
        v = v / 100                                     # admite 21 o 0.21
    if v < lo or (hi is not None and v > hi):
        raise EcomError(f"ecommerce.{k}={v} fuera de rango")
    return v


def check_ecommerce(e: Any) -> list[str]:
    """Validación para config de cuenta (account.ecommerce)."""
    if not isinstance(e, dict):
        return ["ecommerce debe ser un objeto"]
    out = [f"ecommerce.{k}: clave desconocida" for k in e if k not in ECOM_FIELDS and not k.startswith("_")]
    try:
        unit_economics(e)
    except EcomError as ex:
        out.append(str(ex))
    for k in ("catalog_id", "product_set_id"):
        if e.get(k) not in (None, "") and not re.fullmatch(r"\d+", str(e[k])):
            out.append(f"ecommerce.{k} debe ser un id numérico")
    if e.get("sku_cogs") is not None and not (isinstance(e["sku_cogs"], dict) and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 for v in e["sku_cogs"].values())):
        out.append("ecommerce.sku_cogs debe ser {sku: coste unitario sin IVA}")
    return out


def unit_economics(e: dict[str, Any], aov: float | None = None) -> dict[str, Any]:
    """Cascada por pedido medio. El ROAS de Meta usa el valor BRUTO del pedido (IVA y envío incluidos), así que
    el ROAS de equilibrio real es AOV bruto / contribución, no 1 / margen bruto."""
    if not isinstance(e, dict):
        raise EcomError("ecommerce debe ser un objeto")
    aov = float(aov if aov is not None else _f(e, "aov", 0.01))
    if aov <= 0:
        raise EcomError("aov debe ser > 0")
    assumptions = [f"{k} = {DEFAULTS[k]} (supuesto por defecto)" for k in
                   ("payment_fee_pct", "payment_fee_fixed", "vat_rate") if k not in e]
    vat = _f(e, "vat_rate", 0, 0.5) if e.get("prices_include_vat", True) else 0.0
    net = aov / (1 + vat)
    ship_charged_net = _f(e, "shipping_charged", 0) / (1 + vat)
    product_net = max(0.0, net - ship_charged_net)
    if e.get("cogs_per_order") is not None:
        cogs = _f(e, "cogs_per_order", 0)
    elif e.get("cogs_pct") is not None:
        cogs = product_net * _f(e, "cogs_pct", 0, 1)
    else:
        raise EcomError("Indica ecommerce.cogs_pct (coste de producto sobre precio sin IVA) o cogs_per_order")
    shipping = _f(e, "shipping_cost", 0)
    fees = aov * _f(e, "payment_fee_pct", 0, 0.2) + _f(e, "payment_fee_fixed", 0)
    fulfil = _f(e, "fulfilment_cost", 0)
    rr = _f(e, "return_rate", 0, 0.9)
    returns = rr * (net - cogs * _f(e, "restock_rate", 0, 1) + _f(e, "return_cost", 0))
    contribution = net - cogs - shipping - fees - fulfil - returns
    repeat = _f(e, "repeat_orders_12m", 1, 50)
    share = _f(e, "profit_share_target", 0, 0.95)
    out: dict[str, Any] = {
        "aov": round(aov, 2),
        "waterfall": [
            {"concept": "Pedido medio (lo que ve Meta)", "value": round(aov, 2)},
            {"concept": "IVA", "value": round(net - aov, 2)},
            {"concept": "Coste de producto", "value": round(-cogs, 2)},
            {"concept": "Envío", "value": round(-shipping, 2)},
            {"concept": "Comisiones de pago", "value": round(-fees, 2)},
            {"concept": "Preparación y embalaje", "value": round(-fulfil, 2)},
            {"concept": "Devoluciones (esperado)", "value": round(-returns, 2)},
            {"concept": "Contribución antes de publicidad", "value": round(contribution, 2)},
        ],
        "net_revenue": round(net, 2), "contribution": round(contribution, 2),
        "contribution_margin_pct": round(contribution / aov, 4),
        "assumptions": assumptions, "warnings": [],
    }
    if contribution <= 0:
        out.update(breakeven_cpa=0.0, breakeven_roas=None, target_cpa=None, target_roas=None,
                   ltv_contribution_12m=round(contribution * repeat, 2))
        out["warnings"].append("Pierdes dinero en cada pedido ANTES de publicidad: sube precio o AOV (packs), baja "
                               "costes o cambia de producto antes de invertir en Meta.")
        return out
    target_cpa = contribution * (1 - share)
    ltv = contribution * repeat
    out.update({
        "breakeven_cpa": round(contribution, 2), "breakeven_roas": round(aov / contribution, 2),
        "target_cpa": round(target_cpa, 2), "target_roas": round(aov / target_cpa, 2) if target_cpa else None,
        "profit_share_target": share,
        "ltv_contribution_12m": round(ltv, 2), "ltv_breakeven_cpa": round(ltv, 2),
        "ltv_breakeven_roas_first_order": round(aov / ltv, 2),
        "repeat_orders_12m": repeat,
    })
    if out["breakeven_roas"] > 4:
        out["warnings"].append(f"ROAS de equilibrio {out['breakeven_roas']}: muy exigente para captar en frío. "
                               "Prioriza subir el AOV (packs, umbral de envío gratis) o el margen antes de escalar.")
    if repeat > 1.15:
        out["warnings"].append(f"Con {repeat} pedidos/cliente al año puedes aceptar un primer pedido hasta ROAS "
                               f"{out['ltv_breakeven_roas_first_order']} en adquisición (recuperas con la recompra), "
                               "siempre que el flujo de caja lo permita.")
    return out


def account_economics(account: dict[str, Any]) -> dict[str, Any] | None:
    e = account.get("ecommerce") if isinstance(account, dict) else None
    if not isinstance(e, dict):
        return None
    aov = e.get("aov") or (account.get("kpi") or {}).get("aov")
    try:
        return unit_economics(e, float(aov) if aov else None)
    except (EcomError, TypeError, ValueError):
        return None


def contribution_margin(account: dict[str, Any]) -> float | None:
    """Margen de contribución sobre el valor que reporta Meta (para POAS, CPA de equilibrio y decisiones)."""
    ue = account_economics(account)
    if ue and ue["contribution_margin_pct"] > 0:
        return ue["contribution_margin_pct"]
    return None


# ------------------------------------------------------------------------------------------------ pedidos
ORDER_COLUMNS = {
    "order_id": {"name", "order_id", "order_number", "numero_de_pedido", "numero_pedido", "pedido", "id_pedido",
                 "order", "id"},
    "date": {"created_at", "order_date", "fecha", "date", "fecha_pedido", "paid_at", "fecha_de_pedido"},
    "email": {"email", "customer_email", "billing_email", "correo", "correo_electronico", "email_cliente"},
    "customer_id": {"customer_id", "id_cliente", "cliente_id"},
    "total": {"total", "order_total", "order_total_amount", "importe_total", "total_pedido", "total_price",
              "current_total_price"},
    "shipping": {"shipping", "order_shipping_amount", "envio", "gastos_de_envio", "shipping_amount",
                 "total_shipping"},
    "taxes": {"taxes", "tax", "iva", "order_tax_amount", "total_tax", "impuestos"},
    "discount": {"discount_amount", "descuento", "cart_discount_amount", "total_discounts"},
    "refunded": {"refunded_amount", "importe_reembolsado", "refund_amount", "total_refunded", "reembolsado"},
    "status": {"financial_status", "order_status", "estado", "status", "estado_del_pedido"},
    "cancelled": {"cancelled_at", "cancelado"},
    "product": {"lineitem_name", "item_name", "product", "producto", "product_name", "nombre_producto", "title"},
    "sku": {"lineitem_sku", "sku", "referencia"},
    "qty": {"lineitem_quantity", "quantity", "cantidad", "qty", "item_quantity"},
    "price": {"lineitem_price", "item_cost", "precio", "unit_price", "item_price", "price", "precio_unitario"},
}
EXCLUDED_STATUS = {"voided", "cancelled", "canceled", "cancelado", "failed", "fallido", "pending", "pendiente",
                   "on_hold", "en_espera", "draft", "trash"}
REFUNDED_STATUS = {"refunded", "reembolsado"}


def _parse_date(v: Any) -> dt.date | None:
    s = str(v or "").strip()
    if not s:
        return None
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return dt.date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return None
    m = re.match(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", s)        # dd/mm/aaaa (formato español)
    if m:
        try:
            return dt.date(int(m[3]), int(m[2]), int(m[1]))
        except ValueError:
            return None
    return None


def _cust(email: str, cid: str) -> str:
    e = str(email or "").strip().lower()
    if "@" in e:
        return hashlib.sha256(e.encode()).hexdigest()[:16]
    c = str(cid or "").strip()
    return "id:" + hashlib.sha256(c.encode()).hexdigest()[:16] if c else ""


def _pick(row: dict[str, Any], field: str) -> Any:
    for c in sorted(ORDER_COLUMNS[field]):
        v = row.get(c)
        if v not in (None, ""):
            return v
    return None


def load_orders(text: str) -> list[dict[str, Any]]:
    """CSV de pedidos de Shopify (una fila por línea de producto), WooCommerce, genérico, o JSON (lista de pedidos
    con line_items). Devuelve pedidos válidos sin datos personales (cliente = hash)."""
    t = (text or "").lstrip("\ufeff").strip()
    if not t:
        raise EcomError("Export de pedidos vacío")
    rows: list[dict[str, Any]] = []
    if t[0] in "[{":
        data = json.loads(t)
        data = data.get("orders", data.get("data", data)) if isinstance(data, dict) else data
        if not isinstance(data, list):
            raise EcomError("El JSON de pedidos debe ser una lista")
        for o in data:
            if not isinstance(o, dict):
                continue
            base = {_key(k): v for k, v in o.items() if not isinstance(v, (list, dict))}
            cust = o.get("customer") if isinstance(o.get("customer"), dict) else {}
            if cust.get("email") and not base.get("email"):
                base["email"] = cust["email"]
            if cust.get("id") and not base.get("customer_id"):
                base["customer_id"] = cust["id"]
            if o.get("name") or o.get("order_number"):
                base["name"] = o.get("name") or o.get("order_number")
            lines = o.get("line_items") or o.get("lines") or [{}]
            for i, li in enumerate(lines if isinstance(lines, list) else [{}]):
                li = {_key(k): v for k, v in (li or {}).items() if not isinstance(v, (list, dict))}
                rows.append({**(base if i == 0 else {"name": base.get("name"), "id": base.get("id")}),
                             **{("lineitem_" + k if k in ("name", "sku", "quantity", "price") else k): v
                                for k, v in li.items() if k in ("name", "title", "sku", "quantity", "price")}})
    else:
        try:
            dialect = csv.Sniffer().sniff(t[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = [{_key(k): v for k, v in r.items() if k} for r in csv.DictReader(io.StringIO(t), dialect=dialect)]
    orders: dict[str, dict[str, Any]] = {}
    order_seq: list[str] = []
    for r in rows:
        oid = str(_pick(r, "order_id") or "").strip()
        if not oid:
            continue
        o = orders.get(oid)
        if o is None:
            o = orders[oid] = {"order_id": oid, "date": None, "customer": "", "total": 0.0, "shipping": 0.0,
                               "taxes": 0.0, "discount": 0.0, "refunded": 0.0, "status": "", "cancelled": False,
                               "lines": []}
            order_seq.append(oid)
        # Campos de pedido: Shopify solo los rellena en la primera fila de cada pedido
        if o["date"] is None:
            o["date"] = _parse_date(_pick(r, "date"))
        if not o["customer"]:
            o["customer"] = _cust(_pick(r, "email"), _pick(r, "customer_id"))
        for f in ("total", "shipping", "taxes", "discount", "refunded"):
            v = _pick(r, f)
            if v not in (None, "") and not o.get(f"_{f}_set"):
                o[f] = parse_amount(v)
                o[f"_{f}_set"] = True
        st = _key(_pick(r, "status") or "")
        if st and not o["status"]:
            o["status"] = st
        if _pick(r, "cancelled"):
            o["cancelled"] = True
        name = str(_pick(r, "product") or "").strip()
        if name or _pick(r, "sku"):
            qty = parse_amount(_pick(r, "qty") or 1) or 1.0
            o["lines"].append({"product": name[:120] or str(_pick(r, "sku")), "sku": str(_pick(r, "sku") or "")[:60],
                               "qty": qty, "price": parse_amount(_pick(r, "price") or 0)})
    out = []
    for oid in order_seq:
        o = {k: v for k, v in orders[oid].items() if not k.startswith("_")}
        if o["cancelled"] or o["status"] in EXCLUDED_STATUS or o["date"] is None:
            continue
        if not o["total"]:
            o["total"] = sum(li["qty"] * li["price"] for li in o["lines"]) + o["shipping"]
        if o["status"] in REFUNDED_STATUS and not o["refunded"]:
            o["refunded"] = o["total"]
        o["refunded"] = min(o["refunded"], o["total"])
        if o["total"] > 0:
            out.append(o)
    if not out:
        raise EcomError("No hay pedidos válidos (revisa columnas: pedido, fecha, total; estados cancelados excluidos)")
    out.sort(key=lambda o: (o["date"], o["order_id"]))
    return out


# ------------------------------------------------------------------------------------------------ tienda
def _first_orders(orders: list[dict[str, Any]]) -> dict[str, str]:
    first: dict[str, str] = {}
    for o in orders:                                     # ordenados por fecha
        if o["customer"] and o["customer"] not in first:
            first[o["customer"]] = o["order_id"]
    return first


def store_metrics(orders: list[dict[str, Any]], since: str | None = None, until: str | None = None,
                  spend: float | None = None, meta_revenue: float | None = None,
                  meta_purchases: float | None = None, economics: dict[str, Any] | None = None,
                  other_channels_share: float | None = None) -> dict[str, Any]:
    """Métricas de caja del periodo. El export debe incluir el HISTÓRICO previo para distinguir clientes nuevos
    (un cliente es nuevo si su primer pedido del archivo cae en el periodo)."""
    s = _parse_date(since) if since else None
    u = _parse_date(until) if until else None
    first = _first_orders(orders)
    per = [o for o in orders if (not s or o["date"] >= s) and (not u or o["date"] <= u)]
    if not per:
        raise EcomError("No hay pedidos en el periodo indicado")
    gross = sum(o["total"] for o in per)
    refunds = sum(o["refunded"] for o in per)
    net = gross - refunds
    n = len(per)
    known = [o for o in per if o["customer"]]
    new_orders = [o for o in known if first.get(o["customer"]) == o["order_id"]]
    new_rev = sum(o["total"] - o["refunded"] for o in new_orders)
    history_days = (per[0]["date"] - orders[0]["date"]).days
    out: dict[str, Any] = {
        "period": {"since": str(s or per[0]["date"]), "until": str(u or per[-1]["date"]),
                   "history_days_before": history_days},
        "orders": n, "gross_revenue": round(gross, 2), "refunds": round(refunds, 2), "net_revenue": round(net, 2),
        "refund_rate": round(refunds / gross, 4) if gross else 0.0, "aov": round(gross / n, 2),
        "new_customers": len(new_orders), "new_customer_revenue": round(new_rev, 2),
        "returning_order_share": round(1 - len(new_orders) / len(known), 4) if known else None,
        "unknown_customer_orders": n - len(known), "insights": [], "daily": [],
    }
    if history_days < 60:
        out["insights"].append({"level": "warning", "text": f"Solo hay {history_days} días de histórico antes del "
                                "periodo: los «clientes nuevos» están sobrestimados. Exporta ≥ 12 meses."})
    cm = economics.get("contribution_margin_pct") if economics else None
    if cm:
        out["contribution_before_ads"] = round(net * cm, 2)
    if spend:
        out["spend"] = round(spend, 2)
        out["mer"] = round(net / spend, 2)
        out["nc_cac"] = round(spend / len(new_orders), 2) if new_orders else None
        out["nc_roas"] = round(new_rev / spend, 2)
        if cm:
            after = net * cm - spend
            out["contribution_after_ads"] = round(after, 2)
            out["profitable"] = after >= 0
            be = economics.get("breakeven_roas")
            if after < 0:
                out["insights"].append({"level": "critical", "text": (
                    f"La tienda PIERDE {_n(abs(after))} tras publicidad (MER {out['mer']} < equilibrio {be}). "
                    "No escales aunque Meta muestre buen ROAS: corrige oferta/AOV o recorta lo que no es rentable.")})
            else:
                out["insights"].append({"level": "good", "text": (
                    f"Beneficio de contribución tras publicidad: {_n(after)} (MER {out['mer']} vs. equilibrio {be}).")})
        ltv = economics.get("ltv_contribution_12m") if economics else None
        if ltv and out.get("nc_cac"):
            out["nc_cac_vs_ltv"] = round(out["nc_cac"] / ltv, 2)
            if out["nc_cac"] > ltv:
                out["insights"].append({"level": "critical", "text": (
                    f"Cada cliente nuevo cuesta {out['nc_cac']:.2f} y deja {ltv:.2f} de contribución en 12 meses: "
                    "la captación destruye valor.")})
    if meta_revenue is not None and gross:
        ratio = meta_revenue / gross
        out["meta_attribution_share"] = round(ratio, 3)
        if meta_purchases is not None:
            out["meta_purchase_share"] = round(meta_purchases / n, 3)
        others = other_channels_share if other_channels_share is not None else 0.3
        if ratio > 1.0:
            out["insights"].append({"level": "critical", "text": (
                f"Meta se atribuye {ratio:.0%} de las ventas de la tienda: sobreatribución (ventanas de vista, "
                "duplicados de píxel/CAPI). Decide con MER y nc-ROAS, no con el ROAS de Meta.")})
        elif ratio > 1 - others + 0.15:
            out["insights"].append({"level": "warning", "text": (
                f"Meta reclama el {ratio:.0%} de los ingresos aunque hay otros canales: probable sobreatribución.")})
        elif ratio < 0.25:
            out["insights"].append({"level": "warning", "text": (
                f"Meta solo registra el {ratio:.0%} de los ingresos: revisa píxel + Conversions API (deduplicación "
                "por event_id) y que el valor se envíe en el evento Purchase.")})
    days: dict[str, dict[str, float]] = defaultdict(lambda: {"revenue": 0.0, "orders": 0, "new_customers": 0})
    for o in per:
        d = days[str(o["date"])]
        d["revenue"] += o["total"] - o["refunded"]
        d["orders"] += 1
        d["new_customers"] += first.get(o["customer"]) == o["order_id"] if o["customer"] else 0
    out["daily"] = [{"date": k, **{kk: round(vv, 2) for kk, vv in v.items()}} for k, v in sorted(days.items())]
    return out


def products(orders: list[dict[str, Any]], since: str | None = None, until: str | None = None,
             sku_cogs: dict[str, float] | None = None, vat_rate: float = 0.21, limit: int = 30) -> dict[str, Any]:
    """Qué productos empujar en Meta y cómo.

    HÉROE: ~50 % de los ingresos → anúncialo en prospección (más volumen, más datos).
    PUERTA DE ENTRADA: lo primero que compran los clientes nuevos y con mejor recompra → producto de captación.
    UPSELL/PACK: margen alto y poco volumen → súbelo en packs, venta cruzada o umbral de envío gratis.
    COLA: el resto → catálogo dinámico (DPA), no presupuesto propio.
    """
    s = _parse_date(since) if since else None
    u = _parse_date(until) if until else None
    first = _first_orders(orders)
    cust_orders: dict[str, int] = defaultdict(int)
    for o in orders:
        if o["customer"]:
            cust_orders[o["customer"]] += 1
    stats: dict[str, dict[str, Any]] = {}
    for o in orders:
        in_period = (not s or o["date"] >= s) and (not u or o["date"] <= u)
        is_first = bool(o["customer"]) and first.get(o["customer"]) == o["order_id"]
        for li in o["lines"]:
            k = li["sku"] or li["product"]
            p = stats.setdefault(k, {"key": k, "product": li["product"], "sku": li["sku"], "units": 0.0,
                                     "revenue": 0.0, "orders": 0, "entry_customers": 0, "entry_repeaters": 0,
                                     "prices": []})
            if in_period:
                p["units"] += li["qty"]
                p["revenue"] += li["qty"] * li["price"]
                p["orders"] += 1
                p["prices"].append(li["price"])
            if is_first:
                p["entry_customers"] += 1
                p["entry_repeaters"] += cust_orders[o["customer"]] > 1
    rows = [p for p in stats.values() if p["revenue"] > 0 or p["entry_customers"]]
    total = sum(p["revenue"] for p in rows) or 1.0
    rows.sort(key=lambda p: -p["revenue"])
    cum = 0.0
    repeat_rates = [p["entry_repeaters"] / p["entry_customers"] for p in rows if p["entry_customers"] >= 5]
    med_repeat = sorted(repeat_rates)[len(repeat_rates) // 2] if repeat_rates else None
    margins = []
    for p in rows:
        price = (sum(p["prices"]) / len(p["prices"])) if p["prices"] else None
        p["avg_price"] = round(price, 2) if price else None
        p["revenue_share"] = round(p["revenue"] / total, 4)
        p["entry_repeat_rate"] = round(p["entry_repeaters"] / p["entry_customers"], 3) if p["entry_customers"] else None
        cogs = (sku_cogs or {}).get(p["sku"]) if p["sku"] else None
        if cogs is not None and price:
            p["margin_pct"] = round(1 - cogs / (price / (1 + vat_rate)), 3)
            margins.append(p["margin_pct"])
        else:
            p["margin_pct"] = None
    avg_margin = sum(margins) / len(margins) if margins else None
    for p in rows:
        share_before = cum
        cum += p["revenue_share"]
        low_margin = p["margin_pct"] is not None and p["margin_pct"] < 0.3
        if share_before < 0.5 and not low_margin:
            p["role"], p["action"] = "HÉROE", "Prospección con presupuesto propio y 3-5 ángulos creativos nuevos/semana"
        elif (p["entry_customers"] >= 5 and med_repeat is not None and p["entry_repeat_rate"] is not None
              and p["entry_repeat_rate"] >= med_repeat):
            p["role"], p["action"] = ("PUERTA DE ENTRADA", "Producto de captación: anúncialo a público frío; acepta "
                                      "un ROAS de primer pedido más bajo porque estos clientes repiten")
        elif p["margin_pct"] is not None and avg_margin is not None and p["margin_pct"] > avg_margin \
                and p["revenue_share"] < 0.05:
            p["role"], p["action"] = "UPSELL/PACK", "Súbelo en packs, venta cruzada y como regalo de umbral"
        elif low_margin and share_before < 0.5:
            p["role"], p["action"] = ("VOLUMEN SIN MARGEN", "Vende mucho pero deja poco: úsalo en packs con productos "
                                      "de margen alto, no como anuncio principal")
        else:
            p["role"], p["action"] = "COLA", "Catálogo dinámico (DPA) y retargeting; sin presupuesto propio"
        del p["prices"]
        for k in ("units", "revenue"):
            p[k] = round(p[k], 2)
    roles: dict[str, int] = defaultdict(int)
    for p in rows:
        roles[p["role"]] += 1
    return {"products": rows[:limit], "total_products": len(rows), "roles": dict(roles),
            "hero_concentration": round(sum(p["revenue_share"] for p in rows[:3]), 3),
            "median_entry_repeat_rate": med_repeat}


# ------------------------------------------------------------------------------------------------ ofertas
def _nice(x: float) -> float:
    step = 5 if x < 100 else 10 if x < 300 else 25
    return float(math.ceil(x / step) * step)


def offer_lab(e: dict[str, Any], current_roas: float | None = None, bundle_size: int = 2,
              bundle_discount: float = 0.15, gift_cost: float | None = None) -> dict[str, Any]:
    """Compara ofertas por contribución por pedido y ROAS de equilibrio (la oferta que más vende no siempre es la
    que más deja). Ningún número se inventa: todo sale de la unidad económica de la marca."""
    base = unit_economics(e)
    aov = base["aov"]
    rows = [{"offer": "Sin oferta (precio completo)", "aov": aov, "contribution": base["contribution"],
             "breakeven_roas": base["breakeven_roas"], "note": "Referencia"}]

    def variant(label: str, note: str, **over: Any) -> None:
        try:
            ue = unit_economics({**e, **{k: v for k, v in over.items() if k != "aov"}}, over.get("aov", aov))
        except EcomError:
            return
        rows.append({"offer": label, "aov": ue["aov"], "contribution": ue["contribution"],
                     "breakeven_roas": ue["breakeven_roas"], "note": note})

    base_cogs = -base["waterfall"][2]["value"]          # coste de producto del pedido medio (fijo)
    for d in (0.1, 0.2, 0.3):
        # El descuento baja el precio, NO el coste del producto: se fija el coste absoluto del pedido medio
        variant(f"Descuento {int(d * 100)} %", "Sube conversión, pero cada pedido deja menos",
                aov=aov * (1 - d), cogs_per_order=base_cogs)
    ship = float(e.get("shipping_charged") or 0)
    threshold = _nice(aov * 1.3)
    if ship > 0:
        variant(f"Envío gratis desde {threshold:.0f}", "Sube el AOV: el cliente añade producto para llegar al umbral "
                "(estimación: pedido medio = umbral)", aov=threshold - ship, shipping_charged=0)
    else:
        variant(f"Envío gratis desde {threshold:.0f}", "Ya no cobras envío: úsalo como umbral para subir el AOV "
                "(estimación: pedido medio = umbral)", aov=threshold)
    n = max(2, int(bundle_size))
    variant(f"Pack {n} uds. −{int(bundle_discount * 100)} %", "El envío y la preparación se pagan una vez: suele ser "
            "la oferta más rentable para escalar", aov=aov * n * (1 - bundle_discount), cogs_per_order=base_cogs * n)
    g = gift_cost if gift_cost is not None else round(base["net_revenue"] * 0.08, 2)
    variant(f"Regalo (coste {g:.2f}) en la compra", "Mantiene el precio y la percepción de marca",
            fulfilment_cost=float(e.get("fulfilment_cost") or 0) + g)
    for r in rows:
        r["contribution_vs_base"] = round(r["contribution"] / base["contribution"] - 1, 3) \
            if base["contribution"] > 0 else None
        r["extra_orders_needed"] = (round(base["contribution"] / r["contribution"] - 1, 3)
                                    if r["contribution"] > 0 and base["contribution"] > 0 else None)
    out: dict[str, Any] = {"base": base, "offers": rows, "free_shipping_threshold": threshold}
    if current_roas and base["contribution"] > 0:
        # Descuento máximo que aguanta el ROAS actual sin perder dinero (bisección sobre el precio)
        lo, hi = 0.0, 0.9
        for _ in range(40):
            mid = (lo + hi) / 2
            # Con los mismos pedidos, el ROAS baja en la misma proporción que el precio: es rentable mientras
            # ROAS_actual·(1−d) ≥ AOV·(1−d) / contribución(d)  ⇔  contribución(d) ≥ AOV / ROAS_actual
            try:
                ue = unit_economics({**e, "cogs_per_order": base_cogs}, aov * (1 - mid))
                ok = ue["contribution"] > 0 and aov / ue["contribution"] <= current_roas
            except EcomError:
                ok = False
            lo, hi = (mid, hi) if ok else (lo, mid)
        out["max_discount_at_current_roas"] = round(lo, 3)
        out["max_discount_note"] = "Suponiendo los mismos pedidos: si el descuento no sube la conversión, por encima de este % pierdes dinero"
        out["current_roas"] = current_roas
    best = max((r for r in rows if r["breakeven_roas"]), key=lambda r: r["contribution"], default=None)
    out["recommendation"] = (f"Mayor contribución por pedido: «{best['offer']}» ({best['contribution']:.2f} por pedido, "
                             f"ROAS de equilibrio {best['breakeven_roas']}). Prueba descuentos solo si la conversión "
                             "sube más que los pedidos extra necesarios." if best else "")
    return out


# ------------------------------------------------------------------------------------------------ escalado
def scale_plan(current_daily_spend: float, current_roas: float, contribution_margin: float,
               target_daily_revenue: float | None = None, elasticity: float | None = None,
               step_pct: float = 20, hours_between_steps: float = 48, max_days: int = 60,
               mode: str = "growth", growth_buffer: float = 0.15) -> dict[str, Any]:
    """Escalado rápido con disciplina de margen.

    Modelo de rendimientos decrecientes: ROAS(S) = ROAS0 · (S/S0)^(−k). k sale de la elasticidad medida
    (métricas avanzadas: elasticidad del ROAS al gasto) o se supone 0,25 (marcado como supuesto).
    Gasto óptimo: donde el ROAS MARGINAL iguala el de equilibrio → máximo beneficio absoluto.
    Techo: donde el ROAS MEDIO cae al de equilibrio → a partir de ahí cada euro pierde dinero.
    mode="profit": ir al gasto de máximo beneficio. mode="growth" (por defecto): máximo volumen manteniendo el ROAS
    medio ≥ equilibrio × (1 + growth_buffer) — más facturación y clientes nuevos con beneficio garantizado.
    """
    if mode not in ("growth", "profit"):
        raise EcomError("mode debe ser growth o profit")
    if current_daily_spend <= 0 or current_roas <= 0 or not 0 < contribution_margin < 1:
        raise EcomError("Necesito gasto diario > 0, ROAS > 0 y margen de contribución entre 0 y 1")
    assumptions = []
    k = elasticity
    if k is None or not 0.02 <= k <= 0.9:
        if k is not None:
            assumptions.append(f"Elasticidad medida {k} fuera de rango razonable: se usa 0,25")
        else:
            assumptions.append("Elasticidad supuesta k = 0,25 (cada +100 % de gasto ≈ −16 % de ROAS); mídela con "
                               "≥ 10 días de gasto variable para afinar")
        k = 0.25
    s0, r0, cm = current_daily_spend, current_roas, contribution_margin
    be = 1 / cm

    def roas(s: float) -> float:
        return r0 * (s / s0) ** (-k)

    def profit(s: float) -> float:
        return s * roas(s) * cm - s

    s_opt = s0 * (r0 * (1 - k) * cm) ** (1 / k)
    s_ceiling = s0 * (r0 * cm) ** (1 / k)
    s_growth = s0 * (r0 / (be * (1 + growth_buffer))) ** (1 / k)
    out: dict[str, Any] = {
        "breakeven_roas": round(be, 2), "elasticity_k": k, "assumptions": assumptions,
        "current": {"daily_spend": round(s0, 2), "roas": round(r0, 2), "daily_profit": round(profit(s0), 2)},
        "optimal": {"daily_spend": round(s_opt, 2), "roas": round(roas(s_opt), 2),
                    "daily_revenue": round(s_opt * roas(s_opt), 2), "daily_profit": round(profit(s_opt), 2)},
        "ceiling": {"daily_spend": round(s_ceiling, 2), "roas": round(be, 2)},
        "growth_limit": {"daily_spend": round(s_growth, 2), "roas": round(be * (1 + growth_buffer), 2),
                         "daily_revenue": round(s_growth * roas(s_growth), 2),
                         "daily_profit": round(profit(s_growth), 2)},
        "mode": mode,
        "warnings": [],
    }
    if r0 < be:
        out["warnings"].append(f"ROAS actual {r0} < equilibrio {be:.2f}: NO escales. Primero creatividades, oferta "
                               "y AOV hasta superar el equilibrio.")
        out["verdict"] = "NO ESCALAR"
        return out
    goal_spend = None
    if target_daily_revenue:
        # Ingresos(S) = r0·S0^k·S^(1−k) → S = (objetivo / (r0·S0^k))^(1/(1−k))
        goal_spend = (target_daily_revenue / (r0 * s0 ** k)) ** (1 / (1 - k))
        out["goal"] = {"daily_revenue": round(target_daily_revenue, 2), "daily_spend": round(goal_spend, 2),
                       "roas": round(roas(goal_spend), 2), "daily_profit": round(profit(goal_spend), 2),
                       "profitable": goal_spend <= s_ceiling}
        if goal_spend > s_ceiling:
            out["warnings"].append("El objetivo de facturación exige gastar por encima del techo rentable con la "
                                   "eficiencia actual: necesitas mejores creatividades/oferta (subir ROAS0) o AOV, "
                                   "no solo más presupuesto.")
    limit = s_growth if mode == "growth" else s_opt
    target = min(goal_spend, limit) if goal_spend else limit
    if goal_spend and limit < goal_spend <= s_ceiling:
        out["warnings"].append(f"Con la eficiencia actual el objetivo solo es alcanzable hasta {_n(limit)}/día "
                               f"({'colchón de margen' if mode == 'growth' else 'máximo beneficio'}). Para llegar: "
                               "más creatividades ganadoras, mejor oferta/AOV o más recompra.")
    if target > s0 * 1.05:
        out["verdict"] = "ESCALAR"
    elif target < s0 * 0.95:
        out["verdict"] = "REDUCIR"
        out["warnings"].append(f"Gastas {_n(s0)}/día y el límite {'de crecimiento rentable' if mode == 'growth' else 'óptimo'}"
                               f" es {_n(target)}/día: los últimos euros ganan menos de lo que cuestan. Recorta lo "
                               "que esté por debajo del equilibrio (decisiones PAUSAR) antes que bajar todo.")
    else:
        out["verdict"] = "MANTENER"
    out["target_daily_spend"] = round(target, 2)
    # Calendario: subida vertical (step_pct cada N horas en lo que funciona) + horizontal (duplicar ganadores en
    # nuevos ad sets/campañas con ~el mismo presupuesto) para ir más rápido sin reiniciar el aprendizaje.
    schedule, s, day = [], s0, 0
    step_days = max(1, round(hours_between_steps / 24))
    while s < target * 0.999 and day <= max_days:
        day += step_days
        vertical = s * step_pct / 100
        horizontal = s * 0.3 if s * 1.5 <= target and day % (step_days * 2) == 0 else 0.0
        s = min(target, s + vertical + horizontal)
        schedule.append({"day": day, "daily_spend": round(s, 2), "expected_roas": round(roas(s), 2),
                         "move": "vertical +" + str(int(step_pct)) + " %" + (" + horizontal (duplicar ganadores)"
                                                                             if horizontal else "")})
    out["schedule"] = schedule
    out["days_to_target"] = schedule[-1]["day"] if schedule else 0
    out["creatives_per_week"] = max(3, math.ceil(target / 150))
    out["rules"] = [
        "Sube solo lo que está por encima del ROAS objetivo con confianza (decisión ESCALAR del informe)",
        f"Antes de cada subida: ROAS de los últimos 3 días ≥ {be * 1.15:.2f} (equilibrio + 15 %)",
        "Si el ROAS cae por debajo del equilibrio 2 días seguidos: vuelve al escalón anterior",
        f"Producción creativa: ~{out['creatives_per_week']} creatividades nuevas/semana para sostener ese gasto "
        "(heurística de agencia: 1 por cada 150 de gasto diario, mínimo 3)",
        "Toda subida es una acción de gasto: la aprueba una persona (el sistema solo la propone)",
    ]
    return out


# ------------------------------------------------------------------------------------------------ calendario
def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    d = dt.date(year, month, 1)
    d += dt.timedelta(days=(weekday - d.weekday()) % 7)
    return d + dt.timedelta(weeks=n - 1)


def _events(year: int, country: str) -> list[dict[str, Any]]:
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    bf = thanksgiving + dt.timedelta(days=1)
    ev = [
        {"name": "Rebajas de invierno", "date": dt.date(year, 1, 7), "days": 14, "type": "rebajas"},
        {"name": "San Valentín", "date": dt.date(year, 2, 14), "days": 1, "type": "regalo"},
        {"name": "Rebajas de verano", "date": dt.date(year, 7, 1), "days": 21, "type": "rebajas"},
        {"name": "Vuelta al cole / rentrée", "date": dt.date(year, 9, 1), "days": 14, "type": "temporada"},
        {"name": "Singles Day (11.11)", "date": dt.date(year, 11, 11), "days": 1, "type": "promo"},
        {"name": "Black Friday", "date": bf, "days": 4, "type": "bfcm"},
        {"name": "Cyber Monday", "date": bf + dt.timedelta(days=3), "days": 1, "type": "bfcm"},
        {"name": "Navidad (último día de envío ~18 dic, confirmar con tu transportista)", "date": dt.date(year, 12, 18),
         "days": 1, "type": "regalo"},
        {"name": "Reyes", "date": dt.date(year, 1, 6), "days": 1, "type": "regalo"},
    ]
    if country.upper() == "ES":
        ev += [{"name": "Día del Padre", "date": dt.date(year, 3, 19), "days": 1, "type": "regalo"},
               {"name": "Día de la Madre", "date": _nth_weekday(year, 5, 6, 1), "days": 1, "type": "regalo"}]
    elif country.upper() == "MX":
        ev += [{"name": "Día de las Madres", "date": dt.date(year, 5, 10), "days": 1, "type": "regalo"},
               {"name": "Hot Sale (fecha variable: confirmar)", "date": _nth_weekday(year, 5, 0, 4), "days": 9,
                "type": "promo"},
               {"name": "El Buen Fin (fecha variable: confirmar)", "date": bf - dt.timedelta(days=11), "days": 5,
                "type": "promo"}]
    else:
        ev += [{"name": "Día de la Madre (fecha según país: confirmar)", "date": _nth_weekday(year, 5, 6, 2),
                "days": 1, "type": "regalo"}]
    return ev


PREP = {
    "bfcm": [(-45, "Oferta y stock cerrados; pedir creatividades (≥ 3 conceptos × 3 formatos)"),
             (-30, "Calentar: subir prospección y captar suscriptores/lista de espera (más barato que en el pico)"),
             (-14, "Creatividades del evento listas y aprobadas; campañas creadas EN PAUSA con la oferta"),
             (-7, "Probar ganadores con presupuesto bajo; revisar píxel, CAPI y velocidad de la web"),
             (0, "Pico: subir presupuesto de lo que funciona (con aprobación) y vigilar ROAS cada 6-12 h"),
             (5, "Cierre: retargeting de carritos y compradores (venta cruzada), luego bajar presupuesto")],
    "rebajas": [(-21, "Definir descuentos rentables (offer_lab) y productos héroe"),
                (-7, "Campañas en pausa con creatividades de rebajas; listas de retargeting"),
                (0, "Lanzar (aprobación), escalar ganadores"),
                (7, "Segunda ola: últimas unidades / más descuento solo si el margen lo permite")],
    "regalo": [(-28, "Creatividades «regalo perfecto», guías de regalo y packs"),
               (-14, "Campañas en pausa; empaquetado regalo / tarjeta como ventaja"),
               (-3, "Urgencia REAL de envío (fecha límite de entrega); bajar presupuesto tras el corte")],
    "promo": [(-21, "Oferta y creatividades"), (-7, "Campañas en pausa listas"), (0, "Lanzar y escalar ganadores")],
    "temporada": [(-21, "Creatividades de temporada"), (-7, "Campañas en pausa"), (0, "Lanzar")],
}


def promo_calendar(today: dt.date | None = None, days_ahead: int = 120, country: str = "ES") -> list[dict[str, Any]]:
    today = today or dt.date.today()
    out = []
    for year in (today.year, today.year + 1):
        for ev in _events(year, country):
            delta = (ev["date"] - today).days
            if -ev["days"] < delta <= days_ahead:
                tasks = [{"date": str(ev["date"] + dt.timedelta(days=off)), "task": t,
                          "overdue": ev["date"] + dt.timedelta(days=off) < today}
                         for off, t in PREP.get(ev["type"], [])]
                out.append({"event": ev["name"], "date": str(ev["date"]), "days_left": delta,
                            "duration_days": ev["days"], "tasks": tasks})
    return sorted(out, key=lambda e: e["date"])


# ------------------------------------------------------------------------------------------------ informe
def growth_snapshot(analysis: dict[str, Any], account: dict[str, Any], orders: list[dict[str, Any]] | None = None,
                    today: dt.date | None = None) -> dict[str, Any] | None:
    """Bloque «Ecommerce» del informe: economía real, verdad de la tienda, productos, ofertas, escalado y
    calendario, con un veredicto y las 3-5 palancas de crecimiento priorizadas."""
    e = account.get("ecommerce") if isinstance(account.get("ecommerce"), dict) else None
    if not e and not orders:
        return None
    k = analysis["kpis"]
    spend = k["spend"]["value"] or 0.0
    roas = k["roas"]["value"]
    days = (analysis.get("period_days") or {}).get("current") or 1
    ue = account_economics(account)
    out: dict[str, Any] = {"economics": ue, "store": None, "products": None, "offers": None, "scale": None,
                           "calendar": promo_calendar(today, 75, str(account.get("country") or "ES")),
                           "levers": []}
    per = analysis.get("period") or {}
    if orders:
        out["store"] = store_metrics(orders, per.get("since"), per.get("until"), spend or None,
                                     k["conversion_value"]["value"], k["conversions"]["value"], ue,
                                     (e or {}).get("other_channels_share"))
        out["products"] = products(orders, per.get("since"), per.get("until"), (e or {}).get("sku_cogs"),
                                   float((e or {}).get("vat_rate", 0.21)) if (e or {}).get("prices_include_vat", True)
                                   else 0.0)
    if e and ue and ue["contribution"] > 0:
        try:
            out["offers"] = offer_lab(e, roas)
        except EcomError:
            out["offers"] = None
    el = ((analysis.get("advanced") or {}).get("elasticity") or {})
    kk = el.get("elasticity") if el.get("conclusive") and (el.get("elasticity") or 0) > 0 else None
    if ue and ue["contribution"] > 0 and spend and roas:
        goal = (e or {}).get("monthly_revenue_goal")
        try:
            out["scale"] = scale_plan(spend / days, roas, ue["contribution_margin_pct"],
                                      float(goal) / 30.4 if goal else None, kk)
        except EcomError:
            out["scale"] = None
    out["levers"] = _levers(out, ue, roas)
    return out


def _levers(g: dict[str, Any], ue: dict[str, Any] | None, roas: float | None) -> list[dict[str, str]]:
    """Palancas priorizadas: primero lo que pierde dinero, luego lo que multiplica el volumen."""
    lv: list[dict[str, str]] = []
    st, sc, of, pr = g.get("store") or {}, g.get("scale") or {}, g.get("offers") or {}, g.get("products") or {}
    if ue and ue["contribution"] <= 0:
        lv.append({"priority": "1", "lever": "Economía del pedido",
                   "action": "Cada pedido pierde dinero antes de publicidad: sube precio/AOV o baja costes antes de invertir."})
    if st.get("profitable") is False:
        lv.append({"priority": "1", "lever": "Rentabilidad real",
                   "action": f"MER {st.get('mer')} por debajo del equilibrio: pausa lo que no llega al equilibrio "
                             "y no escales hasta volver a beneficio."})
    if (st.get("meta_attribution_share") or 0) > 1:
        lv.append({"priority": "1", "lever": "Medición",
                   "action": "Meta se atribuye más ventas de las reales: decide con MER/nc-ROAS y revisa CAPI."})
    if sc and st.get("profitable") and sc.get("verdict") in ("REDUCIR", "MANTENER"):
        lv.append({"priority": "3", "lever": "Lectura del escalado",
                   "action": f"La tienda gana dinero (MER {st.get('mer')}), pero el plan usa el ROAS que atribuye Meta "
                             f"(conservador, {sc['current']['roas']}). Antes de recortar, valida con una prueba de "
                             "incrementalidad (subida controlada 7 días y mira el MER)."})
    if sc.get("verdict") == "ESCALAR":
        lv.append({"priority": "2", "lever": "Escalado",
                   "action": f"Subir de {_n(sc['current']['daily_spend'])} a {_n(sc['target_daily_spend'])}/día en "
                             f"~{sc['days_to_target']} días (vertical + horizontal), con aprobación en cada subida; "
                             f"{sc['creatives_per_week']} creatividades nuevas/semana."})
    elif sc.get("verdict") == "REDUCIR":
        lv.append({"priority": "1", "lever": "Gasto",
                   "action": f"Estás por encima del gasto rentable ({_n(sc['target_daily_spend'])}/día): recorta "
                             "primero los anuncios a PAUSAR."})
    best = None
    if of.get("offers"):
        best = max((o for o in of["offers"] if o.get("breakeven_roas")), key=lambda o: o["contribution"], default=None)
    if best and best["offer"] != "Sin oferta (precio completo)":
        lv.append({"priority": "2", "lever": "Oferta / AOV",
                   "action": f"Probar «{best['offer']}»: {best['contribution']:.2f} de contribución por pedido "
                             f"(ROAS de equilibrio {best['breakeven_roas']})."})
    heroes = [p for p in pr.get("products", []) if p["role"] == "HÉROE"][:3]
    entries = [p for p in pr.get("products", []) if p["role"] == "PUERTA DE ENTRADA"][:2]
    if heroes:
        lv.append({"priority": "2", "lever": "Producto",
                   "action": "Concentrar prospección en héroes: " + ", ".join(p["product"] for p in heroes)
                             + (". Captación con puertas de entrada: " + ", ".join(p["product"] for p in entries)
                                if entries else "")})
    if ue and ue.get("repeat_orders_12m", 1) > 1.15:
        lv.append({"priority": "3", "lever": "LTV",
                   "action": f"Con {ue['repeat_orders_12m']} pedidos/cliente/año, el ROAS mínimo de primer pedido en "
                             f"captación es {ue['ltv_breakeven_roas_first_order']}: más volumen de clientes nuevos."})
    soon = [c for c in g.get("calendar") or [] if 0 <= c["days_left"] <= 45]
    if soon:
        c = soon[0]
        pending = [t for t in c["tasks"] if not t["overdue"]]
        lv.append({"priority": "2", "lever": "Calendario",
                   "action": f"{c['event']} en {c['days_left']} días: " + (pending[0]["task"] if pending else
                                                                          "ejecutar el plan del evento")})
    return sorted(lv, key=lambda x: x["priority"])[:6]


# ------------------------------------------------------------------------------------------------ incrementalidad
# ¿El euro EXTRA trae ventas EXTRA? El ROAS de Meta mide ventas atribuidas, no ventas causadas: al escalar, Meta
# puede atribuirse pedidos que habrían llegado igual. La prueba: subir el gasto de forma controlada durante unos días,
# sin tocar nada más, y medir en la TIENDA cuánto suben las ventas por cada euro añadido (ROAS incremental).
SPEND_DATE_COLS = ("date", "date_start", "dia", "day", "fecha", "inicio_del_informe", "reporting_starts")
SPEND_COLS = ("spend", "amount_spent", "importe_gastado", "importe_gastado_eur", "amount_spent_eur",
              "amount_spent_usd", "importe_gastado_mxn", "gasto")


def load_daily_spend(text: str) -> dict[dt.date, float]:
    """Gasto diario de Meta: CSV del Administrador (desglose por día) o JSON de insights con time_increment=1.
    Varias filas del mismo día (anuncios, conjuntos) se suman."""
    t = (text or "").lstrip("\ufeff").strip()
    if not t:
        raise EcomError("Archivo de gasto diario vacío")
    if t[0] in "[{":
        data = json.loads(t)
        rows = data.get("data", data) if isinstance(data, dict) else data
        rows = [{_key(k): v for k, v in r.items()} for r in rows if isinstance(r, dict)]
    else:
        try:
            dialect = csv.Sniffer().sniff(t[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = [{_key(k): v for k, v in r.items() if k} for r in csv.DictReader(io.StringIO(t), dialect=dialect)]
    out: dict[dt.date, float] = defaultdict(float)
    for r in rows:
        d = next((_parse_date(r[c]) for c in SPEND_DATE_COLS if r.get(c)), None)
        s = next((r[c] for c in SPEND_COLS if r.get(c) not in (None, "")), None)
        if d and s is not None:
            out[d] += parse_amount(s)
    if not out:
        raise EcomError("No encuentro columnas de fecha y gasto por día (exporta con desglose «Día»)")
    return dict(out)


def _window(since: Any, until: Any) -> list[dt.date]:
    a, b = _parse_date(since), _parse_date(until)
    if not (a and b) or b < a:
        raise EcomError(f"Ventana no válida: {since} → {until}")
    return [a + dt.timedelta(days=i) for i in range((b - a).days + 1)]


def _calendar_hits(days: list[dt.date], country: str) -> list[str]:
    hits = set()
    for d in days:                         # semanas de ventas atípicas aunque no haya «evento» de un día
        if (d.month == 12 and d.day >= 20) or (d.month == 1 and d.day <= 7):
            hits.add("Navidad y Reyes (ventas atípicas del 20 dic al 7 ene)")
    for y in {d.year for d in days}:
        for ev in _events(y, country):
            span = {ev["date"] + dt.timedelta(days=i) for i in range(-3, ev["days"] + 1)}
            if span & set(days):
                hits.add(ev["name"])
    return sorted(hits)


def lift_test_design(current_daily_spend: float, increase_pct: float = 0.3, days: int = 7,
                     baseline_days: int = 14, start: dt.date | None = None, country: str = "ES") -> dict[str, Any]:
    """Diseño de la prueba de incrementalidad del escalado. No cambia nada: el aumento lo aprueba un humano."""
    if current_daily_spend <= 0:
        raise EcomError("current_daily_spend debe ser > 0")
    if not 0.1 <= increase_pct <= 1.0:
        raise EcomError("increase_pct entre 0.1 y 1.0 (subidas mayores rompen el aprendizaje y el test)")
    if days < 5 or baseline_days < days:
        raise EcomError("Usa ≥ 5 días de prueba y una base al menos igual de larga")
    start = start or dt.date.today() + dt.timedelta(days=1)
    base = [start - dt.timedelta(days=baseline_days - i) for i in range(baseline_days)]
    test = [start + dt.timedelta(days=i) for i in range(days)]
    new = round(current_daily_spend * (1 + increase_pct), 2)
    warnings = [f"La prueba coincide con «{e}»: las ventas subirían igual; muévela" for e in _calendar_hits(test, country)]
    warnings += [f"La base incluye «{e}»: elige otra base" for e in _calendar_hits(base, country)]
    return {
        "baseline": {"since": str(base[0]), "until": str(base[-1]), "daily_spend": round(current_daily_spend, 2)},
        "test": {"since": str(test[0]), "until": str(test[-1]), "daily_spend": new,
                 "extra_spend_total": round((new - current_daily_spend) * days, 2)},
        "approval_required": f"Subir el presupuesto de {current_daily_spend:.2f} a {new:.2f}/día durante {days} días "
                             "es una acción de gasto: requiere aprobación explícita",
        "rules": ["No cambies precios, ofertas, emails/SMS ni otros canales durante la base y la prueba",
                  "Sube el presupuesto de las campañas que quieres escalar, sin tocar creatividades ni segmentación",
                  "Mide con los pedidos de la TIENDA (no con el ROAS de Meta)",
                  f"Al terminar: metaads ecommerce lift pedidos.csv --spend-file gasto_diario.csv --baseline "
                  f"{base[0]}:{base[-1]} --test {test[0]}:{test[-1]}"],
        "warnings": warnings,
    }


def lift_read(orders: list[dict[str, Any]], daily_spend: dict[dt.date, float], baseline: tuple[Any, Any],
              test: tuple[Any, Any], economics: dict[str, Any] | None = None, country: str = "ES",
              z: float = 1.96) -> dict[str, Any]:
    """ROAS incremental = (ventas/día en prueba − en base) / (gasto/día en prueba − en base), con intervalo al 95 %.

    Ventas = total de los pedidos de la tienda (bruto, como el ROAS de Meta y el ROAS de equilibrio; las devoluciones
    ya están en la contribución). Veredicto contra el ROAS de equilibrio real."""
    bd, td = _window(*baseline), _window(*test)
    if set(bd) & set(td):
        raise EcomError("La base y la prueba no pueden solaparse")
    rev: dict[dt.date, float] = defaultdict(float)
    for o in orders:
        rev[o["date"]] += o["total"]

    def stats(days: list[dt.date]) -> tuple[float, float, float]:
        r = [rev.get(d, 0.0) for d in days]
        mean = sum(r) / len(r)
        var = sum((x - mean) ** 2 for x in r) / (len(r) - 1) if len(r) > 1 else 0.0
        return mean, var, sum(daily_spend.get(d, 0.0) for d in days) / len(days)

    missing = [str(d) for d in bd + td if d not in daily_spend]
    rb, vb, sb = stats(bd)
    rt, vt, st = stats(td)
    ds, dr = st - sb, rt - rb
    if ds <= 0:
        raise EcomError(f"El gasto diario no subió en la prueba ({sb:.2f} → {st:.2f}): no hay nada que medir")
    se = math.sqrt(vb / len(bd) + vt / len(td))
    iroas = dr / ds
    lo, hi = (dr - z * se) / ds, (dr + z * se) / ds
    be = (economics or {}).get("breakeven_roas")
    cm = (economics or {}).get("contribution_margin_pct")
    if be is None:
        verdict = "SIN EQUILIBRIO"
        reading = "Añade la sección ecommerce a la cuenta para comparar con tu ROAS de equilibrio real"
    elif lo >= be:
        verdict = "ESCALAR"
        reading = (f"Cada euro extra trajo {iroas:.2f} € en la tienda (mínimo {lo:.2f}) ≥ equilibrio {be}: el "
                   "escalado es rentable. Siguiente subida con el plan de escalado (requiere aprobación)")
    elif hi < be:
        verdict = "NO RENTABLE"
        reading = (f"El euro extra trae {iroas:.2f} € (máximo {hi:.2f}) < equilibrio {be}: vuelve al gasto anterior "
                   "y mejora oferta/creatividades antes de escalar")
    else:
        verdict = "NO CONCLUYENTE"
        reading = (f"ROAS incremental {iroas:.2f} con intervalo {lo:.2f}–{hi:.2f} que cruza el equilibrio {be}: "
                   "alarga la prueba o haz una subida mayor (con aprobación)")
    warnings = [f"La ventana incluye «{e}»: el resultado puede estar inflado" for e in _calendar_hits(bd + td, country)]
    if missing:
        warnings.append(f"Faltan {len(missing)} día(s) de gasto (se cuentan como 0): {', '.join(missing[:5])}")
    if len(td) < 5:
        warnings.append("Menos de 5 días de prueba: mezcla días de la semana distintos; el ruido domina")
    return {
        "baseline": {"days": len(bd), "daily_revenue": round(rb, 2), "daily_spend": round(sb, 2)},
        "test": {"days": len(td), "daily_revenue": round(rt, 2), "daily_spend": round(st, 2)},
        "delta_revenue_day": round(dr, 2), "delta_spend_day": round(ds, 2),
        "incremental_roas": round(iroas, 2), "ci95": [round(lo, 2), round(hi, 2)], "breakeven_roas": be,
        "incremental_profit_day": round(dr * cm - ds, 2) if cm is not None else None,
        "verdict": verdict, "reading": reading, "warnings": warnings,
        "assumptions": ["Todo lo demás constante (precios, ofertas, otros canales, estacionalidad)",
                        "Ventas = total bruto de pedidos válidos de la tienda (todas las fuentes)"],
    }
