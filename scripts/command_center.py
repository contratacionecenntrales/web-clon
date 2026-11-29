#!/usr/bin/env python3
"""Meta Ads Command Center: convierte insights reales (MCP o Marketing API) en dashboard + decisiones.

Entrada: JSON con lista de filas de insights tal como las devuelve Meta (o {"data": [...]}).
Salida en --out: command-center_<fecha>.html, resumen_<fecha>.md y analysis_<fecha>.json

Uso:
  python3 scripts/command_center.py --input data/raw/actual.json --compare data/raw/anterior.json \
      --account config/account.json --out reports/
  python3 scripts/command_center.py --demo     # con datos de ejemplo de data/sample/
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from meta_ads.analysis import analyze  # noqa: E402
from meta_ads.report_html import render_html, render_markdown  # noqa: E402
from meta_ads.rules import load_rules  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def load_rows(path: str | None) -> list[dict] | None:
    if not path:
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data.get("data", data) if isinstance(data, dict) else data


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input")
    ap.add_argument("--compare", help="Insights del periodo anterior (mismo nivel)")
    ap.add_argument("--daily", help="Insights diarios de cuenta (time_increment=1), opcional")
    ap.add_argument("--account", help="config/account.json (KPI objetivo, moneda, evento)")
    ap.add_argument("--rules", help="Ruta alternativa a decision_rules.json")
    ap.add_argument("--out", default="reports")
    ap.add_argument("--demo", action="store_true")
    args = ap.parse_args()

    if args.demo:
        s = ROOT / "data" / "sample"
        args.input, args.compare = str(s / "insights_current.json"), str(s / "insights_previous.json")
        args.account = args.account or str(s / "account_sample.json")
    if not args.input:
        ap.error("--input es obligatorio (o usa --demo)")

    account = json.loads(Path(args.account).read_text(encoding="utf-8")) if args.account else {}
    rules = load_rules(args.rules, account.get("decision_rules_overrides"))
    a = analyze(load_rows(args.input) or [], load_rows(args.compare), account, rules, load_rows(args.daily))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    (out / f"command-center_{stamp}.html").write_text(render_html(a, stamp), encoding="utf-8")
    (out / f"resumen_{stamp}.md").write_text(render_markdown(a), encoding="utf-8")
    (out / f"analysis_{stamp}.json").write_text(json.dumps(a, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

    k = a["kpis"]
    cur = a["account"].get("currency") or ""
    print(f"Periodo {a['period']['since']} → {a['period']['until']} · Inversión {k['spend']['value']:.2f} {cur} · "
          f"Conv {k['conversions']['value']:.0f} · CPA {k['cpa']['value'] or 0:.2f} · ROAS {k['roas']['value'] or 0:.2f}")
    print("Decisiones:", ", ".join(f"{d}={n}" for d, n in a["decision_counts"].items()))
    for al in a["alerts"][:10]:
        print(f"  [{al['level']}] {al['text']}")
    print(f"Dashboard: {out / f'command-center_{stamp}.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
