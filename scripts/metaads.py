#!/usr/bin/env python3
"""metaads — CLI unificada del Sistema Experto de Meta Ads.

  python3 scripts/metaads.py serve [--port 8765] [--open]   App web local (Command Center)
  python3 scripts/metaads.py doctor                          Diagnóstico de instalación y configuración
  python3 scripts/metaads.py demo                            Dashboard con datos ficticios
  python3 scripts/metaads.py report  --input X [--compare Y] [--daily Z]
  python3 scripts/metaads.py fetch   --account act_X --last 7 --compare --daily --with-status
  python3 scripts/metaads.py plan    brief.json [--out specs/]
  python3 scripts/metaads.py validate spec.json
  python3 scripts/metaads.py preflight spec.json [--no-http] Comprobaciones antes de gastar (píxel, evento, URLs, UTMs)
  python3 scripts/metaads.py create   spec.json [--execute] [--preflight]   (todo en PAUSED; dry-run por defecto)
  python3 scripts/metaads.py autopilot [--execute]           Ciclo diario: medir → pausar perdedores → iterar → proponer
  python3 scripts/metaads.py offer offer.json                Auditoría de oferta (Ecuación de Valor, Grand Slam, hooks)
  python3 scripts/metaads.py approvals [list|approve ID --by X|reject ID --by X|history]   Bandeja de aprobaciones
  python3 scripts/metaads.py leads forms|fetch|capi         Leads: formularios, calidad por anuncio con el CRM, envío a CAPI
  python3 scripts/metaads.py clients                         Clientes de la agencia (config/clients/*.json)
  python3 scripts/metaads.py ecommerce economics|offers|scale|store|calendar|creatives|lift   Crecimiento ecommerce
  python3 scripts/metaads.py modular build|plan|specs|analyze|challengers matriz.json   Creatividades gancho × desarrollo × CTA por fases
  python3 scripts/metaads.py demo --ecommerce                Tienda ficticia: verdad de caja, productos, escalado
  python3 scripts/metaads.py sample                          Regenera data/sample/

  Multicliente: añade --client NOMBRE a cualquier comando (cuenta, estado, datos e informes aislados).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def cmd_doctor(_: list[str]) -> int:
    from meta_ads import config
    from meta_ads.api_client import MetaAdsClient, MetaAPIError
    from meta_ads.rules import RulesError, load_rules

    ok = True

    def line(state: str, msg: str) -> None:
        print(f"  [{state}] {msg}")

    print("Meta Ads — diagnóstico\n")
    line("OK" if sys.version_info >= (3, 10) else "KO", f"Python {sys.version.split()[0]} (≥ 3.10)")
    ok &= sys.version_info >= (3, 10)
    try:
        load_rules()
        line("OK", "config/decision_rules.json válido")
    except RulesError as e:
        ok = False
        line("KO", str(e))
    if config.ACCOUNT_PATH.exists():
        try:
            acc = config.load_account()
            missing = [k for k in ("ad_account_id", "currency", "conversion_event") if not acc.get(k)]
            kpi = acc.get("kpi") or {}
            if not (kpi.get("target_cpa") or kpi.get("target_roas")):
                missing.append("kpi.target_cpa|target_roas")
            line("OK" if not missing else "!!", "config/account.json" + (f" — faltan: {', '.join(missing)}" if missing else ""))
        except ValueError as e:
            ok = False
            line("KO", str(e))
    else:
        line("!!", "config/account.json no existe → cp config/account.example.json config/account.json")
    mcp = config.ROOT / ".mcp.json"
    try:
        servers = json.loads(mcp.read_text(encoding="utf-8")).get("mcpServers", {})
        url = servers.get("meta-ads", {}).get("url")
        line("OK" if url == "https://mcp.facebook.com/ads" else "!!", f".mcp.json → meta-ads = {url}")
    except (OSError, ValueError):
        line("KO", ".mcp.json ausente o no válido")
        ok = False
    hook = config.ROOT / ".claude" / "hooks" / "guard_meta_spend.py"
    line("OK" if hook.exists() else "KO", "Hook de seguridad .claude/hooks/guard_meta_spend.py")
    ok &= hook.exists()
    try:
        c = MetaAdsClient(dry_run=True)
        from meta_ads.api_client import version_age_days
        age = version_age_days(c.version)
        if age is None:
            line("!!", f"Versión de API {c.version} desconocida: confirma que está vigente en el changelog de Meta")
        elif age > 300:
            line("!!", f"Versión de API {c.version} con {age} días: Meta las retira tras ~1-2 años; considera actualizarla")
        else:
            line("OK", f"Versión de API {c.version} ({age} días)")
        if c.token:
            line("OK", f"META_ACCESS_TOKEN presente · Graph {c.version}")
            try:
                accs = MetaAdsClient(dry_run=False).me_adaccounts()
                line("OK", f"Conexión a Marketing API: {len(accs)} cuenta(s) accesibles")
            except MetaAPIError as e:
                line("!!", f"No se pudo consultar la API: {e}")
        else:
            line("--", "Sin META_ACCESS_TOKEN (opcional: solo para el fallback de Marketing API)")
    except MetaAPIError as e:
        ok = False
        line("KO", str(e))
    print("\nResultado:", "LISTO" if ok else "HAY PROBLEMAS")
    return 0 if ok else 1


def cmd_serve(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, prog="metaads serve")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="Abre el navegador")
    a = ap.parse_args(argv)
    from meta_ads.webapp import serve
    serve(a.host, a.port, a.open)
    return 0


def cmd_plan(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, prog="metaads plan", description="brief.json → plan + specs en PAUSED")
    ap.add_argument("brief")
    ap.add_argument("--out", help="Directorio donde guardar los specs generados")
    a = ap.parse_args(argv)
    from meta_ads.config import load_json
    from meta_ads.planner import PlanError, plan
    try:
        p = plan(load_json(a.brief, "brief"))
    except (ValueError, PlanError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print(json.dumps({k: p[k] for k in ("mode", "economics", "campaigns", "warnings", "next_steps")},
                     ensure_ascii=False, indent=2))
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        for s in p["specs"]:
            f = out / f"{s['campaign']['name']}.json"
            f.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Spec guardado: {f}")
    return 0


def cmd_autopilot(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, prog="metaads autopilot", description=(
        "Ciclo diario. Sin --execute es una simulación completa. Con --execute pausa perdedores y crea iteraciones "
        "EN PAUSA solo si account.autopilot lo permite. Nunca activa ni sube presupuestos."))
    ap.add_argument("--account", help="config/account.json (por defecto)")
    ap.add_argument("--input", help="Insights del periodo (si se omite, se descargan por API con token)")
    ap.add_argument("--compare")
    ap.add_argument("--daily")
    ap.add_argument("--breakdown", action="append")
    ap.add_argument("--crm")
    ap.add_argument("--orders", help="Pedidos de la tienda (CSV Shopify/WooCommerce o JSON): bloquea escalados si la "
                                     "tienda pierde dinero de verdad")
    ap.add_argument("--last", type=int, default=7)
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    from meta_ads import autopilot, config
    from meta_ads.api_client import MetaAdsClient, MetaAPIError
    from meta_ads.csv_import import load_crm_any
    from meta_ads.fetcher import fetch, resolve_period
    from meta_ads.reporting import build_report, read_rows
    from meta_ads.rules import RulesError
    out = Path(a.out or config.REPORTS_DIR)
    try:
        acc = config.load_account(a.account)
        if not acc.get("ad_account_id"):
            raise ValueError("Configura ad_account_id en config/account.json")
        ev = acc.get("conversion_event") or "purchase"
        client = None
        if a.input:
            cur, prev, daily = read_rows(a.input, ev), read_rows(a.compare, ev), read_rows(a.daily, ev)
            bd = [r for p in (a.breakdown or []) for r in (read_rows(p, ev) or [])] or None
        else:
            reader = MetaAdsClient(dry_run=False)
            since, until = resolve_period(a.last, None, None)
            paths = fetch(reader, acc["ad_account_id"], since, until, compare=True, daily=True, with_status=True,
                          breakdowns=True)
            load = lambda k: json.loads(Path(paths[k]).read_text(encoding="utf-8")) if k in paths else None  # noqa: E731
            cur, prev, daily, bd = load("current"), load("previous"), load("daily"), load("breakdown")
        crm = load_crm_any(Path(a.crm).read_text(encoding="utf-8-sig")) if a.crm else None
        orders = None
        if a.orders:
            from meta_ads.ecommerce import load_orders
            orders = load_orders(Path(a.orders).read_text(encoding="utf-8-sig"))
        rep = build_report(cur or [], prev, acc, out, daily, breakdown=bd, crm=crm, tag="autopilot", orders=orders)
        if a.execute:
            client = MetaAdsClient(dry_run=False)
        from meta_ads.state import StateStore
        st = StateStore(acc["ad_account_id"])
        try:
            plan = autopilot.run(rep["analysis"], acc, client, out, state=st)
        finally:
            st.close()
    except RuntimeError as e:          # otra ejecución en curso (bloqueo)
        print(f"ERROR: {e}", file=sys.stderr)
        return 5
    except (ValueError, RulesError, MetaAPIError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print(autopilot.render_markdown(plan))
    print(f"Dashboard: {rep['paths']['html']}")
    print(f"Propuestas pendientes de aprobación: {plan.get('pending_approvals', 0)} (metaads approvals)")
    print("Modo:", "EJECUCIÓN REAL" if plan["executed"] else "SIMULACIÓN (añade --execute para aplicar las acciones AUTO)")
    # Códigos de salida para cron/supervisor: 0 ok · 3 errores parciales · 4 acciones bloqueadas por salvaguardas
    return {"errores_parciales": 3, "bloqueado": 4}.get(plan.get("status"), 0)


def cmd_approvals(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, prog="metaads approvals", description=(
        "Bandeja de aprobaciones del autopiloto. Aprobar REGISTRA la decisión (quién y cuándo); el cambio de "
        "presupuesto lo aplica la persona en Ads Manager. Activa además el enfriamiento de 48 h."))
    ap.add_argument("action", nargs="?", default="list", choices=["list", "approve", "reject", "postpone", "history"])
    ap.add_argument("id", nargs="?")
    ap.add_argument("--by", help="Quién decide (obligatorio para aprobar/rechazar)")
    ap.add_argument("--note", default="")
    ap.add_argument("--account", help="config/account.json")
    a = ap.parse_args(argv)
    from meta_ads import config
    from meta_ads.state import StateStore
    try:
        acc = config.load_account(a.account)
        st = StateStore(acc.get("ad_account_id") or "sin_cuenta")
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    try:
        if a.action == "list":
            rows = st.proposals("pending")
            if not rows:
                print("No hay propuestas pendientes.")
            for p in rows:
                pl = p["payload"]
                print(f"[{p['id']}] {p['day']} · {p['type']} · {p['object_name']}\n    {pl.get('proposal') or pl.get('why')}"
                      f"\n    Motivo: {pl.get('reason', '')}")
        elif a.action == "history":
            for r in st.history(50):
                print(f"{r['day']} · {r['type']} · {r['object_name']} · {r['result']}")
        else:
            if not a.id or not a.by:
                print("ERROR: indica el ID de la propuesta y --by «nombre»", file=sys.stderr)
                return 2
            decision = {"approve": "approved", "reject": "rejected", "postpone": "postponed"}[a.action]
            r = st.decide_proposal(a.id, decision, a.by, a.note)
            print(f"Propuesta {r['id']} → {r['status']} por {r['decided_by']} ({r['decided_at']}).")
            if decision == "approved":
                print("Aplica ahora el cambio en Ads Manager. El autopiloto no propondrá otra subida en 48 h.")
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    finally:
        st.close()
    return 0


def cmd_offer(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, prog="metaads offer", description="Auditoría de oferta con la metodología Hormozi")
    ap.add_argument("offer", help="JSON con la oferta (ver templates/oferta-hormozi.json)")
    a = ap.parse_args(argv)
    from meta_ads.config import load_json
    from meta_ads.hormozi import hooks, offer_audit
    try:
        offer = load_json(a.offer, "oferta")
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    res = offer_audit(offer)
    res["hooks"] = hooks(offer, 12)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _apply_client(argv: list[str]) -> list[str]:
    """--client NOMBRE (en cualquier posición) → rutas aisladas de ese cliente para todo el comando."""
    if "--client" not in argv and not any(a.startswith("--client=") for a in argv):
        return argv
    import os
    out, name, i = [], None, 0
    while i < len(argv):
        a = argv[i]
        if a == "--client" and i + 1 < len(argv):
            name, i = argv[i + 1], i + 2
            continue
        if a.startswith("--client="):
            name, i = a.split("=", 1)[1], i + 1
            continue
        out.append(a)
        i += 1
    from meta_ads import config as _cfg
    env = _cfg.client_env(str(name))
    if not Path(env["META_ADS_ACCOUNT"]).exists():
        raise SystemExit(f"No existe config/clients/{name}.json (copia config/account.example.json). "
                         f"Clientes: {', '.join(_cfg.list_clients()) or 'ninguno'}")
    os.environ.update(env)
    import importlib
    importlib.reload(_cfg)
    return out


def _spend_by_ad(path: str | None, ev: str) -> dict[str, float]:
    from meta_ads.reporting import read_rows
    out: dict[str, float] = {}
    for r in read_rows(path, ev) or []:
        k = str(r.get("ad_id") or r.get("id") or "")
        try:
            out[k] = out.get(k, 0.0) + float(r.get("spend") or 0)
        except (TypeError, ValueError):
            continue
    return out


def cmd_leads(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, prog="metaads leads", description=(
        "Leads de formularios instantáneos. forms: lista formularios de una página · fetch: descarga leads (PII "
        "solo en data/leads/, fuera de git) y calcula calidad por anuncio con el CRM · capi: envía las etapas del "
        "CRM (cualificado/cita/venta) a la Conversions API hasheadas; dry-run salvo --execute."))
    ap.add_argument("action", choices=["forms", "fetch", "capi"])
    ap.add_argument("--page", help="page_id (forms)")
    ap.add_argument("--form", action="append", help="form_id (fetch; repetible). Por defecto account.lead_form_ids")
    ap.add_argument("--days", type=int, default=30, help="fetch: leads de los últimos N días")
    ap.add_argument("--leads", help="capi/fetch: archivo de leads ya descargado (data/leads/*.json)")
    ap.add_argument("--statuses", help="Export del CRM por lead (lead_id/email/teléfono + estado)")
    ap.add_argument("--spend", help="fetch: insights del periodo (JSON/CSV) para coste por lead cualificado")
    ap.add_argument("--dataset", help="capi: id del dataset/píxel (por defecto account.pixel_id)")
    ap.add_argument("--crm-name", default="CRM")
    ap.add_argument("--test-code", help="capi: test_event_code de Events Manager (prueba sin afectar datos)")
    ap.add_argument("--execute", action="store_true", help="capi: enviar de verdad (pide confirmación)")
    a = ap.parse_args(argv)
    import datetime as _dt
    import time
    from meta_ads import config
    from meta_ads import leads as L
    from meta_ads.api_client import MetaAdsClient, MetaAPIError
    try:
        acc = config.load_account()
        if a.action == "forms":
            page = a.page or acc.get("page_id")
            if not page:
                raise ValueError("Indica --page o page_id en la config de cuenta")
            for f in MetaAdsClient(dry_run=False).leadgen_forms(str(page)):
                print(f"{f.get('id')}\t{f.get('status')}\tleads={f.get('leads_count', '?')}\t{f.get('name')}")
            return 0
        if a.leads:
            raw = config.load_json(a.leads, "archivo de leads")
        else:
            forms = a.form or [str(x) for x in acc.get("lead_form_ids") or []]
            if not forms:
                raise ValueError("Indica --form (o lead_form_ids en la config de cuenta)")
            if not 1 <= a.days <= 90:
                raise ValueError("--days debe estar entre 1 y 90 (Meta conserva los leads 90 días)")
            client = MetaAdsClient(dry_run=False)
            since = int(time.time()) - a.days * 86400
            raw = [lead | {"form_id": lead.get("form_id") or f} for f in forms for lead in client.leads(f, since)]
            config.LEADS_DIR.mkdir(parents=True, exist_ok=True)
            out = config.LEADS_DIR / f"{_dt.date.today()}_leads.json"
            out.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            try:
                out.chmod(0o600)                  # contiene datos personales
            except OSError:
                pass
            print(f"Leads guardados (con datos personales, fuera de git): {out}")
        leads = L.normalize_leads(raw if isinstance(raw, list) else [], str(acc.get("phone_country_code", "34")))
        if a.statuses:
            leads = L.merge_statuses(leads, L.load_lead_statuses(Path(a.statuses).read_text(encoding="utf-8-sig")))
        if a.action == "fetch":
            q = L.quality_by_ad(leads, _spend_by_ad(a.spend, acc.get("conversion_event") or "lead") if a.spend else None)
            print(f"\n{len(leads)} leads · {sum(r['qualified'] for r in q)} cualificados · "
                  f"{sum(r['sales'] for r in q)} ventas")
            print(f"{'anuncio':28} {'leads':>6} {'basura':>7} {'cualif.':>7} {'ventas':>6} {'CPL':>8} {'€/cualif.':>10}")
            for r in q[:40]:
                print(f"{(r['ad_name'] or r['ad_id'])[:28]:28} {r['leads']:6} {r['junk_rate']:7.0%} "
                      f"{r['qualified']:7} {r['sales']:6} {r['cpl'] if r['cpl'] is not None else '—':>8} "
                      f"{r['cost_per_qualified'] if r['cost_per_qualified'] is not None else '—':>10}")
            if a.statuses:
                crm_out = config.LEADS_DIR / f"{_dt.date.today()}_crm_por_anuncio.json"
                crm_out.parent.mkdir(parents=True, exist_ok=True)
                crm_out.write_text(json.dumps(L.to_crm_rows(leads), ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"\nCalidad por anuncio (sin datos personales) para informes/autopiloto: --crm {crm_out}")
            return 0
        # capi
        if not a.statuses:
            raise ValueError("capi necesita --statuses (export del CRM con el estado de cada lead)")
        dataset = a.dataset or acc.get("pixel_id")
        if not dataset:
            raise ValueError("Indica --dataset o pixel_id en la config de cuenta")
        pack = L.build_capi_events(leads, a.crm_name, acc.get("capi_event_names"), acc.get("currency", "EUR"))
        print(f"Eventos preparados: {pack['count']} {pack['by_event']} · omitidos: {pack['skipped']}")
        if not pack["events"]:
            return 0
        client = MetaAdsClient(dry_run=not a.execute)
        res = client.send_conversions(str(dataset), pack["events"], a.test_code)
        print(("ENVIADO" if a.execute else "DRY-RUN (no se envió nada; añade --execute)") +
              f": {res['events_received']} eventos en {res['batches']} lote(s) al dataset {dataset}" +
              (f" · modo prueba {a.test_code}" if a.test_code else ""))
        for m in res["messages"][:10]:
            print("  Meta:", m)
        return 0
    except (ValueError, MetaAPIError, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


def cmd_ecommerce(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, prog="metaads ecommerce", description=(
        "Crecimiento ecommerce. economics: margen real por pedido y ROAS de equilibrio · offers: qué oferta deja más · "
        "scale: plan de escalado rápido y rentable · store: verdad de la tienda y productos desde el export de "
        "pedidos · calendar: fechas comerciales y preparación · creatives: anuncios de producto desde una ficha · lift: prueba de "
        "incrementalidad del escalado (sin archivo: diseño con --spend; con pedidos: lectura)"))
    ap.add_argument("action", choices=["economics", "offers", "scale", "store", "calendar", "creatives", "lift"])
    ap.add_argument("file", nargs="?", help="creatives: ficha de producto (JSON) · store: export de pedidos")
    ap.add_argument("--account", help="Config de cuenta con la sección ecommerce (por defecto la de la cuenta)")
    ap.add_argument("--roas", type=float, help="ROAS actual de Meta (offers/scale)")
    ap.add_argument("--spend", type=float, help="scale: gasto diario actual · store: gasto Meta del periodo")
    ap.add_argument("--meta-revenue", type=float, help="store: ingresos que atribuye Meta en el periodo")
    ap.add_argument("--goal-month", type=float, help="scale: objetivo de facturación mensual")
    ap.add_argument("--mode", choices=["growth", "profit"], default="growth", help="scale: volumen con margen o beneficio máximo")
    ap.add_argument("--elasticity", type=float, help="scale: elasticidad medida (informe → métricas avanzadas)")
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--days", type=int, default=120, help="calendar: días hacia delante")
    ap.add_argument("--country", help="calendar: país (ES, MX…)")
    ap.add_argument("--angles", help="creatives: ángulos separados por comas (por defecto los que tengan datos)")
    ap.add_argument("--per", type=int, default=2, help="creatives: hooks por ángulo")
    ap.add_argument("--link", help="creatives: URL de destino")
    ap.add_argument("--spend-file", help="lift: gasto diario de Meta (CSV con desglose por día o JSON de insights)")
    ap.add_argument("--baseline", help="lift: ventana base AAAA-MM-DD:AAAA-MM-DD")
    ap.add_argument("--test", help="lift: ventana de prueba AAAA-MM-DD:AAAA-MM-DD")
    ap.add_argument("--increase", type=float, default=0.3, help="lift (diseño): subida del gasto, 0.3 = +30 %%")
    ap.add_argument("--json", action="store_true", help="Salida JSON completa")
    a = ap.parse_args(argv)
    from meta_ads import config
    from meta_ads import ecommerce as E
    from meta_ads.ecom_creative import creatives_for_product

    def show(obj: object) -> None:
        print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))

    try:
        acc = config.load_account(a.account)
        e = acc.get("ecommerce") if isinstance(acc.get("ecommerce"), dict) else None
        need_e = a.action in ("economics", "offers", "scale")
        if need_e and not e:
            raise ValueError("Falta la sección 'ecommerce' en la config de cuenta (ver config/account.example.json)")
        if a.action == "economics":
            ue = E.unit_economics(e)
            if a.json:
                show(ue)
                return 0
            for w in ue["waterfall"]:
                print(f"{w['concept']:40} {w['value']:>10.2f}")
            print(f"\nROAS de equilibrio {ue.get('breakeven_roas')} · ROAS objetivo {ue.get('target_roas')} · CPA máximo "
                  f"{ue.get('breakeven_cpa')} · CPA objetivo {ue.get('target_cpa')} · ROAS 1.er pedido con LTV "
                  f"{ue.get('ltv_breakeven_roas_first_order')}")
            for x in ue["warnings"] + ue["assumptions"]:
                print("·", x)
            return 0
        if a.action == "offers":
            of = E.offer_lab(e, a.roas)
            if a.json:
                show(of)
                return 0
            print(f"{'Oferta':34} {'Pedido':>8} {'Contrib.':>9} {'ROAS eq.':>9} {'Pedidos extra':>14}")
            for o in of["offers"]:
                extra = "—" if o["extra_orders_needed"] is None else f"{o['extra_orders_needed']:+.0%}"
                print(f"{o['offer'][:34]:34} {o['aov']:8.2f} {o['contribution']:9.2f} {o['breakeven_roas'] or 0:9.2f} {extra:>14}")
            print("\n" + of["recommendation"])
            if "max_discount_at_current_roas" in of:
                print(f"Descuento máximo con ROAS {a.roas}: {of['max_discount_at_current_roas']:.1%} ({of['max_discount_note']})")
            return 0
        if a.action == "scale":
            if not (a.spend and a.roas):
                raise ValueError("scale necesita --spend (gasto diario actual) y --roas (ROAS actual de Meta)")
            ue = E.unit_economics(e)
            goal = a.goal_month or e.get("monthly_revenue_goal")
            sp = E.scale_plan(a.spend, a.roas, ue["contribution_margin_pct"], float(goal) / 30.4 if goal else None,
                              a.elasticity, mode=a.mode)
            if a.json:
                show(sp)
                return 0
            print(f"Veredicto: {sp['verdict']} · objetivo {sp.get('target_daily_spend', '—')}/día · óptimo de beneficio "
                  f"{sp['optimal']['daily_spend']}/día · techo {sp['ceiling']['daily_spend']}/día")
            for st in sp.get("schedule", []):
                print(f"  día {st['day']:>3}: {st['daily_spend']:>9.2f}/día · ROAS esperado {st['expected_roas']} · {st['move']}")
            for x in sp["warnings"] + sp.get("rules", []) + sp["assumptions"]:
                print("·", x)
            return 0
        if a.action == "store":
            if not a.file:
                raise ValueError("store necesita el export de pedidos: metaads ecommerce store pedidos.csv")
            orders = E.load_orders(Path(a.file).read_text(encoding="utf-8-sig"))
            ue = E.unit_economics(e) if e else None
            sm = E.store_metrics(orders, a.since, a.until, a.spend, a.meta_revenue, None, ue,
                                 (e or {}).get("other_channels_share"))
            pr = E.products(orders, a.since, a.until, (e or {}).get("sku_cogs"))
            if a.json:
                show({"store": sm, "products": pr})
                return 0
            print(f"{sm['period']['since']} → {sm['period']['until']} · {sm['orders']} pedidos · ingresos netos "
                  f"{sm['net_revenue']:.2f} · pedido medio {sm['aov']} · clientes nuevos {sm['new_customers']}"
                  + (f" · MER {sm['mer']} · nc-CAC {sm['nc_cac']} · beneficio tras publicidad "
                     f"{sm.get('contribution_after_ads', '—')}" if sm.get("mer") else ""))
            for i in sm["insights"]:
                print(f"  [{ {'critical': 'CRÍTICO', 'warning': 'AVISO', 'good': 'BIEN'}.get(i['level'], i['level'])}] {i['text']}")
            print(f"\n{'Producto':28} {'Rol':18} {'Ingresos':>10} {'%':>6} {'Recompra':>9}  Qué hacer")
            for p in pr["products"][:15]:
                rr = "—" if p["entry_repeat_rate"] is None else f"{p['entry_repeat_rate']:.0%}"
                print(f"{p['product'][:28]:28} {p['role'][:18]:18} {p['revenue']:10.2f} {p['revenue_share']:6.1%} "
                      f"{rr:>9}  {p['action']}")
            return 0
        if a.action == "lift":
            country = a.country or str(acc.get("country") or "ES")
            if not a.file:
                if not a.spend:
                    raise ValueError("lift sin pedidos = diseño de la prueba: indica --spend (gasto diario actual)")
                d = E.lift_test_design(a.spend, a.increase, country=country)
                if a.json:
                    show(d)
                    return 0
                print(f"Base {d['baseline']['since']} → {d['baseline']['until']} a {d['baseline']['daily_spend']:.2f}/día · "
                      f"Prueba {d['test']['since']} → {d['test']['until']} a {d['test']['daily_spend']:.2f}/día "
                      f"(gasto extra {d['test']['extra_spend_total']:.2f})")
                print("APROBACIÓN: " + d["approval_required"])
                for x in d["warnings"] + d["rules"]:
                    print("·", x)
                return 0
            if not (a.spend_file and a.baseline and a.test):
                raise ValueError("lift con pedidos necesita --spend-file, --baseline y --test (AAAA-MM-DD:AAAA-MM-DD)")
            orders = E.load_orders(Path(a.file).read_text(encoding="utf-8-sig"))
            spend = E.load_daily_spend(Path(a.spend_file).read_text(encoding="utf-8-sig"))
            res = E.lift_read(orders, spend, tuple(a.baseline.split(":", 1)), tuple(a.test.split(":", 1)),
                              E.unit_economics(e) if e else None, country)
            if a.json:
                show(res)
                return 0
            print(f"{res['verdict']} · ROAS incremental {res['incremental_roas']} (IC95 {res['ci95'][0]}–{res['ci95'][1]}) · "
                  f"equilibrio {res['breakeven_roas'] or '—'}")
            print(f"Base: {res['baseline']['daily_revenue']:.2f} ventas/día con {res['baseline']['daily_spend']:.2f} gasto/día · "
                  f"Prueba: {res['test']['daily_revenue']:.2f} con {res['test']['daily_spend']:.2f}")
            print(res["reading"])
            for x in res["warnings"]:
                print("AVISO:", x)
            return 0
        if a.action == "calendar":
            cal = E.promo_calendar(None, a.days, a.country or str(acc.get("country") or "ES"))
            if a.json:
                show(cal)
                return 0
            for c in cal:
                print(f"\n{c['date']} · {c['event']} · faltan {c['days_left']} días")
                for t in c["tasks"]:
                    print(f"   {'ATRASADO ' if t['overdue'] else ''}{t['date']}: {t['task']}")
            return 0
        # creatives
        if not a.file:
            raise ValueError("creatives necesita la ficha del producto: metaads ecommerce creatives producto.json")
        product = config.load_json(a.file, "ficha de producto")
        angles = [x.strip().upper() for x in a.angles.split(",")] if a.angles else None
        cs = creatives_for_product(product, angles, max(1, min(a.per, 5)), a.link or product.get("link") or "https://")
        show(cs)
        return 0
    except (ValueError, OSError) as ex:
        print(f"ERROR: {ex}", file=sys.stderr)
        return 2


def cmd_clients(_: list[str]) -> int:
    from meta_ads import config
    names = config.list_clients()
    if not names:
        print("Sin clientes. Crea config/clients/<nombre>.json (copia de config/account.example.json) y usa "
              "--client <nombre> en cualquier comando.")
        return 0
    for n in names:
        try:
            acc = config.load_json(config.CLIENTS_DIR / f"{n}.json", "cliente")
            probs = config.check_account(acc)
        except ValueError as e:
            acc, probs = {}, [str(e)]
        ap = (acc.get("autopilot") or {}) if isinstance(acc, dict) else {}
        print(f"{n:20} {acc.get('ad_account_id', '—'):22} {acc.get('currency', '—'):4} "
              f"autopiloto={'ON' if ap.get('enabled') else 'off'}  {'OK' if not probs else 'ERROR: ' + '; '.join(probs)}")
    return 0


def _library_store(m: dict):
    """Biblioteca de piezas ganadoras: vive en el estado de la cuenta (por cliente si se usa --client)."""
    from meta_ads.config import load_account
    from meta_ads.state import StateStore
    st = (m.get("settings") or {}) if isinstance(m, dict) else {}
    acc = str(st.get("account_id") or load_account().get("account_id") or "act_0")
    product = str((m.get("product") or {}).get("name") or st.get("product") or "general").strip().lower()
    return StateStore(acc), product


def cmd_modular(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, prog="metaads modular", description=(
        "Fábrica de creatividades por piezas (gancho × desarrollo × CTA). build: matriz y plan de grabación · "
        "plan: presupuesto por fases · specs: campaña de TEST de una fase EN PAUSA · analyze: ganadores por pieza "
        "desde insights reales · challengers: retadores contra el control (campaña EN PAUSA con el control dentro)"))
    ap.add_argument("action", choices=["build", "plan", "specs", "analyze", "challengers"])
    ap.add_argument("file", help="build/plan/specs: matriz (templates/matriz-modular.json) · analyze: insights JSON/CSV")
    ap.add_argument("--phase", type=int, choices=[1, 2, 3], default=1, help="specs: fase a generar")
    ap.add_argument("--hooks", help="specs fase 2/3: ganchos ganadores (H03,H17…)")
    ap.add_argument("--bodies", help="specs fase 3: desarrollos ganadores (M2…)")
    ap.add_argument("--cpm", type=float, help="CPM real de la cuenta")
    ap.add_argument("--ctr", type=float, help="CTR de enlace real de la cuenta (%%)")
    ap.add_argument("--target-cpa", type=float, help="CPA objetivo (fase 3)")
    ap.add_argument("--event", default="purchase", help="analyze: evento de conversión")
    ap.add_argument("--out", help="specs/challengers: carpeta donde guardar el spec")
    ap.add_argument("--control", help="challengers/analyze: código del anuncio de control (H03_M2_C1_V1)")
    ap.add_argument("--max", type=int, default=7, help="challengers: número de retadores")
    ap.add_argument("--matrix", help="analyze: matriz usada (para guardar el texto de las piezas ganadoras)")
    ap.add_argument("--save", action="store_true", help="analyze: guardar las piezas ganadoras en la biblioteca")
    ap.add_argument("--library", action="store_true", help="build/specs: sembrar la matriz con ganchos de la biblioteca")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    from meta_ads import modular as M
    from meta_ads.config import load_json

    def show(o: object) -> None:
        print(json.dumps(o, ensure_ascii=False, indent=2, default=str))

    try:
        if a.action == "analyze":
            from meta_ads.csv_import import load_rows_any
            from meta_ads.metrics import aggregate, normalize
            raw = load_rows_any(Path(a.file).read_text(encoding="utf-8-sig"), a.event)
            rows = [normalize(r, a.event, level="ad") for r in raw]
            rep = M.module_report([r.metrics() for r in aggregate(rows)], control_code=a.control)
            if rep is None:
                raise ValueError("Ningún anuncio usa la nomenclatura de piezas (…_H07_M2_C1_V1)")
            if a.save:
                if not a.matrix:
                    raise ValueError("--save necesita --matrix (la matriz usada) para guardar el texto de cada pieza")
                mx = load_json(a.matrix, "matriz")
                store, product = _library_store(mx)
                n = M.save_library(store, product, M.library_entries(rep, M.build_matrix(mx)),
                                   __import__("datetime").date.today().isoformat())
                store.close()
                rep["library_saved"] = n
            if a.json:
                show(rep)
                return 0
            for dim, d in rep["dimensions"].items():
                print(f"\n{dim.upper()} · {d['metric']} · mejores: {', '.join(d['top']) or '—'}")
                for r in d["rows"][:12]:
                    rate = "—" if r["rate_pct"] is None else f"{r['rate_pct']:.2f} %"
                    print(f"  {r['id']:5} {r['verdict']:20} {rate:>9}  impr {r['impressions']:>8}  gasto {r['spend']:>9.2f}")
            vc = rep.get("versus_control")
            if vc and vc.get("found"):
                print(f"\nCONTROL {vc['control']} · CPA {vc['control_cpa']} · {vc['control_conversions']:.0f} conversiones")
                for r in vc["rows"]:
                    print(f"  {r['code']:16} {r['verdict']:20} CPA {r['cpa'] if r['cpa'] is not None else '—':>8}  "
                          f"conv {r['conversions']:>5.0f}  gasto {r['spend']:>9.2f}")
            elif vc:
                print("\n" + vc["note"])
            if "library_saved" in rep:
                print(f"\nBiblioteca: {rep['library_saved']} pieza(s) ganadora(s) guardadas")
            print("\nSiguiente paso:")
            for s in rep["next_steps"]:
                print("  ▸", s)
            return 0
        m = load_json(a.file, "matriz")
        st = m.setdefault("settings", {}) if isinstance(m, dict) else {}
        if a.library:
            store, product = _library_store(m)
            m["library"] = M.library_hooks(store, product) + list(m.get("library") or [])
            store.close()
            if not m["library"]:
                print("Biblioteca vacía para este producto: guarda ganadores con analyze --save", file=sys.stderr)
        matrix = M.build_matrix(m)
        if a.action == "challengers":
            if not a.control:
                raise ValueError("challengers necesita --control (código del anuncio ganador actual, p. ej. H03_M2_C1_V1)")
            ch = M.challenger_plan(matrix, a.control, a.hooks.split(",") if a.hooks else None,
                                   max_challengers=max(1, min(a.max, 21)))
            spec = M.challenger_spec(m, matrix, a.control, ch, a.target_cpa)
            if a.json:
                show({"challengers": ch, "spec": spec})
                return 0
            print(f"Control {a.control} contra {len(ch)} retadores (cambia UNA cosa cada uno):")
            for o in ch:
                print(f"  {o['code']:16} {o['change']}")
            print(f"Tope de gasto de la prueba: {spec['campaign']['spend_cap']} · {spec['meta']['approved_budget_daily']:.2f}/día")
            if a.out:
                out = Path(a.out)
                out.mkdir(parents=True, exist_ok=True)
                f = out / f"{spec['campaign']['name']}.json"
                f.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"Spec guardado (todo EN PAUSA): {f}")
            return 0
        cpa = a.target_cpa or st.get("target_cpa")
        plan = M.phase_plan(len(matrix["hooks"]), len(matrix["bodies"]), len(matrix["ctas"]), cpa,
                            a.cpm or st.get("cpm"), a.ctr or st.get("ctr_pct"), st)
        if a.action == "build":
            if a.json:
                show({"matrix": matrix, "plan": plan})
                return 0
            print(f"{len(matrix['hooks'])} ganchos × {len(matrix['bodies'])} desarrollos × {len(matrix['ctas'])} CTAs "
                  f"= {matrix['combinations']} anuncios posibles")
            for h in matrix["hooks"]:
                print(f"  {h['id']} [{h['angle']}] {h['text']}")
            for b in matrix["bodies"]:
                print(f"  {b['id']} [{b['type']}] {b['outline']}")
            for c in matrix["ctas"]:
                print(f"  {c['id']} [{c['button']}] {c['text']}")
            print("\nPlan de grabación:")
            for s in matrix["recording_plan"]:
                print("  ·", s)
            for w in matrix["warnings"]:
                print("AVISO:", w)
            return 0
        if a.action == "plan":
            if a.json:
                show(plan)
                return 0
            for p in plan["phases"]:
                print(f"Fase {p['phase']} · {p['name']}: {p['combo']} → {p['ads']} anuncios en {p['adsets']} conjunto(s) · "
                      f"{p['days']} días · {p['budget']:.2f} ({p['daily_budget']:.2f}/día) · {p['metric']} · {p['sample']}")
            print(f"Total por fases: {plan['total_budget']:.2f} · {plan['tested_ads']} anuncios probados de "
                  f"{plan['full_grid_ads']} posibles")
            if plan.get("savings_note"):
                print(plan["savings_note"])
            for x in plan["rules"] + plan["assumptions"]:
                print("·", x)
            return 0
        winners = {"hooks": a.hooks.split(",") if a.hooks else [], "bodies": a.bodies.split(",") if a.bodies else []}
        spec = M.phase_spec(m, matrix, a.phase, plan, winners)
        if a.out:
            out = Path(a.out)
            out.mkdir(parents=True, exist_ok=True)
            f = out / f"{spec['campaign']['name']}.json"
            f.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Spec guardado (todo EN PAUSA): {f}\nSiguiente: monta y sube los vídeos (video_file_url) y valida "
                  f"con: python3 scripts/metaads.py validate {f}")
        else:
            show(spec)
        return 0
    except (ValueError, OSError) as ex:
        print(f"ERROR: {ex}", file=sys.stderr)
        return 2


def cmd_preflight(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False, prog="metaads preflight", description=(
        "Comprobaciones antes de gastar: spec auditado, economía positiva, píxel vivo con el evento de optimización, "
        "URLs https que responden rápido y UTMs. Solo lectura."))
    ap.add_argument("spec")
    ap.add_argument("--account", help="config/account.json (por defecto el de la cuenta activa si existe)")
    ap.add_argument("--no-http", action="store_true", help="No abrir las URLs (sin red)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    from meta_ads import preflight as P
    from meta_ads.config import load_json
    try:
        spec = load_json(a.spec, "spec")
        account = load_json(a.account, "account") if a.account else _default_account()
    except ValueError as ex:
        print(f"ERROR: {ex}", file=sys.stderr)
        return 2
    res = P.run(spec, account, _read_client(), http=not a.no_http)
    print(json.dumps(res, ensure_ascii=False, indent=2) if a.json else P.render(res))
    return 1 if res["status"] == "BLOQUEADO" else 0


def _default_account() -> dict | None:
    from meta_ads.config import load_account
    return load_account() or None


def _read_client():
    """Cliente de SOLO LECTURA si hay token; None si no (las comprobaciones de píxel quedan como aviso manual)."""
    from meta_ads.api_client import MetaAdsClient, MetaAPIError
    try:
        c = MetaAdsClient(dry_run=True)
    except MetaAPIError:
        return None
    return c if c.token else None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        argv = _apply_client(argv)
    except (SystemExit, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 2
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "doctor":
        return cmd_doctor(rest)
    if cmd == "clients":
        return cmd_clients(rest)
    if cmd == "ecommerce":
        return cmd_ecommerce(rest)
    if cmd == "modular":
        return cmd_modular(rest)
    if cmd == "preflight":
        return cmd_preflight(rest)
    if cmd == "leads":
        return cmd_leads(rest)
    if cmd == "serve":
        return cmd_serve(rest)
    if cmd == "plan":
        return cmd_plan(rest)
    if cmd == "autopilot":
        return cmd_autopilot(rest)
    if cmd == "offer":
        return cmd_offer(rest)
    if cmd == "approvals":
        return cmd_approvals(rest)
    if cmd in ("report", "demo"):
        import command_center
        return command_center.main(rest + (["--demo"] if cmd == "demo" else []))
    if cmd == "fetch":
        import fetch_insights
        return fetch_insights.main(rest)
    if cmd == "validate":
        import validate_campaign_spec
        return validate_campaign_spec.main(rest)
    if cmd == "create":
        import create_from_spec
        return create_from_spec.main(rest)
    if cmd == "sample":
        import make_sample_data
        make_sample_data.main()
        return 0
    print(f"Comando desconocido: {cmd}\n{__doc__}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
