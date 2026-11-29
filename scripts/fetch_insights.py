#!/usr/bin/env python3
"""Descarga insights reales vía Marketing API (fallback del MCP) y los guarda en data/raw/.

Uso:
  python3 scripts/fetch_insights.py --account act_123 --since 2026-11-21 --until 2026-11-27 --level ad
  python3 scripts/fetch_insights.py --account act_123 --last 7 --level ad --compare   # + 7 días anteriores
  python3 scripts/fetch_insights.py --account act_123 --last 14 --daily               # serie diaria (cuenta)

Solo lectura (permiso ads_read).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from meta_ads.api_client import MetaAdsClient  # noqa: E402


def save(rows: list, account: str, level: str, since: str, until: str, tag: str = "") -> Path:
    out = Path("data/raw") / f"{since}_{until}_{account}_{level}{tag}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--account", required=True)
    ap.add_argument("--since")
    ap.add_argument("--until")
    ap.add_argument("--last", type=int, help="Últimos N días completos (excluye hoy)")
    ap.add_argument("--level", default="ad", choices=["campaign", "adset", "ad"])
    ap.add_argument("--compare", action="store_true", help="Descarga también el periodo anterior equivalente")
    ap.add_argument("--daily", action="store_true", help="Serie diaria a nivel cuenta (time_increment=1)")
    ap.add_argument("--with-status", action="store_true", help="Añade effective_status a cada fila")
    args = ap.parse_args()

    if args.last:
        until = dt.date.today() - dt.timedelta(days=1)
        since = until - dt.timedelta(days=args.last - 1)
    elif args.since and args.until:
        since, until = dt.date.fromisoformat(args.since), dt.date.fromisoformat(args.until)
    else:
        ap.error("Indica --last N o --since/--until")

    client = MetaAdsClient(dry_run=False)
    statuses = client.statuses(args.account, args.level) if args.with_status else {}

    def pull(s: dt.date, u: dt.date, tag: str = "") -> Path:
        rows = client.insights(args.account, s.isoformat(), u.isoformat(), level=args.level)
        for r in rows:
            sid = r.get(f"{args.level}_id")
            if sid in statuses:
                r["effective_status"] = statuses[sid]
        return save(rows, args.account, args.level, s.isoformat(), u.isoformat(), tag)

    print(f"Actual:   {pull(since, until)}")
    if args.compare:
        n = (until - since).days + 1
        print(f"Anterior: {pull(since - dt.timedelta(days=n), since - dt.timedelta(days=1), '_prev')}")
    if args.daily:
        rows = client.insights(args.account, since.isoformat(), until.isoformat(), level="account", time_increment=1)
        print(f"Diario:   {save(rows, args.account, 'account', since.isoformat(), until.isoformat(), '_daily')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
