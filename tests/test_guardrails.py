"""Garantías del método: comprobaciones antes de gastar (preflight), límite de pérdida (spend_cap), control y
retadores, biblioteca de ganadores y prueba de incrementalidad del escalado."""
import copy
import datetime as dt
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from common import ROOT
from fake_graph import FakeGraph
from meta_ads import ecommerce as E
from meta_ads import modular as M
from meta_ads import preflight as P
from meta_ads.api_client import MetaAdsClient
from meta_ads.creator import build_campaign_payload
from meta_ads.state import StateStore
from meta_ads.validation import validate_spec

MATRIX = json.loads((ROOT / "templates" / "matriz-modular.json").read_text(encoding="utf-8"))
NOW = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.timezone.utc)


def matrix(**kw):
    m = copy.deepcopy(MATRIX)
    m["settings"].update(account_id="act_1", page_id="111", pixel_id="222", link="https://tienda.test/p",
                         target_cpa=25)
    m.update(kw)
    return m


def phase1_spec():
    m = matrix()
    mx = M.build_matrix(m)
    plan = M.phase_plan(len(mx["hooks"]), len(mx["bodies"]), len(mx["ctas"]), 25, None, None, m["settings"])
    return M.phase_spec(m, mx, 1, plan, today=dt.date(2026, 12, 20))


def ok_fetch(url):
    return {"status": 200, "final_url": url, "seconds": 0.8}


class PreflightTests(unittest.TestCase):
    def client(self, g):
        return MetaAdsClient(access_token="TEST_TOKEN", dry_run=True, base_url=g.url, sleep=lambda s: None,
                             api_version="v24.0")

    def test_live_pixel_and_fast_url_pass(self):
        with FakeGraph() as g:
            g.pixels["222"]["info"]["last_fired_time"] = "2026-12-20T09:00:00+0000"
            res = P.run(phase1_spec(), {}, self.client(g), fetcher=ok_fetch, now=NOW)
        levels = {c["check"]: c["level"] for c in res["checks"]}
        self.assertEqual(levels["Píxel"], "OK")
        self.assertEqual(levels["Evento Purchase"], "OK")
        self.assertEqual(levels["URL https://tienda.test/p"], "OK")
        self.assertNotEqual(res["status"], "BLOQUEADO")

    def test_dead_pixel_missing_event_and_broken_url_block(self):
        with FakeGraph() as g:
            g.pixels["222"]["info"]["last_fired_time"] = "2026-12-10T09:00:00+0000"      # > 48 h
            g.pixels["222"]["events"].pop("Purchase")
            res = P.run(phase1_spec(), {}, self.client(g), now=NOW,
                        fetcher=lambda u: {"status": 404, "final_url": u, "seconds": 0.3})
        blocked = {c["check"] for c in res["checks"] if c["level"] == "BLOQUEA"}
        self.assertEqual(res["status"], "BLOQUEADO")
        self.assertTrue({"Píxel", "Evento Purchase", "URL https://tienda.test/p"} <= blocked)
        self.assertIn("No crees", P.render(res))

    def test_without_token_pixel_is_manual_warning_and_slow_url(self):
        res = P.run(phase1_spec(), {}, None, now=NOW, fetcher=lambda u: {"status": 200, "final_url": u, "seconds": 4.2})
        lv = {c["check"]: c["level"] for c in res["checks"]}
        self.assertEqual(lv["Píxel"], "AVISO")
        self.assertEqual(lv["URL https://tienda.test/p"], "AVISO")
        self.assertEqual(res["status"], "AVISOS")

    def test_redirect_to_http_and_losing_economics_block(self):
        acc = {"ecommerce": {"aov": 20, "cogs_pct": 0.9, "shipping_cost": 6}}
        res = P.run(phase1_spec(), acc, None, now=NOW,
                    fetcher=lambda u: {"status": 200, "final_url": "http://tienda.test/p", "seconds": 0.5})
        blocked = {c["check"] for c in res["checks"] if c["level"] == "BLOQUEA"}
        self.assertIn("Economía del pedido", blocked)
        self.assertIn("URL https://tienda.test/p", blocked)

    def test_placeholder_pixel_blocks_and_no_http_mode(self):
        spec = phase1_spec()
        spec["pixel_id"] = ""
        for a in spec["adsets"]:
            a["promoted_object"]["pixel_id"] = "000000"
        res = P.run(spec, {}, None, http=False)
        lv = {c["check"]: c["level"] for c in res["checks"]}
        self.assertEqual(lv["Píxel"], "BLOQUEA")
        self.assertEqual(lv["URL https://tienda.test/p"], "AVISO")

    def test_cli_exit_code(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.json"
            spec = phase1_spec()
            for a in spec["adsets"]:
                a["promoted_object"]["pixel_id"] = "0"
            f.write_text(json.dumps(spec), encoding="utf-8")
            r = subprocess.run([sys.executable, str(ROOT / "scripts" / "metaads.py"), "preflight", str(f), "--no-http"],
                               capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": d})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("PREFLIGHT: BLOQUEADO", r.stdout)

    def test_create_with_preflight_blocks_before_any_request(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.json"
            spec = phase1_spec()
            for a in spec["adsets"]:
                a["promoted_object"]["pixel_id"] = "0"
            f.write_text(json.dumps(spec), encoding="utf-8")
            r = subprocess.run([sys.executable, str(ROOT / "scripts" / "metaads.py"), "create", str(f), "--preflight",
                                "--out", d], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": d})
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("PREFLIGHT: BLOQUEADO", r.stdout)
            self.assertEqual(list(Path(d).glob("created_*.json")), [])


class StopLossTests(unittest.TestCase):
    def test_phase_spec_has_spend_cap_in_minor_units(self):
        spec = phase1_spec()
        cap = spec["campaign"]["spend_cap"]
        self.assertGreater(cap, 0)
        self.assertEqual(build_campaign_payload(spec)["spend_cap"], cap * 100)
        self.assertEqual(validate_spec(spec).errors, [])

    def test_bad_or_tiny_spend_cap(self):
        spec = phase1_spec()
        spec["campaign"]["spend_cap"] = -5
        self.assertTrue(any("spend_cap" in e for e in validate_spec(spec).errors))
        spec["campaign"]["spend_cap"] = 1
        self.assertTrue(any("spend_cap" in w for w in validate_spec(spec).warnings))


def challenge_items(control_conv=20, better=None, worse=None, impr=40000, spend=500.0):
    """Control y retadores con conversiones fijas: `better`/`worse` = códigos con 3× / 0,2× las del control."""
    rows = [{"name": "AD_H03_M2_C1_V1_CTRL1", "spend": spend, "impressions": impr, "conversions": control_conv,
             "conversion_value": control_conv * 60}]
    for cd in ["H03_M2_C1_V2", "H05_M2_C1_V1", "H03_M2_C2_V1", "H04_M2_C1_V1"]:
        conv = control_conv * (3 if cd == better else 0.2 if cd == worse else 1)
        rows.append({"name": f"AD_{cd}", "spend": spend, "impressions": impr, "conversions": conv,
                     "conversion_value": conv * 60})
    return rows


class ChallengerTests(unittest.TestCase):
    def setUp(self):
        self.m = matrix()
        self.mx = M.build_matrix(self.m)

    def test_plan_changes_one_thing_and_covers_types(self):
        ch = M.challenger_plan(self.mx, "H03_M2_C1_V1", ["H05", "H07"], max_challengers=8)
        self.assertEqual(ch[0]["code"], "H03_M2_C1_V2")                    # regrabar el gancho ganador
        self.assertIn("REGRABAR", ch[0]["brief"])
        for o in ch:
            diffs = sum([o["hook"] != "H03", o["body"] != "M2", o["cta"] != "C1", o["version"] != 1])
            self.assertEqual(diffs, 1, o)
        kinds = {o["change"].split(" ")[0] for o in ch}
        self.assertTrue({"Mismo", "Gancho", "Control"} <= kinds)
        self.assertEqual(len({o["code"] for o in ch}), len(ch))
        self.assertNotIn("H03_M2_C1_V1", {o["code"] for o in ch})

    def test_spec_includes_control_in_every_adset_paused_with_cap(self):
        ch = M.challenger_plan(self.mx, "H03_M2_C1_V1", ["H05"], max_challengers=10)
        spec = M.challenger_spec(self.m, self.mx, "H03_M2_C1_V1", ch, 25, today=dt.date(2026, 12, 20))
        rep = validate_spec(spec)
        self.assertEqual(rep.errors, [])
        for a in spec["adsets"]:
            names = [x["name"] for x in spec["ads"] if x["adset_key"] == a["key"]]
            self.assertTrue(any(n.startswith("AD_H03_M2_C1_V1_CTRL") for n in names))
            self.assertLessEqual(len(names), M.MAX_ADS_PER_ADSET)
        self.assertTrue(all(x["status"] == "PAUSED" for x in spec["ads"] + spec["adsets"] + [spec["campaign"]]))
        n_ads = len(spec["ads"])
        self.assertEqual(spec["campaign"]["spend_cap"], n_ads * M.CHALLENGE_CONVERSIONS * 25)
        self.assertIn("F4", spec["campaign"]["name"])

    def test_errors(self):
        with self.assertRaises(M.ModularError):
            M.challenger_plan(self.mx, "basura")
        with self.assertRaises(M.ModularError):
            M.challenger_plan(self.mx, "H03_M9_C1_V1")
        ch = M.challenger_plan(self.mx, "H03_M2_C1_V1")
        m = matrix()
        m["settings"].pop("target_cpa")
        with self.assertRaises(M.ModularError):
            M.challenger_spec(m, self.mx, "H03_M2_C1_V1", ch)

    def test_versus_control_verdicts(self):
        vc = M.versus_control(challenge_items(better="H05_M2_C1_V1", worse="H04_M2_C1_V1"), "H03_M2_C1_V1")
        v = {r["code"]: r["verdict"] for r in vc["rows"]}
        self.assertEqual(v["H05_M2_C1_V1"], "BATE AL CONTROL")
        self.assertEqual(v["H04_M2_C1_V1"], "PEOR QUE EL CONTROL")
        self.assertEqual(v["H03_M2_C1_V2"], "No concluyente")
        self.assertEqual(vc["new_control"], "H05_M2_C1_V1")

    def test_versus_control_small_sample_and_missing(self):
        vc = M.versus_control(challenge_items(control_conv=3, better="H05_M2_C1_V1"), "H03_M2_C1_V1")
        self.assertIsNone(vc["new_control"])
        self.assertTrue(all(r["verdict"] in ("Datos insuficientes", "No concluyente") for r in vc["rows"]))
        self.assertFalse(M.versus_control(challenge_items(), "H09_M1_C1_V1")["found"])

    def test_module_report_autodetects_ctrl_and_proposes_new_control(self):
        rep = M.module_report(challenge_items(better="H05_M2_C1_V1"))
        self.assertEqual(rep["versus_control"]["control"], "H03_M2_C1_V1")
        self.assertTrue(any(s.startswith("PROPUESTA (requiere aprobación): H05_M2_C1_V1") for s in rep["next_steps"]))
        self.assertFalse(any(s.startswith(("Fase 2", "Fase 3")) for s in rep["next_steps"]))   # ya no aplica
        rep = M.module_report(challenge_items(worse="H04_M2_C1_V1"))
        self.assertTrue(any("Pausa los retadores" in s and "H04_M2_C1_V1" in s for s in rep["next_steps"]))


class LibraryTests(unittest.TestCase):
    def test_save_and_seed_next_matrix(self):
        m = matrix()
        mx = M.build_matrix(m)
        rnd = random.Random(3)
        its = []
        for h in range(1, 13):
            r = 0.45 if h in (2, 6, 9) else 0.25
            v = sum(rnd.random() < r for _ in range(3000))
            its.append({"name": f"VID_H{h:02d}_M1_C1_V1", "spend": 24.0, "impressions": 3000, "video_3s": v,
                        "thruplays": v * 0.3, "link_clicks": 36, "conversions": 1, "conversion_value": 60})
        rep = M.module_report(its)
        entries = M.library_entries(rep, mx)
        hooks = {e["id"] for e in entries if e["dim"] == "hook"}
        self.assertEqual(hooks, {"H02", "H06", "H09"})
        self.assertTrue(all(e["text"] for e in entries if e["dim"] == "hook"))
        with tempfile.TemporaryDirectory() as d:
            st = StateStore("act_1", Path(d) / "s.db")
            self.assertEqual(M.save_library(st, "soporte", entries, "2026-12-20"), len(entries))
            M.save_library(st, "soporte", entries, "2026-12-21")                 # repetido: no duplica ganchos
            lib = M.library_hooks(st, "soporte")
            self.assertEqual(len(lib), 3)
            self.assertEqual(M.library_hooks(st, "otro"), [])
            st.close()
        m2 = matrix(hooks=[], library=lib)
        mx2 = M.build_matrix(m2)
        self.assertEqual([h["origin"] for h in mx2["hooks"][:3]], ["biblioteca"] * 3)
        self.assertEqual({h["text"] for h in mx2["hooks"][:3]}, {e["text"] for e in lib})


def orders_for(days, daily_rev, n_per_day=4, seed=5):
    rnd = random.Random(seed)
    out = []
    for i, d in enumerate(days):
        target = daily_rev(d)
        for k in range(n_per_day):
            out.append({"order_id": f"{i}-{k}", "date": d, "customer": f"c{i}{k}", "total": round(
                target / n_per_day * rnd.uniform(0.9, 1.1), 2), "refunded": 0.0, "lines": []})
    return out


class LiftTests(unittest.TestCase):
    base = [dt.date(2026, 3, 2) + dt.timedelta(days=i) for i in range(14)]
    test = [dt.date(2026, 3, 16) + dt.timedelta(days=i) for i in range(7)]
    econ = {"breakeven_roas": 2.0, "contribution_margin_pct": 0.5}

    def read(self, extra_rev):
        orders = orders_for(self.base + self.test, lambda d: 1000 + (extra_rev if d in self.test else 0))
        spend = {d: 200.0 for d in self.base} | {d: 260.0 for d in self.test}
        return E.lift_read(orders, spend, ("2026-03-02", "2026-03-15"), ("2026-03-16", "2026-03-22"), self.econ)

    def test_profitable_scale(self):
        r = self.read(240)                                    # 60 €/día extra → 240 €/día extra = iROAS 4
        self.assertEqual(r["verdict"], "ESCALAR")
        self.assertAlmostEqual(r["incremental_roas"], 4.0, delta=0.5)
        self.assertGreater(r["incremental_profit_day"], 0)

    def test_unprofitable_and_inconclusive(self):
        self.assertEqual(self.read(0)["verdict"], "NO RENTABLE")
        self.assertEqual(self.read(120)["verdict"], "NO CONCLUYENTE")

    def test_errors_and_calendar_warning(self):
        orders = orders_for(self.base + self.test, lambda d: 1000)
        flat = {d: 200.0 for d in self.base + self.test}
        with self.assertRaises(E.EcomError):
            E.lift_read(orders, flat, ("2026-03-02", "2026-03-15"), ("2026-03-16", "2026-03-22"))
        with self.assertRaises(E.EcomError):
            E.lift_read(orders, flat, ("2026-03-02", "2026-03-17"), ("2026-03-16", "2026-03-22"))
        d = E.lift_test_design(200, 0.3, start=dt.date(2026, 11, 24))
        self.assertEqual(d["test"]["daily_spend"], 260.0)
        self.assertTrue(any("Black Friday" in w for w in d["warnings"]))
        self.assertIn("aprobación", d["approval_required"])
        with self.assertRaises(E.EcomError):
            E.lift_test_design(200, 3)
        xmas = E.lift_test_design(200, 0.3, start=dt.date(2026, 12, 22))
        self.assertTrue(any(w.startswith("La prueba coincide con «Navidad y Reyes") for w in xmas["warnings"]))
        self.assertFalse(E.lift_test_design(200, 0.3, start=dt.date(2026, 3, 2))["warnings"])

    def test_daily_spend_loaders(self):
        csv_text = "Día;Importe gastado (EUR)\n2026-03-02;100,50\n2026-03-02;99,50\n03/03/2026;210\n"
        s = E.load_daily_spend(csv_text)
        self.assertEqual(s[dt.date(2026, 3, 2)], 200.0)
        self.assertEqual(s[dt.date(2026, 3, 3)], 210.0)
        js = json.dumps({"data": [{"date_start": "2026-03-02", "spend": "50"}, {"date_start": "2026-03-02", "spend": "25"}]})
        self.assertEqual(E.load_daily_spend(js)[dt.date(2026, 3, 2)], 75.0)
        with self.assertRaises(E.EcomError):
            E.load_daily_spend("a,b\n1,2\n")


class JarvisToolsTests(unittest.TestCase):
    def tools(self, **kw):
        sys.path.insert(0, str(ROOT))
        from integration.jarvis_adapter import MetaAdsTools
        acc = {"ad_account_id": "act_9", "currency": "EUR", "page_id": "111", "pixel_id": "222", "country": "ES",
               "kpi": {"type": "CPA", "target_cpa": 18}}
        return MetaAdsTools(account=acc, client_factory=lambda **k: MetaAdsClient(access_token="", dry_run=True), **kw)

    def test_schemas_and_challengers(self):
        t = self.tools()
        names = {s["name"] for s in t.schemas()}
        self.assertTrue({"meta_ads_preflight", "meta_ads_incrementality"} <= names)
        r = t.call("meta_ads_creative_matrix", {"matrix": copy.deepcopy(MATRIX), "control": "H03_M2_C1_V1",
                                                "winning_hooks": ["H05"]})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["spec"]["account_id"], "act_9")
        self.assertTrue(any("_CTRL" in a["name"] for a in r["spec"]["ads"]))
        self.assertEqual(r["challengers"][0]["code"], "H03_M2_C1_V2")
        self.assertFalse(r["validation"]["errors"])

    def test_preflight_tool_without_token(self):
        spec = phase1_spec()
        spec["account_id"] = "act_9"
        r = self.tools().call("meta_ads_preflight", {"spec": spec, "check_urls": False})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["status"], "AVISOS", r["checks"])
        spec["account_id"] = "act_666"                                       # otra cuenta → bloqueado
        self.assertEqual(self.tools().call("meta_ads_preflight", {"spec": spec, "check_urls": False})["status"],
                         "BLOQUEADO")
        self.assertFalse(self.tools().call("meta_ads_preflight", {})["ok"])

    def test_incrementality_design_and_read(self):
        t = self.tools()
        d = t.call("meta_ads_incrementality", {"current_daily_spend": 100})
        self.assertTrue(d["ok"], d)
        self.assertEqual(d["design"]["test"]["daily_spend"], 130.0)
        self.assertFalse(t.call("meta_ads_incrementality", {})["ok"])
        lt = LiftTests
        orders = [{"id": o["order_id"], "created_at": str(o["date"]), "total": o["total"]}
                  for o in orders_for(lt.base + lt.test, lambda d: 1000 + (240 if d in lt.test else 0))]
        spend = [{"date": str(d), "spend": 200 if d in lt.base else 260} for d in lt.base + lt.test]
        r = t.call("meta_ads_incrementality", {"orders": orders, "daily_spend": spend,
                                               "baseline": {"since": "2026-03-02", "until": "2026-03-15"},
                                               "test": {"since": "2026-03-16", "until": "2026-03-22"}})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["result"]["verdict"], "SIN EQUILIBRIO")          # cuenta sin sección ecommerce
        self.assertAlmostEqual(r["result"]["incremental_roas"], 4.0, delta=0.5)


if __name__ == "__main__":
    unittest.main()
