"""Fase 3: leads + CRM + Conversions API, webhooks, assets, informes asíncronos y multicliente."""
import datetime as dt
import hashlib
import hmac
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from common import ROOT, spec_with_assets
from fake_graph import FakeGraph
from meta_ads import leads as L
from meta_ads.api_client import MetaAdsClient, MetaAPIError
from meta_ads.creator import create_from_spec, upload_assets
from meta_ads.fetcher import get_insights
from meta_ads.validation import validate_spec

ASSETS = Path(os.environ["META_ADS_ASSETS_DIR"])
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def client(g, dry=False):
    return MetaAdsClient(access_token="TEST_TOKEN", base_url=g.url, sleep=lambda s: None, dry_run=dry,
                         api_version="v25.0")


class LeadsLogicTests(unittest.TestCase):
    def setUp(self):
        self.leads = L.normalize_leads(FakeGraph.lead_rows())

    def test_normalize_separates_pii(self):
        a = self.leads[0]
        self.assertEqual(a["pii"]["email"], "ana@example.com")
        self.assertEqual(a["pii"]["phone"], "34600111222")
        self.assertEqual(a["pii"]["full_name"], "Persona Ficticia")
        self.assertIn("cual_es_tu_presupuesto", a["answers"])
        self.assertNotIn("email", a["answers"])
        self.assertEqual(self.leads[1]["pii"]["phone"], "34600333444")
        self.assertEqual(self.leads[2]["pii"]["email"], "")              # email inválido descartado
        self.assertEqual(self.leads[2]["pii"]["phone"], "")
        self.assertEqual(L.normalize_leads([{"id": "x"}, "basura", None]), [])

    def test_public_view_masks(self):
        v = json.dumps(L.public_view(self.leads))
        self.assertNotIn("ana@example.com", v)
        self.assertNotIn("600111222", v)
        self.assertNotIn("Persona Ficticia", v)
        self.assertIn("a***@example.com", v)

    def test_statuses_merge_and_quality(self):
        today = dt.date.today().isoformat()
        csv_text = ("email;teléfono;estado;valor;fecha\n"
                    f"ANA@example.com;;Cualificado;;{today}\n"
                    f"ana@example.com;;Venta;1.500;{today}\n"
                    f";600 333 444;basura;;{today}\n"
                    "x@y.com;;desconocido;;\n")
        st = L.load_lead_statuses(csv_text)
        self.assertEqual(len(st), 3)                                       # etapa desconocida ignorada
        merged = L.merge_statuses(self.leads, st)
        self.assertEqual([m["stage"] for m in merged], ["sale", "junk", "new"])   # gana la etapa más avanzada
        self.assertEqual(merged[0]["value"], 1500.0)                       # «1.500» en ES = mil quinientos
        for raw, exp in (("1.500,50 €", 1500.5), ("1,500.50", 1500.5), ("99,90", 99.9), ("99.90", 99.9),
                         ("12.000.000", 12e6), ("", 0.0), ("abc", 0.0), ("-5", 0.0)):
            self.assertEqual(L.parse_amount(raw), exp, raw)
        q = {r["ad_id"]: r for r in L.quality_by_ad(merged, {"a1": 100.0, "a2": 40.0})}
        self.assertEqual((q["a1"]["leads"], q["a1"]["qualified"], q["a1"]["sales"]), (2, 1, 1))
        self.assertEqual(q["a1"]["junk_rate"], 0.5)
        self.assertEqual((q["a1"]["cpl"], q["a1"]["cost_per_qualified"]), (50.0, 100.0))
        self.assertIsNone(q["a2"]["cost_per_qualified"])
        crm = L.to_crm_rows(merged)
        self.assertNotIn("@", json.dumps(crm))
        with self.assertRaises(ValueError):
            L.load_lead_statuses("email,estado\nx@y.com,nada\n")
        by_id = L.merge_statuses(self.leads, L.load_lead_statuses(json.dumps(
            [{"lead_id": "800000000000003", "status": "SQL"}])))
        self.assertEqual(by_id[2]["stage"], "qualified")

    def test_capi_events(self):
        now = int(time.time())
        merged = [dict(self.leads[0], stage="sale", value=900.0, stage_ts=now - 3600),
                  dict(self.leads[1], stage="qualified", value=0.0, stage_ts=now - 10 * 86400),   # >7 días
                  dict(self.leads[2], stage="junk", value=0.0, stage_ts=now),
                  dict(self.leads[2], lead_id="abc", pii={}, stage="qualified", stage_ts=now)]       # sin id
        pack = L.build_capi_events(merged, "HubSpot", {"qualified": "LeadCualificado"}, "EUR", now=now)
        self.assertEqual(pack["count"], 1)
        self.assertEqual(pack["skipped"], {"old": 1, "no_id": 1, "stage_not_sent": 1})
        e = pack["events"][0]
        self.assertEqual((e["event_name"], e["action_source"]), ("Purchase", "system_generated"))
        self.assertEqual(e["user_data"]["lead_id"], 800000000000001)
        self.assertEqual(e["user_data"]["em"], [hashlib.sha256(b"ana@example.com").hexdigest()])
        self.assertEqual(e["custom_data"], {"event_source": "crm", "lead_event_source": "HubSpot",
                                            "value": 900.0, "currency": "EUR"})
        again = L.build_capi_events(merged, "HubSpot", now=now)["events"][0]
        self.assertEqual(e["event_id"], again["event_id"])                 # deduplicable en reenvíos
        self.assertNotIn("ana@example.com", json.dumps(pack))

    def test_webhooks(self):
        body = json.dumps({"object": "page", "entry": [{"id": "111", "changes": [
            {"field": "leadgen", "value": {"leadgen_id": "800000000000001", "form_id": "555", "ad_id": "a1"}},
            {"field": "feed", "value": {}}]}]}).encode()
        sig = "sha256=" + hmac.new(b"secreto", body, hashlib.sha256).hexdigest()
        self.assertTrue(L.verify_signature(body, sig, "secreto"))
        self.assertFalse(L.verify_signature(body, sig, "otro"))
        self.assertFalse(L.verify_signature(body, sig, ""))                # sin secreto: fail-closed
        self.assertFalse(L.verify_signature(body + b" ", sig, "secreto"))
        parsed = L.parse_leadgen_webhook(json.loads(body))
        self.assertEqual(parsed, [{"leadgen_id": "800000000000001", "form_id": "555", "ad_id": "a1",
                                   "page_id": "111", "created_time": ""}])
        self.assertEqual(L.parse_leadgen_webhook({"object": "user"}), [])
        ok = {"hub.mode": "subscribe", "hub.verify_token": "tok", "hub.challenge": "123"}
        self.assertEqual(L.verify_subscription(ok, "tok"), "123")
        self.assertIsNone(L.verify_subscription(ok, "otro"))
        self.assertIsNone(L.verify_subscription(dict(ok, **{"hub.challenge": "<script>"}), "tok"))
        self.assertIsNone(L.verify_subscription(ok, ""))


class ApiPhase3Tests(unittest.TestCase):
    def setUp(self):
        self.g = FakeGraph().__enter__()

    def tearDown(self):
        self.g.__exit__()

    def test_leads_and_forms(self):
        c = client(self.g)
        self.assertEqual(c.leadgen_forms("111")[0]["id"], "555")
        rows = c.leads("555", since_ts=1700000000)
        self.assertEqual(len(rows), 3)
        self.assertTrue(any("time_created" in u for u in self.g.gets))
        with self.assertRaises(MetaAPIError):
            c.leads("555/../../act_1")
        self.assertEqual(self.g.posts, [])

    def test_async_insights_even_in_dry_run(self):
        c = client(self.g, dry=True)
        rows = c.insights_async("act_1", "2026-01-01", "2026-03-31")
        self.assertEqual(len(rows), 5)
        self.assertEqual(self.g.posts, [])                                 # POST de lectura no es escritura
        self.assertEqual(len(self.g.read_posts), 1)
        self.assertEqual(c.log, [])
        rows = get_insights(client(self.g), "act_1", "2026-01-01", "2026-03-31", "auto", level="ad")
        self.assertEqual(len(self.g.read_posts), 2)                        # >31 días → asíncrono
        get_insights(client(self.g), "act_1", "2026-03-01", "2026-03-07", "auto", level="ad")
        self.assertEqual(len(self.g.read_posts), 2)                        # periodo corto → síncrono
        self.g.async_polls_needed = 10 ** 6
        with self.assertRaises(MetaAPIError):
            client(self.g).insights_async("act_1", "2026-01-01", "2026-01-02", max_wait=20, poll_seconds=5)

    def test_asset_uploads(self):
        img = ASSETS / "p3_test.png"
        img.write_bytes(PNG)
        dry = client(self.g, dry=True)
        self.assertTrue(dry.upload_image("act_1", img).startswith("DRYRUN_HASH_"))
        self.assertNotIn("0000", json.dumps(dry.log))                     # el log no guarda los bytes
        self.assertEqual(self.g.posts, [])
        real = client(self.g)
        self.assertTrue(real.upload_image("act_1", img).startswith("hash"))
        with self.assertRaises(MetaAPIError):
            real.upload_image("act_1", ASSETS / "nada.txt")
        for bad in ("http://cdn.x.com/v.mp4", "https://localhost/v.mp4", "file:///etc/passwd"):
            with self.assertRaises(MetaAPIError):
                real.upload_video("act_1", bad)
        vid = real.upload_video("act_1", "https://cdn.example.com/v.mp4", "V1")
        self.assertEqual(real.video_status(vid), "processing")
        self.assertEqual(real.video_status(vid), "ready")

    def test_send_conversions(self):
        ev = [{"event_name": "QualifiedLead", "event_time": int(time.time()), "action_source": "system_generated",
               "user_data": {"lead_id": 800000000000001, "em": ["a" * 64]}}] * 1500
        dry = client(self.g, dry=True).send_conversions("123456", ev, "TEST123")
        self.assertEqual((dry["events_received"], dry["batches"], dry["dry_run"]), (1500, 2, True))
        self.assertEqual(self.g.posts, [])
        c = client(self.g)
        res = c.send_conversions("123456", ev[:3])
        self.assertEqual(res["events_received"], 3)
        self.assertNotIn("a" * 64, json.dumps(c.log))                      # sin hashes en el log
        with self.assertRaises(MetaAPIError):
            c.send_conversions("act_1", ev)
        with self.assertRaises(MetaAPIError):
            c.send_conversions("123", ev, "x y")

    def test_creator_uploads_assets_first(self):
        (ASSETS / "p3_img.png").write_bytes(PNG)
        spec = spec_with_assets()
        for c in spec["creatives"]:
            for k in ("image_hash", "image_url", "video_id"):
                c.pop(k, None)
            c["image_path"] = "p3_img.png"
        spec["creatives"][0]["video_file_url"] = "https://cdn.example.com/v.mp4"
        rep = validate_spec(spec, {})
        self.assertFalse(rep.errors, rep.errors)
        self.assertFalse([w for w in rep.warnings if "sin asset" in w])
        original = json.dumps(spec, sort_keys=True)
        res = create_from_spec(spec, {}, client(self.g), video_wait=60)
        self.assertIsNone(res["error"], res["error"])
        self.assertEqual(json.dumps(spec, sort_keys=True), original)      # no muta el spec de entrada
        kinds = [p["path"].rsplit("/", 1)[-1] for p in self.g.posts]
        self.assertEqual(kinds[:2], ["adimages", "advideos"])              # assets antes que la campaña
        self.assertEqual(kinds.count("adimages"), 1)                       # misma imagen, una subida
        self.assertTrue(all(p["params"].get("status", "PAUSED") == "PAUSED" for p in self.g.posts))
        self.assertEqual(len(res["uploaded_assets"]), 2)

    def test_asset_path_confined(self):
        spec = spec_with_assets()
        spec["creatives"][0]["image_path"] = "../../../../etc/passwd.png"
        spec["creatives"][1]["image_path"] = str(ROOT / "config" / "account.example.json")
        errs = " ".join(validate_spec(spec, {}).errors)
        self.assertIn("fuera de la carpeta de assets", errs)
        with self.assertRaises(MetaAPIError):
            upload_assets(client(self.g, dry=True), "act_1", [{"key": "x", "image_path": "/etc/hosts"}])
        self.assertEqual(self.g.posts, [])


class MultiClientAndCliTests(unittest.TestCase):
    def run_cli(self, *args, env=None):
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "metaads.py"), *args], capture_output=True,
                              text=True, env={**os.environ, **(env or {})}, cwd=ROOT)

    def test_client_isolation(self):
        from meta_ads import config
        env = config.client_env("acme")
        self.assertTrue(env["META_ADS_STATE_DIR"].endswith("data/clients/acme/state"))
        for bad in ("../x", "Acme", "", "a b", "x" * 60):
            with self.assertRaises(ValueError):
                config.client_env(bad)
        path = config.CLIENTS_DIR / "zz-test.json"
        path.write_text(json.dumps({"ad_account_id": "act_42", "currency": "EUR"}))
        try:
            code = ("import sys; sys.path.insert(0, 'scripts'); import metaads; metaads._apply_client(['--client', "
                    "'zz-test']); from meta_ads import config as c; print(c.ACCOUNT_PATH.name, c.STATE_DIR, "
                    "c.load_account()['ad_account_id'])")
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT,
                                 env={k: v for k, v in os.environ.items() if not k.startswith("META_ADS_")}).stdout
            self.assertIn("zz-test.json", out)
            self.assertIn("clients/zz-test/state", out)
            self.assertIn("act_42", out)
            self.assertIn("zz-test", self.run_cli("clients").stdout)
            self.assertEqual(self.run_cli("--client", "nadie", "doctor").returncode, 2)
        finally:
            path.unlink()

    def test_leads_cli_capi_dry_run(self):
        with tempfile.TemporaryDirectory() as d:
            acc = Path(d) / "acc.json"
            acc.write_text(json.dumps({"ad_account_id": "act_1", "pixel_id": "123456", "currency": "EUR"}))
            leads_f = Path(d) / "leads.json"
            leads_f.write_text(json.dumps(FakeGraph.lead_rows()))
            st = Path(d) / "crm.csv"
            st.write_text(f"email,estado,fecha\nana@example.com,cita,{dt.date.today()}\n")
            env = {"META_ADS_ACCOUNT": str(acc), "META_ACCESS_TOKEN": ""}
            r = self.run_cli("leads", "capi", "--leads", str(leads_f), "--statuses", str(st), env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("DRY-RUN", r.stdout)
            self.assertIn("Schedule", r.stdout)
            self.assertNotIn("ana@example.com", r.stdout)
            r = self.run_cli("leads", "fetch", "--leads", str(leads_f), "--statuses", str(st), env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("3 leads", r.stdout)
            self.assertNotIn("ana@example.com", r.stdout)
            r = self.run_cli("leads", "capi", "--leads", str(leads_f), env=env)
            self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
