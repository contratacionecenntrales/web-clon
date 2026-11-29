#!/usr/bin/env python3
"""Crea una campaña completa EN PAUSA desde un campaign spec vía Marketing API (fallback del MCP).

Por defecto es DRY-RUN: muestra exactamente qué peticiones se enviarían, sin tocar la cuenta.
Con --execute crea los objetos, TODOS con status=PAUSED. Nunca activa nada.

Uso:
  python3 scripts/create_from_spec.py specs/mi_campana.json --account config/account.json            # dry-run
  python3 scripts/create_from_spec.py specs/mi_campana.json --account config/account.json --execute  # crea en PAUSED
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from meta_ads.api_client import MetaAdsClient  # noqa: E402
from meta_ads.validation import validate_spec  # noqa: E402

# Monedas sin decimales en Meta (offset 1). Resto: offset 100. Verifica en la doc de Meta si usas otra.
ZERO_DECIMAL = {"CLP", "COP", "CRC", "HUF", "ISK", "IDR", "JPY", "KRW", "PYG", "TWD", "VND"}


def to_minor(amount: float, currency: str) -> int:
    return int(round(float(amount) * (1 if currency.upper() in ZERO_DECIMAL else 100)))


def build_creative_payload(spec: dict, c: dict) -> dict:
    link = c["link"]
    cta = {"type": c["cta"].upper(), "value": {"link": link}}
    story: dict = {"page_id": spec.get("page_id", "")}
    if spec.get("instagram_actor_id"):
        story["instagram_user_id"] = spec["instagram_actor_id"]
    if c.get("video_id"):
        vd = {"video_id": c["video_id"], "message": c["primary_text"], "title": c["headline"],
              "call_to_action": cta}
        if c.get("image_url"):
            vd["image_url"] = c["image_url"]
        if c.get("image_hash"):
            vd["image_hash"] = c["image_hash"]
        story["video_data"] = vd
    else:
        ld = {"link": link, "message": c["primary_text"], "name": c["headline"], "call_to_action": cta}
        if c.get("description"):
            ld["description"] = c["description"]
        if c.get("image_hash"):
            ld["image_hash"] = c["image_hash"]
        elif c.get("image_url"):
            ld["picture"] = c["image_url"]
        story["link_data"] = ld
    payload = {"name": c["name"], "object_story_spec": story}
    if c.get("url_tags"):
        payload["url_tags"] = c["url_tags"]
    return payload


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("--account", help="config/account.json")
    ap.add_argument("--execute", action="store_true", help="Enviar a Meta (crea en PAUSED). Sin esto: dry-run.")
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    account = json.loads(Path(args.account).read_text(encoding="utf-8")) if args.account else None
    rep = validate_spec(spec, account)
    if rep.errors:
        print("BLOQUEADO por auditoría:\n  - " + "\n  - ".join(rep.errors))
        return 1

    cur = spec["meta"]["currency"]
    act = spec["account_id"]
    client = MetaAdsClient(dry_run=not args.execute)
    camp = dict(spec["campaign"])
    camp_payload = {k: v for k, v in camp.items() if k in {
        "name", "objective", "status", "special_ad_categories", "buying_type", "bid_strategy", "end_time"}}
    for b in ("daily_budget", "lifetime_budget"):
        if camp.get(b):
            camp_payload[b] = to_minor(camp[b], cur)
    camp_id = client.create_campaign(act, camp_payload)["id"]

    adset_ids: dict[str, str] = {}
    for a in spec["adsets"]:
        p = {k: v for k, v in a.items() if k in {
            "name", "status", "optimization_goal", "billing_event", "bid_strategy", "targeting",
            "promoted_object", "start_time", "end_time", "destination_type"}}
        p.setdefault("billing_event", "IMPRESSIONS")
        p["campaign_id"] = camp_id
        for b in ("daily_budget", "lifetime_budget", "bid_amount"):
            if a.get(b):
                p[b] = to_minor(a[b], cur)
        adset_ids[a["key"]] = client.create_adset(act, p)["id"]

    creative_ids: dict[str, str] = {}
    skipped: list[str] = []
    for c in spec["creatives"]:
        if not (c.get("image_hash") or c.get("image_url") or c.get("video_id")):
            skipped.append(c["key"])
            continue
        creative_ids[c["key"]] = client.create_creative(act, build_creative_payload(spec, c))["id"]

    ad_ids: list[dict] = []
    for ad in spec["ads"]:
        if ad["creative_key"] not in creative_ids:
            continue
        res = client.create_ad(act, {"name": ad["name"], "adset_id": adset_ids[ad["adset_key"]],
                                     "creative": {"creative_id": creative_ids[ad["creative_key"]]},
                                     "status": "PAUSED"})
        ad_ids.append({"name": ad["name"], "id": res["id"]})

    summary = {
        "mode": "EXECUTE" if args.execute else "DRY_RUN",
        "all_status": "PAUSED",
        "campaign_id": camp_id, "adset_ids": adset_ids, "creative_ids": creative_ids, "ads": ad_ids,
        "creatives_without_asset": skipped,
        "requests": client.log if not args.execute else None,
    }
    out = Path("reports") / f"created_{dt.datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "requests"}, ensure_ascii=False, indent=2))
    print(f"\nDetalle guardado en {out}")
    if skipped:
        print(f"Aviso: {len(skipped)} creatividad(es) sin asset no se crearon: {', '.join(skipped)}")
    print("Todo quedó en PAUSED. La activación la realiza un humano en Ads Manager tras revisar.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
