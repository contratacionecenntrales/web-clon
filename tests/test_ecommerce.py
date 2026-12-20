"""Ecommerce: economía del pedido, export de pedidos, verdad de la tienda, productos, ofertas, escalado, calendario,
creatividades de producto, plan con catálogo (DPA), creación en PAUSED, freno del autopiloto e informe."""
import copy
import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from common import ROOT
from fake_graph import FakeGraph
from meta_ads import autopilot
from meta_ads import ecommerce as E
from meta_ads.analysis import analyze
from meta_ads.api_client import MetaAdsClient
from meta_ads.config import check_account
from meta_ads.creator import create_from_spec
from meta_ads.ecom_creative import angles_available, catalog_creative, creatives_for_product
from meta_ads.planner import PlanError, plan
from meta_ads.rules import load_rules
from meta_ads.validation import validate_spec

SAMPLE = ROOT / "data" / "sample"
ECOM = {"aov": 62, "prices_include_vat": True, "vat_rate": 0.21, "cogs_pct": 0.30, "shipping_charged": 1.5,
        "shipping_cost": 4.9, "payment_fee_pct": 0.019, "payment_fee_fixed": 0.25, "fulfilment_cost": 1.8,
        "return_rate": 0.05, "return_cost": 6, "repeat_orders_12m": 1.35, "profit_share_target": 0.35}
PRODUCT = json.loads((ROOT / "templates" / "producto-ecommerce.json").read_text(encoding="utf-8"))
TODAY = dt.date(2026, 11, 29)


class UnitEconomicsTests(unittest.TestCase):
    def test_waterfall_and_breakeven(self):
        ue = E.unit_economics(ECOM)
        net = 62 / 1.21
        product_net = net - 1.5 / 1.21
        cogs = product_net * 0.30
        fees = 62 * 0.019 + 0.25
        returns = 0.05 * (net - cogs * 0.8 + 6)          # 80 % del producto devuelto vuelve a stock
        contribution = net - cogs - 4.9 - fees - 1.8 - returns
        self.assertAlmostEqual(ue["contribution"], round(contribution, 2), places=2)
        self.assertAlmostEqual(ue["breakeven_roas"], round(62 / contribution, 2), places=2)
        self.assertGreater(ue["target_roas"], ue["breakeven_roas"])
        self.assertLess(ue["target_cpa"], ue["breakeven_cpa"])
        self.assertLess(ue["ltv_breakeven_roas_first_order"], ue["breakeven_roas"])   # recompra → acepta menos ROAS
        self.assertAlmostEqual(sum(w["value"] for w in ue["waterfall"][:-1]), ue["waterfall"][-1]["value"], places=1)

    def test_losing_order_and_bad_input(self):
        ue = E.unit_economics(dict(ECOM, cogs_pct=0.95))
        self.assertLessEqual(ue["contribution"], 0)
        self.assertIsNone(ue["breakeven_roas"])
        self.assertTrue(ue["warnings"])
        with self.assertRaises(E.EcomError):
            E.unit_economics({"aov": 50})                         # sin coste de producto
        self.assertTrue(E.check_ecommerce({"aov": -1, "cogs_pct": 0.3}))
        self.assertTrue(E.check_ecommerce({"aov": 50, "cogs_pct": 0.3, "inventado": 1}))
        self.assertEqual(E.check_ecommerce(ECOM), [])

    def test_account_validation(self):
        self.assertEqual(check_account({"ecommerce": ECOM, "country": "ES"}), [])
        probs = check_account({"ecommerce": {"aov": "x"}, "country": "spain"})
        self.assertTrue(any(p.startswith("ecommerce:") for p in probs))
        self.assertTrue(any("country" in p for p in probs))
        self.assertEqual(check_account(json.loads((ROOT / "config" / "account.example.json").read_text())), [])


SHOPIFY = """Name,Email,Financial Status,Paid at,Fulfillment Status,Currency,Subtotal,Shipping,Taxes,Total,Discount Amount,Lineitem quantity,Lineitem name,Lineitem price,Lineitem sku,Cancelled at,Refunded Amount,Created at
#1001,ana@ejemplo.com,paid,2026-10-02 10:00:00 +0200,fulfilled,EUR,98.00,0.00,17.01,98.00,0.00,1,Soporte lumbar Pro,49.00,LUM-01,,0.00,2026-10-02 10:00:00 +0200
#1001,,,,,,,,,,,1,Funda de repuesto,49.00,LUM-06,,,2026-10-02 10:00:00 +0200
#1002,BEA@ejemplo.com,paid,2026-10-05 12:00:00 +0200,fulfilled,EUR,49.00,4.90,9.35,53.90,0.00,1,Soporte lumbar Pro,49.00,LUM-01,,0.00,2026-10-05 12:00:00 +0200
#1003,ana@ejemplo.com,refunded,2026-10-09 09:00:00 +0200,fulfilled,EUR,30.00,0.00,5.21,30.00,0.00,1,Cojín,30.00,LUM-02,,30.00,2026-10-09 09:00:00 +0200
#1004,carla@ejemplo.com,pending,2026-10-10 09:00:00 +0200,,EUR,30.00,0.00,5.21,30.00,0.00,1,Cojín,30.00,LUM-02,,0.00,2026-10-10 09:00:00 +0200
#1005,dani@ejemplo.com,paid,2026-10-11 09:00:00 +0200,,EUR,30.00,0.00,5.21,30.00,0.00,1,Cojín,30.00,LUM-02,2026-10-11 10:00:00 +0200,0.00,2026-10-11 09:00:00 +0200
"""


class OrdersTests(unittest.TestCase):
    def test_shopify_multirow_and_status(self):
        orders = E.load_orders(SHOPIFY)
        ids = {o["order_id"] for o in orders}
        self.assertEqual(ids, {"#1001", "#1002", "#1003"})          # pendiente y cancelado fuera
        o1 = next(o for o in orders if o["order_id"] == "#1001")
        self.assertEqual(len(o1["lines"]), 2)
        self.assertAlmostEqual(o1["total"], 98.0)
        a = next(o for o in orders if o["order_id"] == "#1003")
        self.assertEqual(a["customer"], o1["customer"])              # mismo cliente (hash del email)
        self.assertNotIn("@", a["customer"])                         # sin PII
        b = next(o for o in orders if o["order_id"] == "#1002")
        self.assertEqual(b["customer"], E._cust("bea@ejemplo.com", ""))   # email normalizado

    def test_generic_csv_spanish_dates_and_json(self):
        csv = "pedido;fecha;email;total;producto\nA1;03/10/2026;x@ejemplo.com;1.234,50;Silla\nA2;04/10/2026;y@ejemplo.com;20,00;Cojín\n"
        orders = E.load_orders(csv)
        self.assertEqual(len(orders), 2)
        self.assertEqual(orders[0]["date"], dt.date(2026, 10, 3))
        self.assertAlmostEqual(orders[0]["total"], 1234.5)
        js = json.dumps([{"id": 1, "created_at": "2026-10-01T10:00:00Z", "total_price": "40.00", "email": "z@e.com",
                          "line_items": [{"title": "Cojín", "quantity": 2, "price": "20.00", "sku": "C"}]}])
        jo = E.load_orders(js)
        self.assertEqual(jo[0]["lines"][0]["qty"], 2)
        with self.assertRaises(ValueError):
            E.load_orders("hola,adios\n1,2\n")

    def test_sample_store_truth(self):
        orders = E.load_orders((SAMPLE / "orders_sample.csv").read_text(encoding="utf-8-sig"))
        ue = E.unit_economics(ECOM)
        sm = E.store_metrics(orders, "2026-10-01", "2026-10-31", 6000, 15000, None, ue, 0.3)
        self.assertGreater(sm["orders"], 100)
        self.assertAlmostEqual(sm["mer"], round(sm["net_revenue"] / 6000, 2))
        self.assertLessEqual(sm["new_customers"], sm["orders"])
        self.assertTrue(sm["profitable"])
        sm2 = E.store_metrics(orders, "2026-10-01", "2026-10-31", 40000, 80000, None, ue)
        self.assertFalse(sm2["profitable"])
        self.assertGreater(sm2["meta_attribution_share"], 1)
        self.assertTrue(any(i["level"] == "critical" for i in sm2["insights"]))

    def test_product_roles(self):
        orders = E.load_orders((SAMPLE / "orders_sample.csv").read_text(encoding="utf-8-sig"))
        acc = json.loads((SAMPLE / "account_ecommerce_sample.json").read_text())
        pr = E.products(orders, "2026-09-01", "2026-11-30", acc["ecommerce"]["sku_cogs"])
        roles = {p["product"]: p["role"] for p in pr["products"]}
        self.assertEqual(roles["Soporte lumbar Pro"], "HÉROE")
        self.assertIn("PUERTA DE ENTRADA", roles.values())
        self.assertAlmostEqual(sum(p["revenue_share"] for p in pr["products"]), 1, places=2)


class OfferAndScaleTests(unittest.TestCase):
    def test_discount_keeps_product_cost(self):
        lab = E.offer_lab(ECOM, 2.6)
        by = {o["offer"]: o for o in lab["offers"]}
        base, d20 = by["Sin oferta (precio completo)"], by["Descuento 20 %"]
        self.assertLess(d20["contribution"], base["contribution"] * 0.8)    # cae más que el precio
        self.assertGreater(d20["extra_orders_needed"], 0.25)
        self.assertGreater(lab["max_discount_at_current_roas"], 0)
        self.assertLess(lab["max_discount_at_current_roas"], 0.2)
        self.assertIn("Pack", lab["recommendation"])

    def test_scale_modes_and_verdicts(self):
        m = E.unit_economics(ECOM)["contribution_margin_pct"]
        g = E.scale_plan(200, 3.2, m, 4000)
        self.assertEqual(g["verdict"], "ESCALAR")
        self.assertGreater(g["ceiling"]["daily_spend"], g["optimal"]["daily_spend"])
        self.assertTrue(all(s["expected_roas"] >= round(g["breakeven_roas"] * 1.15, 2) - 0.01 for s in g["schedule"]))
        steps = [s["daily_spend"] for s in g["schedule"]]
        # vertical +20 % y, cada dos escalones, horizontal (duplicar ganadores): nunca más de +50 % en un paso
        self.assertTrue(all(b <= a * 1.5 + 0.01 for a, b in zip([200] + steps, steps)))
        p = E.scale_plan(200, 3.2, m, 4000, mode="profit")
        self.assertLessEqual(p["target_daily_spend"], g["target_daily_spend"])
        self.assertEqual(E.scale_plan(200, 2.0, m)["verdict"], "NO ESCALAR")
        self.assertEqual(E.scale_plan(900, 2.7, m)["verdict"], "REDUCIR")
        self.assertTrue(any("supuesta" in a for a in g["assumptions"]))
        measured = E.scale_plan(200, 3.2, m, 4000, elasticity=0.5)
        self.assertLess(measured["ceiling"]["daily_spend"], g["ceiling"]["daily_spend"])

    def test_calendar(self):
        cal = E.promo_calendar(dt.date(2026, 10, 20), 60, "ES")
        names = [c["event"] for c in cal]
        self.assertIn("Black Friday", names)
        bf = next(c for c in cal if c["event"] == "Black Friday")
        self.assertEqual(bf["date"], "2026-11-27")
        self.assertTrue(any(t["overdue"] for t in bf["tasks"]))          # la tarea de −45 días ya pasó
        mx = [c["event"] for c in E.promo_calendar(dt.date(2026, 4, 20), 60, "MX")]
        self.assertTrue(any("Hot Sale" in n for n in mx))
        self.assertIn("Día de las Madres", mx)


class CreativeTests(unittest.TestCase):
    def test_angles_need_real_data(self):
        self.assertNotIn("ESCASEZ", angles_available(PRODUCT))            # scarcity vacío
        bare = {"name": "Taza", "benefit": "café caliente más tiempo"}
        self.assertEqual(angles_available(bare), ["DEMO", "UNBOXING"])
        cs = creatives_for_product(PRODUCT, ["RESENAS", "ESCASEZ"], 2, "https://ejemplo.com/p")
        self.assertTrue(cs and all(c["angle"] == "RESENAS" for c in cs))
        self.assertTrue(all(len(c["headline"]) <= 40 and c["cta"] == "SHOP_NOW" for c in cs))
        with self.assertRaises(ValueError):
            creatives_for_product({"name": "x"}, None, 1, "https://e.com")

    def test_policy_filter(self):
        risky = dict(PRODUCT, audience="¿Tienes dolor de espalda? Tú, que sufres ciática")
        cs = creatives_for_product(risky, ["PROBLEMA_SOLUCION"], 3, "https://ejemplo.com/p")
        self.assertFalse(any("Tienes dolor" in c["hook"] for c in cs))

    def test_catalog_placeholders_only_in_catalog(self):
        cr = catalog_creative(PRODUCT, "https://ejemplo.com")
        self.assertEqual(cr["format"], "CATALOG")
        self.assertIn("{{product.name}}", cr["headline"])


def ecom_brief(**kw):
    b = json.loads((ROOT / "templates" / "brief-ecommerce.json").read_text(encoding="utf-8"))
    b.update(page_id="111", pixel_id="222", account_id="act_1",
             catalog={"catalog_id": "333", "product_set_id": "444"})
    b.update(kw)
    return b


class PlanAndCreateTests(unittest.TestCase):
    def test_plan_scale_test_rtg_valid(self):
        p = plan(ecom_brief(), TODAY)
        stages = [c["stage"] for c in p["campaigns"]]
        self.assertEqual(stages, ["SCALE", "TEST", "RTG"])
        self.assertAlmostEqual(sum(c["daily_budget"] for c in p["campaigns"]), 400, delta=1)
        self.assertEqual(p["economics"]["business_type"], "ecommerce")
        ue = p["economics"]["unit_economics"]
        self.assertAlmostEqual(p["economics"]["target_roas"], ue["target_roas"], places=2)
        for s in p["specs"]:
            rep = validate_spec(s, {})
            self.assertFalse(rep.errors, (s["campaign"]["name"], rep.errors))
        rtg = p["specs"][-1]
        self.assertEqual(rtg["campaign"]["promoted_object"]["product_catalog_id"], "333")
        ad_set = rtg["adsets"][0]
        self.assertEqual(ad_set["promoted_object"]["product_set_id"], "444")
        self.assertEqual(ad_set["status"], "PAUSED")

    def test_plan_without_history_or_catalog(self):
        p = plan(ecom_brief(has_history=False, catalog=None), TODAY)
        self.assertNotIn("RTG", [c["stage"] for c in p["campaigns"]])
        with self.assertRaises(PlanError):
            plan(ecom_brief(ecommerce=dict(ECOM, cogs_pct=0.9)), TODAY)

    def test_catalog_validation_errors(self):
        rtg = copy.deepcopy(plan(ecom_brief(), TODAY)["specs"][-1])
        rtg["campaign"]["promoted_object"]["product_catalog_id"] = "999"
        self.assertTrue(validate_spec(rtg, {}).errors)
        other = copy.deepcopy(plan(ecom_brief(), TODAY)["specs"][0])
        other["creatives"][0]["headline"] = "{{product.name}}"
        self.assertTrue(any("product." in e for e in validate_spec(other, {}).errors))

    def test_catalog_creation_paused(self):
        rtg = plan(ecom_brief(), TODAY)["specs"][-1]
        with FakeGraph() as g:
            cl = MetaAdsClient(access_token="TEST_TOKEN", base_url=g.url, sleep=lambda s: None, dry_run=False,
                               api_version="v25.0")
            res = create_from_spec(rtg, {}, cl)
            self.assertIsNone(res["error"], res["error"])
            self.assertTrue(all(p["params"].get("status", "PAUSED") == "PAUSED" for p in g.posts))
            cr = next(p for p in g.posts if p["path"].endswith("adcreatives"))
            story = json.loads(cr["params"]["object_story_spec"])
            self.assertIn("template_data", story)
            self.assertEqual(str(cr["params"]["product_set_id"]), "444")
            camp = next(p for p in g.posts if p["path"].endswith("campaigns"))
            self.assertEqual(json.loads(camp["params"]["promoted_object"])["product_catalog_id"], "333")


def sales_rows():
    def r(i, spend, purchases, value, adset="s0"):
        return {"ad_id": f"a{i}", "ad_name": f"VID_DEMO_H{i}", "adset_id": adset, "adset_name": "SCALE_ES_BROAD",
                "campaign_id": "c1", "campaign_name": "SALES_SCALE_ES_X", "spend": str(spend),
                "impressions": "60000", "reach": "30000", "inline_link_clicks": "1500",
                "actions": [{"action_type": "purchase", "value": str(purchases)}],
                "action_values": [{"action_type": "purchase", "value": str(value)}],
                "effective_status": "ACTIVE", "date_start": "2026-11-22", "date_stop": "2026-11-28"}
    return [r(0, 1400, 110, 7000), r(1, 300, 2, 100, "s1"), r(2, 300, 20, 1200, "s1")]


ACC = {"ad_account_id": "act_1", "currency": "EUR", "conversion_event": "purchase", "country": "ES",
       "ecommerce": ECOM, "autopilot": {"enabled": True, "auto_pause": True}}


class AutopilotStoreGateTests(unittest.TestCase):
    def actions(self, growth):
        a = analyze(sales_rows(), None, ACC, load_rules())
        self.assertEqual(str(a["kpi_target"].get("type")).upper(), "ROAS")         # KPI ROAS desde la economía
        a["growth"] = growth
        return [x for x in autopilot.plan_actions(a, ACC, TODAY)["actions"] if x["type"] == "SCALE"]

    def test_scale_proposed_when_store_ok(self):
        sc = self.actions({"store": {"profitable": True, "meta_attribution_share": 0.7}})
        self.assertTrue(sc)
        self.assertTrue(all(x["mode"] == "PROPUESTA" for x in sc))

    def test_scale_blocked_when_store_loses_or_attribution_impossible(self):
        for store in ({"profitable": False, "mer": 1.4}, {"profitable": True, "meta_attribution_share": 1.3}):
            sc = self.actions({"store": store})
            self.assertTrue(sc)
            self.assertTrue(all(x["mode"] == "OMITIDA" for x in sc), store)

    def test_scale_warning_when_plan_says_reduce(self):
        sc = self.actions({"store": {}, "scale": {"verdict": "REDUCIR"}})
        self.assertTrue(all(x["mode"] == "PROPUESTA" and "REDUCIR" in x["why"] for x in sc))


class ReportAndCliTests(unittest.TestCase):
    def test_demo_ecommerce_report(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, str(ROOT / "scripts" / "metaads.py"), "demo", "--ecommerce",
                                "--out", d], capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            html = "".join(p.read_text(encoding="utf-8") for p in Path(d).glob("*.html"))
            self.assertIn('id="ecommerce"', html)
            self.assertIn("ROAS de equilibrio", html)
            self.assertNotIn("@ejemplo.com", html)                        # sin emails en el informe
            self.assertIn("Ecommerce", r.stdout)

    def test_cli_ecommerce(self):
        acc = str(SAMPLE / "account_ecommerce_sample.json")
        run = lambda *a: subprocess.run([sys.executable, str(ROOT / "scripts" / "metaads.py"), "ecommerce", *a,  # noqa: E731
                                         "--account", acc], capture_output=True, text=True, timeout=120)
        r = run("economics", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreater(json.loads(r.stdout)["breakeven_roas"], 1)
        r = run("scale", "--spend", "200", "--roas", "3.2", "--json")
        self.assertEqual(json.loads(r.stdout)["verdict"], "ESCALAR")
        self.assertEqual(run("scale").returncode, 2)                     # faltan --spend/--roas
        r = run("store", str(SAMPLE / "orders_sample.csv"), "--since", "2026-10-01", "--until", "2026-10-31")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("HÉROE", r.stdout)
        r = run("creatives", str(ROOT / "templates" / "producto-ecommerce.json"))
        self.assertGreater(len(json.loads(r.stdout)), 4)
        self.assertEqual(run("offers", "--roas", "2.6").returncode, 0)
        self.assertEqual(run("calendar").returncode, 0)


if __name__ == "__main__":
    unittest.main()
