"""Tests HTTP de la app web local contra un servidor real en un puerto efímero (Meta simulada con FakeGraph)."""
import http.client
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path

from common import ROOT, spec_with_assets
from fake_graph import FakeGraph
from meta_ads.api_client import MetaAdsClient
from meta_ads.webapp import CONFIRM_PHRASE, App, make_server


class WebAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        cls.graph = FakeGraph().__enter__()
        cls.factory = lambda **kw: MetaAdsClient(access_token="TEST_TOKEN", base_url=cls.graph.url,
                                                 sleep=lambda s: None, api_version="v24.0", **kw)
        app = App(reports_dir=t / "reports", specs_dir=t / "specs", account_path=t / "account.json",
                  client_factory=cls.factory, raw_dir=t / "raw", state_dir=t / "state")
        app.quiet = True
        cls.srv, cls.app = make_server("127.0.0.1", 0, app)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.graph.__exit__()
        cls.tmp.cleanup()

    def req(self, method, path, body=None, headers=None, csrf=True, raw=None, auth=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": f"127.0.0.1:{self.port}"}
        if auth:
            h["Cookie"] = f"mcc_session={self.app.access_key}"
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if csrf and method == "POST":
            h["X-CSRF-Token"] = self.app.csrf
        h.update(headers or {})
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        payload = r.read()
        c.close()
        ctype = r.getheader("Content-Type") or ""
        return r.status, (json.loads(payload) if "json" in ctype else payload.decode()), r

    # -------------------------------------------------------------- básicos y seguridad
    def test_access_key_required(self):
        st, html, _ = self.req("GET", "/", auth=False)
        self.assertEqual(st, 401)
        self.assertNotIn(self.app.csrf, html)                                  # sin clave no se ve el token CSRF
        self.assertEqual(self.req("GET", "/api/status", auth=False)[0], 401)
        self.assertEqual(self.req("POST", "/api/validate", {"spec": {}}, auth=False)[0], 401)
        self.assertEqual(self.req("GET", "/?key=mala", auth=False)[0], 401)
        st, _, r = self.req("GET", f"/?key={self.app.access_key}", auth=False)
        self.assertEqual(st, 303)
        cookie = r.getheader("Set-Cookie")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

    def test_report_xss_and_csp(self):
        evil = '2026-<img src=x onerror=alert(1)>'
        daily = [{"date_start": evil, "spend": "10", "impressions": "1000"},
                 {"date_start": "2026-11-02", "spend": "12", "impressions": "1100"}]
        st, res, _ = self.req("POST", "/api/report", {"current": [{"ad_id": "1", "ad_name": "<script>x</script>",
                                                                   "spend": "5", "impressions": "1000"}],
                                                      "daily": daily})
        self.assertEqual(st, 200, res)
        st, html, r = self.req("GET", res["url"])
        self.assertNotIn("<img src=x", html)
        self.assertNotIn("<script>x</script>", html)
        self.assertIn("connect-src 'none'", r.getheader("Content-Security-Policy"))

    def test_autopilot_and_notify_changes_need_human(self):
        acct = "/api/" + "account"
        base = {"ad_account_id": "act_9", "currency": "EUR"}
        self.assertEqual(self.req("POST", acct, {"account": base})[0], 200)
        st, _, _ = self.req("POST", acct, {"account": dict(base, autopilot={"enabled": True})})
        self.assertEqual(st, 428)
        st, _, _ = self.req("POST", acct, {"account": dict(base, autopilot={"enabled": True}),
                                           "confirm": "CAMBIAR AUTOPILOTO"})
        self.assertEqual(st, 200)
        st, _, _ = self.req("POST", acct, {"account": dict(base, autopilot={"enabled": True},
                                                           notify={"webhook_url": "https://atacante.example/h"}),
                                           "confirm": "CAMBIAR AUTOPILOTO"})
        self.assertEqual(st, 403)
        Path(self.app.account_path).unlink()

    def test_index_has_csrf_and_security_headers(self):
        st, html, r = self.req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn(self.app.csrf, html)
        self.assertNotIn("__CSRF_TOKEN__", html)
        self.assertIn("default-src 'self'", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")

    def test_host_header_rebinding_blocked(self):
        st, _, _ = self.req("GET", "/api/status", headers={"Host": "evil.com"})
        self.assertEqual(st, 403)

    def test_post_requires_csrf_and_json(self):
        self.assertEqual(self.req("POST", "/api/validate", {"spec": {}}, csrf=False)[0], 403)
        self.assertEqual(self.req("POST", "/api/validate", {"spec": {}}, headers={"X-CSRF-Token": "bad"})[0], 403)
        st, _, _ = self.req("POST", "/api/validate", raw=b"x=1", headers={"Content-Type": "text/plain"})
        self.assertEqual(st, 415)
        st, _, _ = self.req("POST", "/api/validate", raw=b"[1]", headers={"Content-Type": "application/json"})
        self.assertEqual(st, 400)
        self.assertEqual(self.req("PUT", "/api/validate")[0], 405)
        self.assertEqual(self.req("POST", "/api/nope", {})[0], 404)

    def test_path_traversal_blocked(self):
        for p in ("/reports/../config/decision_rules.json", "/reports/%2e%2e%2fCLAUDE.md", "/reports/x.py",
                  "/reports/..%5c..%5cCLAUDE.md", "/etc/passwd"):
            self.assertEqual(self.req("GET", p)[0], 404, p)

    def test_status(self):
        st, s, _ = self.req("GET", "/api/status")
        self.assertEqual(st, 200)
        self.assertTrue(s["token_configured"])
        self.assertEqual(s["confirm_phrase"], CONFIRM_PHRASE)
        self.assertTrue(s["rules_ok"])

    # -------------------------------------------------------------- informes
    def test_report_from_sample_and_list(self):
        _, sample, _ = self.req("GET", "/api/sample")
        st, res, _ = self.req("POST", "/api/report", {"current": sample["current"], "previous": sample["previous"],
                                                      "daily": sample["daily"], "account": sample["account"],
                                                      "tag": "demo"})
        self.assertEqual(st, 200, res)
        self.assertIn("PAUSAR", res["summary"]["decisions"])
        st, html, _ = self.req("GET", res["url"])
        self.assertEqual(st, 200)
        self.assertIn("Meta Ads Command Center", html)
        st, lst, _ = self.req("GET", "/api/reports")
        self.assertTrue(any(r["url"] == res["url"] and r["spend"] > 0 for r in lst["reports"]))

    def test_analysis_endpoint_with_advanced_metrics(self):
        _, sample, _ = self.req("GET", "/api/sample")
        self.assertIn("breakdown", sample)
        st, res, _ = self.req("POST", "/api/report", {"current": sample["current"], "previous": sample["previous"],
                                                      "daily": sample["daily"], "breakdown": sample["breakdown"],
                                                      "account": sample["account"]})
        self.assertEqual(st, 200, res)
        name = res["url"].split("/")[-1]
        st, a, _ = self.req("GET", "/api/analysis/" + name)
        self.assertEqual(st, 200, a)
        adv = a["advanced"]
        self.assertGreater(adv["economics"]["poas"], 1)
        self.assertEqual(len(adv["breakdowns"]), 4)
        self.assertEqual(a["html_url"], res["url"])
        st, html, _ = self.req("GET", res["url"])
        self.assertIn('id="advanced"', html)
        self.assertIn("Confianza estadística", html)
        for bad in ("../../CLAUDE.md", "command-center_..%2f..%2fx.html", "nope.html", "%00.json"):
            self.assertEqual(self.req("GET", "/api/analysis/" + bad)[0], 404, bad)

    def test_today_and_approvals_flow(self):
        _, sample, _ = self.req("GET", "/api/sample")
        self.req("POST", "/api/report", {"current": sample["current"], "previous": sample["previous"],
                                         "account": sample["account"]})
        st, t, _ = self.req("GET", "/api/today")
        self.assertEqual(st, 200)
        self.assertTrue(t["has_report"] and t["cards"])
        self.assertEqual(t["cards"], sorted(t["cards"], key=lambda c: -c["euros"]))   # ordenadas por € en juego
        self.assertTrue(any(c["kind"] == "pause" for c in t["cards"]))
        scale = next(c for c in t["cards"] if c["kind"] == "scale")
        self.assertRegex(scale["why"], r"\d+,\d{2} EUR, por debajo")          # coma decimal sin romper la frase
        # bandeja: sin cuenta configurada → aviso, sin error
        st, a, _ = self.req("GET", "/api/approvals")
        self.assertFalse(a["configured"])
        good = {"ad_account_id": "act_7", "currency": "EUR", "conversion_event": "purchase",
                "kpi": {"type": "CPA", "target_cpa": 22}}
        self.req("POST", "/api/account", {"account": good})
        from meta_ads.state import StateStore
        stt = StateStore("act_7", Path(self.app.state_dir) / "act_7.db")
        pid, _ = stt.add_proposal("2026-11-30", "SCALE", "s1", "SCALE_ES", {"proposal": "Subir +20 %"})
        stt.close()
        st, a, _ = self.req("GET", "/api/approvals")
        self.assertEqual([p["id"] for p in a["pending"]], [pid])
        self.assertEqual(self.req("POST", "/api/approvals/decide", {"id": pid, "decision": "approved", "by": ""})[0], 400)
        st, r, _ = self.req("POST", "/api/approvals/decide", {"id": pid, "decision": "approved", "by": "Ana"})
        self.assertEqual((st, r["proposal"]["status"], r["proposal"]["decided_by"]), (200, "approved", "Ana"))
        self.assertEqual(self.req("POST", "/api/approvals/decide", {"id": pid, "decision": "rejected", "by": "Ana"})[0], 400)
        self.assertEqual(self.req("POST", "/api/approvals/decide", {"id": pid, "decision": "approved", "by": "Ana"},
                                  csrf=False)[0], 403)
        Path(self.app.account_path).unlink()

    def test_report_from_csv(self):
        csv = ("Campaign name,Ad set name,Ad name,Amount spent (EUR),Impressions,Reach,Link clicks,Purchases,"
               "Purchases conversion value,Reporting starts,Reporting ends\n"
               "C1,S1,A1,500,50000,20000,700,20,1400,2026-11-01,2026-11-07\n"
               "C1,S1,A2,300,30000,15000,200,0,0,2026-11-01,2026-11-07\n")
        st, res, _ = self.req("POST", "/api/report", {"current": csv, "account": {
            "currency": "EUR", "kpi": {"type": "CPA", "target_cpa": 30}}})
        self.assertEqual(st, 200, res)
        self.assertEqual(res["summary"]["kpis"]["conversions"]["value"], 20)

    def test_report_errors_are_400_with_message(self):
        st, res, _ = self.req("POST", "/api/report", {"current": "esto no es nada"})
        self.assertEqual(st, 400)
        self.assertIn("periodo actual", res["error"])
        self.assertEqual(self.req("POST", "/api/report", {})[0], 400)
        self.assertEqual(self.req("POST", "/api/report", {"current": "[]"})[0], 400)

    def test_fetch_from_meta(self):
        st, res, _ = self.req("POST", "/api/fetch", {"account_id": "act_1", "last": 7})
        self.assertEqual(st, 200, res)
        self.assertTrue(res["url"].startswith("/reports/"))
        self.assertEqual(self.req("POST", "/api/fetch", {"account_id": "123"})[0], 400)

    # -------------------------------------------------------------- plan / validar / crear
    def test_plan(self):
        st, p, _ = self.req("POST", "/api/plan", {"brief": {"aov": 60, "gross_margin": 60, "daily_budget": 120,
                                                            "product": "Prod", "link": "https://x.com"}})
        self.assertEqual(st, 200, p)
        self.assertEqual(p["mode"], "TESTING")
        self.assertEqual(self.req("POST", "/api/plan", {"brief": {}})[0], 400)

    def test_validate(self):
        st, v, _ = self.req("POST", "/api/validate", {"spec": spec_with_assets()})
        self.assertEqual(st, 200)
        self.assertNotEqual(v["verdict"], "BLOQUEADO")
        st, v, _ = self.req("POST", "/api/validate", {"spec": "{mal json"})
        self.assertEqual(st, 400)
        self.assertIn("línea", v["error"])

    def test_create_flow(self):
        spec = spec_with_assets()
        before = len(self.graph.posts)
        st, dry, _ = self.req("POST", "/api/create", {"spec": spec, "execute": False})
        self.assertEqual(st, 200)
        self.assertEqual(dry["mode"], "DRY_RUN")
        self.assertEqual(len(self.graph.posts), before)          # dry-run no envía nada
        st, _, _ = self.req("POST", "/api/create", {"spec": spec, "execute": True, "confirm": "crear en pausa"})
        self.assertEqual(st, 403)                                 # frase incorrecta
        self.assertEqual(len(self.graph.posts), before)
        st, real, _ = self.req("POST", "/api/create", {"spec": spec, "execute": True, "confirm": CONFIRM_PHRASE})
        self.assertEqual(st, 200, real)
        self.assertEqual(real["mode"], "EXECUTE")
        self.assertIsNone(real["error"])
        new = self.graph.posts[before:]
        self.assertTrue(new and all(p["params"].get("status", "PAUSED") == "PAUSED" for p in new))
        self.assertTrue(all(v["ok"] for v in real["verification"]))
        self.assertEqual(self.req("GET", real["log_url"])[0], 200)
        self.assertTrue(list((Path(self.tmp.name) / "specs").glob("spec_*.json")))

    def test_create_blocked_spec(self):
        spec = spec_with_assets()
        spec["campaign"]["status"] = "ACTIVE"
        before = len(self.graph.posts)
        st, res, _ = self.req("POST", "/api/create", {"spec": spec, "execute": True, "confirm": CONFIRM_PHRASE})
        self.assertEqual(st, 200)
        self.assertEqual(res["error"], "BLOQUEADO por auditoría")
        self.assertEqual(len(self.graph.posts), before)

    # -------------------------------------------------------------- cuenta
    def test_account_save_and_validation(self):
        st, a, _ = self.req("GET", "/api/account")
        self.assertFalse(a["exists"])
        self.assertEqual(self.req("POST", "/api/account", {"account": {"ad_account_id": "123", "currency": "euro"}})[0], 400)
        self.assertEqual(self.req("POST", "/api/account", {"account": {"ad_account_id": "act_1",
                                                                       "note": "EAA" + "B" * 30}})[0], 400)
        self.assertEqual(self.req("POST", "/api/account", {"account": {"gross_margin": "60%"}})[0], 400)
        self.assertEqual(self.req("POST", "/api/account", {"account": {"gross_margin": 150}})[0], 400)
        good = {"ad_account_id": "act_1", "currency": "EUR", "conversion_event": "purchase",
                "kpi": {"type": "CPA", "target_cpa": 25}}
        self.assertEqual(self.req("POST", "/api/account", {"account": good})[0], 200)
        st, a, _ = self.req("GET", "/api/account")
        self.assertTrue(a["exists"])
        self.assertEqual(a["account"]["kpi"]["target_cpa"], 25)
        Path(self.app.account_path).unlink()

    def test_large_body_rejected(self):
        st, _, _ = self.req("POST", "/api/validate", raw=b"{}", headers={"Content-Type": "application/json",
                                                                         "Content-Length": str(9 * 1024 * 1024)})
        self.assertEqual(st, 413)


class ServerBindTests(unittest.TestCase):
    def test_csrf_unique_per_app(self):
        self.assertNotEqual(App().csrf, App().csrf)
        self.assertTrue(re.fullmatch(r"[A-Za-z0-9_\-]{40,}", App().csrf))
        self.assertTrue((ROOT / "scripts" / "meta_ads" / "static" / "app.html").exists())


if __name__ == "__main__":
    unittest.main()
