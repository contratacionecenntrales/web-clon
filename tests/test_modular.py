"""Fábrica de creatividades por piezas: nombres, matriz, plan por fases, specs EN PAUSA, análisis por pieza
(ganadores y perdedores sin sesgo de muestra), informe, CLI y herramienta Jarvis."""
import copy
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from common import ROOT
from meta_ads import modular as M
from meta_ads.validation import validate_spec

MATRIX = json.loads((ROOT / "templates" / "matriz-modular.json").read_text(encoding="utf-8"))
SAMPLE = ROOT / "data" / "sample" / "insights_modular.json"


def matrix(**kw):
    m = copy.deepcopy(MATRIX)
    m["settings"].update(account_id="act_1", page_id="111", pixel_id="222")
    m.update(kw)
    return m


def items(rates: dict[int, float], base: float = 0.25, impr: int = 3000, seed: int = 1, body: int = 1):
    rnd = random.Random(seed)
    out = []
    for h in range(1, 21):
        r = rates.get(h, base)
        v = sum(rnd.random() < r for _ in range(impr))
        out.append({"name": f"VID_H{h:02d}_M{body}_C1_V1", "spend": 24.0, "impressions": impr, "video_3s": v,
                    "thruplays": v * 0.3, "link_clicks": 36, "conversions": 1, "conversion_value": 60})
    return out


class NamingTests(unittest.TestCase):
    def test_code_roundtrip(self):
        self.assertEqual(M.code(7, 2, 1), "H07_M2_C1_V1")
        self.assertEqual(M.parse_code("AD_VID_H07_M2_C1_V3"),
                         {"hook": "H07", "body": "M2", "cta": "C1", "version": "V3"})
        self.assertEqual(M.parse_code("vid h7 m2 c1")["hook"], "H07")           # tolera espacios/minúsculas
        self.assertIsNone(M.parse_code("VID_DOLOR_H1_V1"))                       # nomenclatura antigua: no modular


class MatrixTests(unittest.TestCase):
    def test_build_from_product_and_manual(self):
        mx = M.build_matrix(matrix())
        self.assertEqual(mx["hooks"][0]["origin"], "manual")                    # los de la persona, primero
        self.assertEqual([h["id"] for h in mx["hooks"][:3]], ["H01", "H02", "H03"])
        self.assertTrue(all(len(h["text"]) <= M.MAX_HOOK_CHARS for h in mx["hooks"] if h["origin"] != "manual"))
        self.assertEqual(len({h["text"].lower() for h in mx["hooks"]}), len(mx["hooks"]))   # sin duplicados
        self.assertEqual([b["type"] for b in mx["bodies"]], ["DEMOSTRACION", "ROMPER_CREENCIA", "EDUCACION"])
        self.assertTrue(all(c["button"] == "SHOP_NOW" for c in mx["ctas"]))
        self.assertEqual(mx["combinations"], len(mx["hooks"]) * len(mx["bodies"]) * len(mx["ctas"]))
        self.assertTrue(any("no inventa" in w for w in mx["warnings"]))         # < 50 ganchos con datos reales
        self.assertFalse(any("ESCASEZ" == h["angle"] for h in mx["hooks"]))      # sin escasez real en la ficha

    def test_policy_filter_and_errors(self):
        mx = M.build_matrix(matrix(hooks=["¿Tienes sobrepeso? Pierde 10 kilos en 7 días", "Gancho limpio de prueba"]))
        texts = [h["text"] for h in mx["hooks"]]
        self.assertIn("Gancho limpio de prueba", texts)
        self.assertFalse(any("kilos" in t for t in texts))
        self.assertTrue(any("políticas" in w for w in mx["warnings"]))
        with self.assertRaises(M.ModularError):
            M.build_matrix({"hooks": ["uno solo"]})
        with self.assertRaises(M.ModularError):
            M.build_matrix(matrix(target_hooks=500))
        with self.assertRaises(M.ModularError):
            M.build_matrix({"product": {"name": "x"}})

    def test_only_manual_pieces(self):
        mx = M.build_matrix({"business_type": "leads", "hooks": ["Gancho uno largo", "Gancho dos largo",
                                                                  "Gancho tres largo"],
                             "bodies": ["Explico el método paso a paso"], "ctas": ["Reserva tu llamada"]})
        self.assertEqual(mx["combinations"], 3)
        self.assertEqual(mx["ctas"][0]["button"], "SIGN_UP")


class PlanAndSpecTests(unittest.TestCase):
    def test_phase_budgets(self):
        p = M.phase_plan(50, 3, 3, 20.0, cpm=10, ctr_pct=1.0)
        f1, f2, f3 = p["phases"]
        self.assertAlmostEqual(f1["budget"], 50 * 2000 * 10 / 1000)
        self.assertAlmostEqual(f2["budget"], 3 * 150 / 0.01 * 10 / 1000)
        self.assertAlmostEqual(f3["budget"], 3 * 15 * 20)
        self.assertEqual(p["full_grid_ads"], 450)
        self.assertLess(p["total_budget"], p["full_grid_cost"] / 10)
        self.assertEqual(f1["adsets"], 7)                                         # ≤ 8 anuncios por conjunto
        self.assertFalse(p["assumptions"])
        q = M.phase_plan(50, 3, 3, None)
        self.assertEqual(len(q["phases"]), 2)                                     # sin CPA no hay fase 3
        self.assertTrue(any("supuesto" in a for a in q["assumptions"]))

    def test_specs_paused_and_valid(self):
        m = matrix()
        mx = M.build_matrix(m)
        plan = M.phase_plan(len(mx["hooks"]), len(mx["bodies"]), len(mx["ctas"]), 16.8)
        for phase, w in ((1, None), (2, {"hooks": ["H03", "H9"]}), (3, {"hooks": ["H03", "H09"], "bodies": ["M2"]})):
            spec = M.phase_spec(m, mx, phase, plan, w)
            rep = validate_spec(spec, {})
            self.assertFalse(rep.errors, (phase, rep.errors))
            self.assertEqual(spec["campaign"]["status"], "PAUSED")
            self.assertTrue(all(x["status"] == "PAUSED" for x in spec["adsets"] + spec["ads"]))
            self.assertTrue(all(sum(1 for a in spec["ads"] if a["adset_key"] == s["key"]) <= M.MAX_ADS_PER_ADSET
                                for s in spec["adsets"]))
            self.assertLessEqual(sum(s["daily_budget"] for s in spec["adsets"]),
                                 plan["phases"][phase - 1]["daily_budget"] + 0.01)
            for ad in spec["ads"]:
                self.assertIsNotNone(M.parse_code(ad["name"]))                    # cada métrica, atribuible
        spec2 = M.phase_spec(m, mx, 2, plan, {"hooks": ["H03", "H09"]})
        self.assertEqual(len(spec2["ads"]), 2 * len(mx["bodies"]))
        with self.assertRaises(M.ModularError):
            M.phase_spec(m, mx, 2, plan, None)                                    # fase 2 sin ganadores
        with self.assertRaises(M.ModularError):
            M.phase_spec(m, mx, 2, plan, {"hooks": ["H99"]})


class AnalysisTests(unittest.TestCase):
    def test_detects_planted_winners_and_losers(self):
        rep = M.module_report(items({3: 0.40, 9: 0.38, 5: 0.14, 11: 0.15}))
        hook = {r["id"]: r["verdict"] for r in rep["dimensions"]["hook"]["rows"]}
        self.assertEqual({k for k, v in hook.items() if v == "GANADOR"}, {"H03", "H09"})
        self.assertEqual({k for k, v in hook.items() if v == "PERDEDOR"}, {"H05", "H11"})
        self.assertEqual(rep["dimensions"]["body"]["rows"][0]["verdict"], "Sin comparación")

    def test_no_false_positives_on_equal_hooks(self):
        fp = 0
        for seed in range(20):
            rep = M.module_report(items({}, seed=seed))
            fp += sum(r["verdict"] in ("GANADOR", "PERDEDOR") for r in rep["dimensions"]["hook"]["rows"])
        self.assertLessEqual(fp, 2)              # 20 cuentas × 20 ganchos iguales: Holm mantiene ~0 falsos

    def test_winners_with_more_sample_dont_make_average_losers(self):
        base = items({3: 0.40, 9: 0.38})
        extra = []
        for b in (2, 3):                          # fase 2: los ganadores acumulan mucha más muestra
            extra += [dict(r, name=r["name"].replace("_M1_", f"_M{b}_"), impressions=12000,
                           video_3s=r["video_3s"] * 4) for r in base if r["name"][4:7] in ("H03", "H09")]
        rep = M.module_report(base + extra)
        losers = [r["id"] for r in rep["dimensions"]["hook"]["rows"] if r["verdict"] == "PERDEDOR"]
        self.assertEqual(losers, [])

    def test_insufficient_and_control(self):
        few = items({}, impr=500)
        rep = M.module_report(few)
        self.assertTrue(all(r["verdict"] == "Datos insuficientes" for r in rep["dimensions"]["hook"]["rows"]))
        self.assertIn("muestra mínima", rep["next_steps"][0])
        self.assertIsNone(M.module_report([{"name": "VID_DOLOR_H1", "impressions": 10}]))
        rich = items({3: 0.4})
        rich[2].update(conversions=20, spend=300.0, conversion_value=1500)
        self.assertEqual(M.module_report(rich)["control"]["code"], "H03_M1_C1_V1")

    def test_sample_dataset(self):
        from meta_ads.csv_import import load_rows_any
        from meta_ads.metrics import aggregate, normalize
        raw = load_rows_any(SAMPLE.read_text(encoding="utf-8"), "purchase")
        rep = M.module_report([r.metrics() for r in aggregate([normalize(x, "purchase", level="ad") for x in raw])])
        d = rep["dimensions"]
        self.assertEqual(set(d["hook"]["top"]), {"H03", "H09", "H14", "H17"})
        self.assertEqual({r["id"] for r in d["hook"]["rows"] if r["verdict"] == "PERDEDOR"}, {"H05", "H11"})
        self.assertEqual(d["body"]["top"][0], "M2")


class IntegrationTests(unittest.TestCase):
    def cli(self, *a):
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "metaads.py"), *a], capture_output=True,
                              text=True, timeout=120)

    def test_cli(self):
        tpl = str(ROOT / "templates" / "matriz-modular.json")
        r = self.cli("modular", "plan", tpl, "--cpm", "9", "--ctr", "1.2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Fase 3", r.stdout)
        r = self.cli("modular", "build", tpl, "--json")
        self.assertGreater(len(json.loads(r.stdout)["matrix"]["hooks"]), 20)
        with tempfile.TemporaryDirectory() as d:
            r = self.cli("modular", "specs", tpl, "--phase", "1", "--out", d)
            self.assertEqual(r.returncode, 0, r.stderr)
            spec = json.loads(next(Path(d).glob("*.json")).read_text())
            self.assertEqual(spec["campaign"]["status"], "PAUSED")
        self.assertEqual(self.cli("modular", "specs", tpl, "--phase", "2").returncode, 2)
        r = self.cli("modular", "analyze", str(SAMPLE))
        self.assertIn("GANADOR", r.stdout)

    def test_report_panel(self):
        with tempfile.TemporaryDirectory() as d:
            r = self.cli("demo", "--modular", "--out", d)
            self.assertEqual(r.returncode, 0, r.stderr)
            html = "".join(p.read_text(encoding="utf-8") for p in Path(d).glob("*.html"))
            self.assertIn('id="modular"', html)
            self.assertIn("H03", html)
            self.assertIn("Piezas", r.stdout)

    def test_jarvis_tool(self):
        sys.path.insert(0, str(ROOT))
        from integration.jarvis_adapter import MetaAdsTools
        t = MetaAdsTools(account={"ad_account_id": "act_9", "currency": "EUR", "page_id": "111", "pixel_id": "222",
                                  "kpi": {"type": "CPA", "target_cpa": 18}})
        m = copy.deepcopy(MATRIX)
        m["settings"]["account_id"] = "act_666"                                  # el modelo no elige la cuenta
        r = t.call("meta_ads_creative_matrix", {"matrix": m, "phase": 1})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["spec"]["account_id"], "act_9")
        self.assertFalse(r["validation"]["errors"])
        self.assertEqual(len(r["plan"]["phases"]), 3)                             # CPA de la cuenta → fase 3
        self.assertFalse(t.call("meta_ads_creative_matrix", {"matrix": m, "phase": 2})["ok"])
        names = {s["name"] for s in t.schemas()}
        self.assertIn("meta_ads_creative_matrix", names)


if __name__ == "__main__":
    unittest.main()
