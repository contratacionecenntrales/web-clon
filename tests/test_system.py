"""Tests del Sistema Experto de Meta Ads. Ejecutar: python3 -m unittest discover -s tests"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from meta_ads.api_client import MetaAdsClient, SpendSafetyError  # noqa: E402
from meta_ads.metrics import Row, normalize  # noqa: E402
from meta_ads.rules import INSUFFICIENT, ITERATE, KILL, SCALE, decide, load_rules  # noqa: E402
from meta_ads.validation import validate_spec  # noqa: E402

HOOK = ROOT / ".claude" / "hooks" / "guard_meta_spend.py"
SPEC = json.loads((ROOT / "templates" / "ejemplo-campaign-spec.json").read_text(encoding="utf-8"))
KPI = {"type": "CPA", "target_cpa": 20}


def run_hook(tool_name: str, tool_input: dict) -> str:
    out = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"tool_name": tool_name, "tool_input": tool_input}),
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out.strip() else "allow"


class HookTests(unittest.TestCase):
    def test_blocks_activation_by_status(self):
        self.assertEqual(run_hook("mcp__meta-ads__update_campaign", {"campaign_id": "1", "status": "ACTIVE"}), "deny")

    def test_blocks_activation_nested_and_by_name(self):
        self.assertEqual(run_hook("mcp__meta-ads__create_ad", {"ad": {"status": "ACTIVE"}}), "deny")
        self.assertEqual(run_hook("mcp__meta-ads__publish_campaign", {"id": "1"}), "deny")
        self.assertEqual(run_hook("mcp__meta-ads__update", {"payload": '{"status": "ACTIVE"}'}), "deny")

    def test_allows_reads_and_paused_creates(self):
        self.assertEqual(run_hook("mcp__meta-ads__get_insights", {"level": "ad"}), "allow")
        self.assertEqual(run_hook("mcp__meta-ads__get_ad_set", {"id": "1"}), "allow")
        self.assertEqual(run_hook("mcp__meta-ads__create_campaign", {"name": "x", "status": "PAUSED"}), "allow")
        self.assertEqual(run_hook("mcp__meta-ads__update_ad", {"id": "1", "status": "PAUSED"}), "allow")

    def test_asks_for_budget_changes_and_unpaused_creates(self):
        self.assertEqual(run_hook("mcp__meta-ads__update_adset", {"id": "1", "daily_budget": 9000}), "ask")
        self.assertEqual(run_hook("mcp__meta-ads__create_campaign", {"name": "x"}), "ask")
        self.assertEqual(run_hook("mcp__meta-ads__create_adset", {"status": "PAUSED", "daily_budget": 4000}), "ask")

    def test_bash_guards(self):
        self.assertEqual(run_hook("Bash", {"command": "python3 scripts/create_from_spec.py s.json --execute"}), "ask")
        self.assertEqual(run_hook("Bash", {"command": "curl -X POST graph.facebook.com/v24.0/123 -d status=ACTIVE"}), "deny")
        self.assertEqual(run_hook("Bash", {"command": "ls"}), "allow")


class MetricsTests(unittest.TestCase):
    def test_normalize_api_row(self):
        r = normalize({"ad_id": "1", "ad_name": "A", "spend": "100", "impressions": "10000", "reach": "5000",
                       "inline_link_clicks": "150",
                       "actions": [{"action_type": "omni_purchase", "value": "5"},
                                   {"action_type": "purchase", "value": "5"},
                                   {"action_type": "video_view", "value": "3000"}],
                       "action_values": [{"action_type": "omni_purchase", "value": "400"}],
                       "video_thruplay_watched_actions": [{"action_type": "video_view", "value": "600"}]})
        self.assertEqual(r.conversions, 5)  # sin doble conteo de alias
        self.assertAlmostEqual(r.cpa, 20)
        self.assertAlmostEqual(r.roas, 4)
        self.assertAlmostEqual(r.cpm, 10)
        self.assertAlmostEqual(r.ctr_link, 1.5)
        self.assertAlmostEqual(r.frequency, 2)
        self.assertAlmostEqual(r.hook_rate, 30)
        self.assertAlmostEqual(r.hold_rate, 20)


class RulesTests(unittest.TestCase):
    rules = load_rules()

    def test_kill_no_conversions(self):
        r = Row(spend=50, impressions=6000, reach=4000, link_clicks=60)
        self.assertEqual(decide(r, None, KPI, self.rules).action, KILL)

    def test_insufficient(self):
        r = Row(spend=10, impressions=1000, reach=900, link_clicks=10)
        self.assertEqual(decide(r, None, KPI, self.rules).action, INSUFFICIENT)

    def test_scale(self):
        r = Row(spend=300, impressions=30000, reach=20000, link_clicks=500, conversions=25, conversion_value=1500)
        self.assertEqual(decide(r, None, KPI, self.rules).action, SCALE)

    def test_fatigue_blocks_scale(self):
        cur = Row(spend=300, impressions=30000, reach=8000, link_clicks=240, conversions=20)
        prev = Row(spend=300, impressions=40000, reach=20000, link_clicks=600, conversions=30)
        d = decide(cur, prev, KPI, self.rules)
        self.assertTrue(d.fatigue)
        self.assertEqual(d.action, ITERATE)


class ValidationTests(unittest.TestCase):
    def test_example_spec_passes(self):
        rep = validate_spec(SPEC)
        self.assertEqual(rep.errors, [])

    def test_active_status_blocks(self):
        bad = copy.deepcopy(SPEC)
        bad["ads"][0]["status"] = "ACTIVE"
        rep = validate_spec(bad)
        self.assertEqual(rep.verdict, "BLOQUEADO")
        self.assertFalse(rep.as_dict()["all_paused"])

    def test_budget_over_approved_blocks(self):
        bad = copy.deepcopy(SPEC)
        bad["adsets"][0]["daily_budget"] = 500
        self.assertTrue(any("aprobado" in e for e in validate_spec(bad).errors))

    def test_policy_flags(self):
        bad = copy.deepcopy(SPEC)
        bad["creatives"][0]["primary_text"] = "¿Sufres de dolor de espalda? Resultados garantizados."
        self.assertGreaterEqual(len(validate_spec(bad).policy), 2)

    def test_goal_objective_mismatch(self):
        bad = copy.deepcopy(SPEC)
        bad["adsets"][0]["optimization_goal"] = "THRUPLAY"
        self.assertTrue(any("incompatible" in e for e in validate_spec(bad).errors))


class ClientSafetyTests(unittest.TestCase):
    def test_refuses_active(self):
        c = MetaAdsClient(access_token="x", dry_run=True)
        with self.assertRaises(SpendSafetyError):
            c.create_campaign("act_1", {"name": "x", "objective": "OUTCOME_SALES", "status": "ACTIVE"})

    def test_dry_run_forces_paused(self):
        c = MetaAdsClient(access_token="x", dry_run=True)
        c.create_adset("act_1", {"name": "x"})
        self.assertEqual(c.log[-1]["params"]["status"], "PAUSED")
        self.assertFalse(hasattr(c, "activate"))


class CommandCenterSmoke(unittest.TestCase):
    def test_demo_runs(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            res = subprocess.run([sys.executable, str(ROOT / "scripts" / "command_center.py"), "--demo", "--out", d],
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(list(Path(d).glob("command-center_*.html")))


if __name__ == "__main__":
    unittest.main()
