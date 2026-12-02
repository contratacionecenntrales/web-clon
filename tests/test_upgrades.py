"""Mejoras de la revisión por especialistas: memoria/idempotencia del autopiloto, enfriamientos, configuración
estricta, notificaciones, gramática y políticas de los copies, formulario y seguimiento de leads."""
import datetime as dt
import json
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from common import ROOT
from meta_ads import autopilot, notify
from meta_ads.analysis import analyze
from meta_ads.config import check_account
from meta_ads.hormozi import ad_copy, followup_scripts, form_spec, hooks, offer_names
from meta_ads.rules import load_rules
from meta_ads.state import StateStore
from meta_ads.validation import POLICY_PATTERNS
from test_leads_autopilot import ACC, FULL_OFFER, lead_rows

TODAY = dt.date(2026, 11, 29)


def analysis(rows=None, acc=None):
    return analyze(rows or lead_rows(), None, acc or ACC, load_rules())


class StrictConfigTests(unittest.TestCase):
    def test_string_false_does_not_enable(self):
        acc = dict(ACC, autopilot={"enabled": "false", "auto_pause": "false"})
        cfg = autopilot.settings(acc)
        self.assertFalse(cfg["enabled"])
        self.assertTrue(cfg["config_errors"])
        p = autopilot.plan_actions(analysis(acc=acc), acc, TODAY)
        self.assertFalse([a for a in p["actions"] if a["mode"] == "AUTO"])
        self.assertTrue(any("sin comillas" in g for g in p["gates"]))

    def test_check_account_reports_autopilot_errors(self):
        errs = check_account({"autopilot": {"enabled": "yes", "max_pauses_per_run": 999, "typo_key": 1},
                              "timezone": "Marte/Base"})
        self.assertTrue(any("enabled" in e for e in errs))
        self.assertTrue(any("max_pauses_per_run" in e for e in errs))
        self.assertTrue(any("desconocidas" in e for e in errs))
        self.assertTrue(any("timezone" in e for e in errs))
        self.assertEqual(check_account({"autopilot": ACC["autopilot"], "timezone": "Europe/Madrid"}), [])

    def test_account_timezone(self):
        d = autopilot.account_today({"timezone": "Pacific/Kiritimati"})
        self.assertIsInstance(d, dt.date)
        self.assertEqual(autopilot.account_today({"timezone": "No/Valida"}), dt.date.today())


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = StateStore("act_1", Path(self.tmp.name) / "s.db")

    def tearDown(self):
        self.st.close()
        self.tmp.cleanup()

    def test_proposals_dedup_decide_and_expire(self):
        a, created = self.st.add_proposal("2026-11-29", "SCALE", "s0", "SET", {"proposal": "x"})
        b, created2 = self.st.add_proposal("2026-11-30", "SCALE", "s0", "SET", {"proposal": "x"})
        self.assertTrue(created)
        self.assertFalse(created2)
        self.assertEqual(a, b)                                     # no se duplica mientras esté pendiente
        with self.assertRaises(ValueError):
            self.st.decide_proposal(a, "approved", "  ")          # trazabilidad obligatoria
        self.st.decide_proposal(a, "approved", "Ana", "ok")
        self.assertIsNotNone(self.st.last_approved("SCALE", "s0"))
        c, _ = self.st.add_proposal("2026-11-01", "ITERATE", "a9", "AD", {})
        self.assertEqual(self.st.expire_old(dt.date(2026, 11, 29), 7), 1)
        self.assertEqual(self.st.proposals("expired")[0]["id"], c)

    def test_scale_cooldown_after_approval(self):
        p1 = autopilot.plan_actions(analysis(), ACC, TODAY, self.st)
        scale = [x for x in p1["actions"] if x["type"] == "SCALE"]
        self.assertEqual(len(scale), 1)                            # agrupado por ad set, no por anuncio
        pid, _ = self.st.add_proposal(TODAY.isoformat(), "SCALE", scale[0]["adset_id"], "x", {})
        self.st.decide_proposal(pid, "approved", "Ana")
        p2 = autopilot.plan_actions(analysis(), ACC, TODAY, self.st)
        s2 = [x for x in p2["actions"] if x["type"] == "SCALE"][0]
        self.assertEqual(s2["mode"], "OMITIDA")
        self.assertIn("Enfriamiento", s2["why"])

    def test_idempotent_daily_run_and_iteration_caps(self):
        from fake_graph import FakeGraph
        from meta_ads.api_client import MetaAdsClient
        with FakeGraph() as g:
            cl = MetaAdsClient(access_token="TEST_TOKEN", base_url=g.url, sleep=lambda x: None, api_version="v24.0",
                               dry_run=False)
            plan = autopilot.run(analysis(), ACC, cl, None, TODAY, state=self.st, notify=False)
            self.assertEqual(plan["status"], "ok")
            n_posts = len(g.posts)
            self.assertGreater(n_posts, 0)
            again = autopilot.run(analysis(), ACC, cl, None, TODAY, state=self.st, notify=False)
            self.assertTrue(any("idempotencia" in x for x in again["gates"]))
            self.assertEqual(len(g.posts), n_posts)                # segunda ejecución del día: nada nuevo
            hist = self.st.history()
            self.assertTrue(any(h["type"] == "PAUSE" for h in hist))
            stats = self.st.iteration_stats("a2", 30, TODAY)
            self.assertEqual(stats["open"], 2)
            tomorrow = autopilot.plan_actions(analysis(), ACC, TODAY + dt.timedelta(days=1), self.st)
            it = [x for x in tomorrow["actions"] if x["type"] == "ITERATE" and x["source_ad_id"] == "a2"][0]
            self.assertEqual(it["mode"], "PROPUESTA")              # enfriamiento de iteraciones
            self.assertIn("Enfriamiento", it["why"])
            used = stats["used_hooks"]
            fresh = autopilot._variants(FULL_OFFER, "DOLOR", "X", 2, TODAY, used)
            self.assertFalse({v["hook"] for v in fresh} & used)    # nunca repite hooks ya probados

    def test_iterations_never_in_scale_adsets(self):
        p = autopilot.plan_actions(analysis(), ACC, TODAY, self.st)
        winner = [x for x in p["actions"] if x["type"] == "ITERATE" and x["source_ad_name"] == "VID_DESEO_H1"][0]
        self.assertEqual(winner["mode"], "AUTO")                   # su ad set es TEST_s0
        rows = lead_rows()
        for r in rows:
            r["adset_name"] = "SCALE_ES_BROAD"
        p = autopilot.plan_actions(analysis(rows), ACC, TODAY, self.st)
        self.assertTrue(all(x["mode"] == "PROPUESTA" for x in p["actions"] if x["type"] == "ITERATE"))
        acc = dict(ACC, autopilot=dict(ACC["autopilot"], iterations_test_adset_id="999"))
        p = autopilot.plan_actions(analysis(rows, acc), acc, TODAY, self.st)
        auto = [x for x in p["actions"] if x["type"] == "ITERATE" and x["mode"] == "AUTO"]
        self.assertTrue(auto and all(x["adset_id"] == "999" for x in auto))

    def test_autopilot_never_creates_policy_risky_copy(self):
        risky = dict(FULL_OFFER, dream_outcome="perder 10 kg", proof="Cura tu ansiedad en 7 días",
                     guarantee="Resultados garantizados")
        acc = dict(ACC, offer=risky)
        p = autopilot.plan_actions(analysis(acc=acc), acc, TODAY, self.st)
        from meta_ads.policy import scan
        for a in p["actions"]:
            if a["type"] == "ITERATE":
                for v in a["variants"]:
                    self.assertEqual([x for t in v.values() for x in scan(t)], [], v)

    def test_protect_by_id(self):
        acc = dict(ACC, autopilot=dict(ACC["autopilot"], protect_ids=["a1"]))
        p = autopilot.plan_actions(analysis(acc=acc), acc, TODAY)
        self.assertEqual([x for x in p["actions"] if x.get("ad_id") == "a1"][0]["mode"], "PROPUESTA")

    def test_concurrent_lock(self):
        with self.st.lock():
            other = StateStore("act_1", self.st.path)
            with self.assertRaises(RuntimeError):
                with other.lock():
                    pass
            other.close()


class NotifyTests(unittest.TestCase):
    def test_webhook_payload_and_https_only(self):
        got = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        plan = autopilot.plan_actions(analysis(), ACC, TODAY)
        for a in plan["actions"]:
            if a["mode"] == "AUTO" and a["type"] == "PAUSE":
                a["result"] = "PAUSADO"
        text = notify.summarize(plan, ACC)
        self.assertIn("Pausados", text)
        self.assertTrue(notify.send(f"http://127.0.0.1:{srv.server_address[1]}/hook", text, {"x": 1}))
        self.assertEqual(got[0]["text"], text)
        self.assertIsNone(notify.webhook_url({"notify": {"webhook_url": "http://inseguro.com"}}))
        self.assertFalse(notify.send("http://127.0.0.1:9/nada", "x", {}, timeout=1))   # nunca lanza
        srv.shutdown()


class CopyQualityTests(unittest.TestCase):
    OFFERS = [
        json.loads((ROOT / "templates" / "oferta-hormozi.json").read_text()),
        {"dream_outcome": "una cocina nueva", "avatar": "propietarios de viviendas", "lead_magnet": "Presupuesto gratis",
         "old_way": "las reformas de siempre", "mechanism": "Diseño 3D en 48 h"},
        {"dream_outcome": "perder 8 kilos", "product": "Programa de nutrición", "category": "salud",
         "avatar": "mujeres de más de 40", "timeframe": "en 8 semanas", "guarantee": "o te devolvemos el dinero",
         "old_way": "las dietas restrictivas", "proof": "+900 alumnas", "lead_magnet": "Plan de menús gratis"},
        {"dream_outcome": "ganar 5.000 €/mes con tu tienda", "category": "ingresos", "avatar": "emprendedores"},
    ]

    def all_copy(self, o):
        hs = [h["hook"] for h in hooks(o, 50)]
        bodies = [ad_copy(o, "H", "DESEO", True, v)["primary_text"] for v in range(3)]
        return hs, bodies

    def test_no_policy_risks_in_generated_copy(self):
        for o in self.OFFERS:
            hs, bodies = self.all_copy(o)
            for text in hs + bodies + offer_names(o):
                hits = [why for pat, why in POLICY_PATTERNS if re.search(pat, text, re.I)]
                self.assertEqual(hits, [], f"{text!r} → {hits}")

    def test_grammar_guards(self):
        for o in self.OFFERS:
            hs, bodies = self.all_copy(o)
            joined = " | ".join(hs + bodies)
            self.assertNotRegex(joined, r"Cómo una |te impiden una |Si te cuesta una ")      # sustantivo sin verbo
            self.assertNotRegex(joined, r"con depender|pídela|pídelo|Gratis: \w+ gratis|\(V\d\)")
            for h in hs:
                self.assertLessEqual(h.count(":"), 1, h)                                     # nada de «x: y: z»
            self.assertNotIn("Garantizado", " ".join(offer_names(o)))
            self.assertTrue(all(len(h) <= 125 for h in hs))
        sensitive_hooks = " ".join(h["hook"] for h in hooks(self.OFFERS[2], 50))
        self.assertNotRegex(sensitive_hooks, r"\d+\s*kilos|mujeres|8 semanas|devolvemos")

    def test_variety_bodies_and_rewards(self):
        o = self.OFFERS[0]
        bodies = {ad_copy(o, "H", "DOLOR", True, v)["primary_text"].split("\n\n")[1] for v in range(3)}
        rewards = {ad_copy(o, "H", "DOLOR", True, v)["primary_text"].split("\n\n")[-1] for v in range(3)}
        self.assertEqual((len(bodies), len(rewards)), (3, 3))
        self.assertGreaterEqual(len(hooks(o, 50)), 15)

    def test_form_and_followup(self):
        f = form_spec(dict(self.OFFERS[0], price=997))
        self.assertEqual(f["type"], "MAYOR_INTENCION")
        self.assertEqual(len(f["questions"]), 3)
        self.assertTrue(all(q["disqualifying"] for q in f["questions"]))
        fu = followup_scripts(dict(self.OFFERS[0], proof="+120 clínicas"))
        self.assertEqual([s["day"] for s in fu["sequence"]], [0, 0, 1, 3, 7])
        self.assertIn("< 5 minutos", fu["speed_to_lead"])


if __name__ == "__main__":
    unittest.main()
