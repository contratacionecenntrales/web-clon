"""Creación de una campaña completa EN PAUSA desde un campaign spec (usado por la CLI y la app web)."""
from __future__ import annotations

import datetime as dt
from typing import Any

from .api_client import MetaAdsClient, MetaAPIError
from .validation import validate_spec

# Monedas sin decimales en Meta (offset 1). Resto: offset 100. Verifica en la doc de Meta si usas otra.
ZERO_DECIMAL = {"CLP", "COP", "CRC", "HUF", "ISK", "IDR", "JPY", "KRW", "PYG", "TWD", "VND"}
CAMPAIGN_FIELDS = {"name", "objective", "status", "special_ad_categories", "special_ad_category_country",
                   "buying_type", "bid_strategy", "end_time", "start_time"}
ADSET_FIELDS = {"name", "status", "optimization_goal", "billing_event", "bid_strategy", "targeting",
                "promoted_object", "start_time", "end_time", "destination_type"}


def to_minor(amount: float, currency: str) -> int:
    return int(round(float(amount) * (1 if currency.upper() in ZERO_DECIMAL else 100)))


def build_creative_payload(spec: dict, c: dict) -> dict:
    link = c["link"]
    cta = {"type": str(c["cta"]).upper(), "value": {"link": link}}
    story: dict[str, Any] = {"page_id": spec.get("page_id", "")}
    if spec.get("instagram_actor_id"):
        story["instagram_user_id"] = spec["instagram_actor_id"]
    if c.get("video_id"):
        vd: dict[str, Any] = {"video_id": c["video_id"], "message": c["primary_text"], "title": c["headline"],
                              "call_to_action": cta}
        if c.get("description"):
            vd["link_description"] = c["description"]
        if c.get("image_hash"):
            vd["image_hash"] = c["image_hash"]
        elif c.get("image_url"):
            vd["image_url"] = c["image_url"]
        story["video_data"] = vd
    else:
        ld: dict[str, Any] = {"link": link, "message": c["primary_text"], "name": c["headline"], "call_to_action": cta}
        if c.get("description"):
            ld["description"] = c["description"]
        if c.get("image_hash"):
            ld["image_hash"] = c["image_hash"]
        elif c.get("image_url"):
            ld["picture"] = c["image_url"]
        story["link_data"] = ld
    payload: dict[str, Any] = {"name": c["name"], "object_story_spec": story}
    if c.get("url_tags"):
        payload["url_tags"] = c["url_tags"]
    return payload


def build_campaign_payload(spec: dict) -> dict:
    cur = spec["meta"]["currency"]
    camp = spec["campaign"]
    p = {k: v for k, v in camp.items() if k in CAMPAIGN_FIELDS}
    for b in ("daily_budget", "lifetime_budget"):
        if camp.get(b):
            p[b] = to_minor(camp[b], cur)
    return p


def build_adset_payload(spec: dict, a: dict, campaign_id: str) -> dict:
    cur = spec["meta"]["currency"]
    p = {k: v for k, v in a.items() if k in ADSET_FIELDS}
    p.setdefault("billing_event", "IMPRESSIONS")
    p["campaign_id"] = campaign_id
    for b in ("daily_budget", "lifetime_budget", "bid_amount"):
        if a.get(b):
            p[b] = to_minor(a[b], cur)
    return p


def create_from_spec(spec: dict, account: dict | None, client: MetaAdsClient, verify: bool = True) -> dict[str, Any]:
    """Valida y crea campaña → ad sets → creatividades → anuncios, todo PAUSED.

    Nunca lanza por errores de Meta a mitad: devuelve un resumen con lo creado y el error, para que el humano
    sepa exactamente qué existe en la cuenta (todo en pausa) y pueda borrarlo o completarlo.
    """
    rep = validate_spec(spec, account)
    summary: dict[str, Any] = {
        "mode": "DRY_RUN" if client.dry_run else "EXECUTE",
        "started_at": dt.datetime.now().isoformat(timespec="seconds"),
        "validation": rep.as_dict(),
        "all_status": "PAUSED",
        "campaign_id": None, "adset_ids": {}, "creative_ids": {}, "ads": [],
        "creatives_without_asset": [], "ads_skipped": [], "error": None, "verification": [],
    }
    if rep.errors:
        summary["error"] = "BLOQUEADO por auditoría"
        return summary

    act = spec["account_id"]
    try:
        summary["campaign_id"] = client.create_campaign(act, build_campaign_payload(spec))["id"]
        for a in spec["adsets"]:
            summary["adset_ids"][a["key"]] = client.create_adset(
                act, build_adset_payload(spec, a, summary["campaign_id"]))["id"]
        for c in spec["creatives"]:
            if not (c.get("image_hash") or c.get("image_url") or c.get("video_id")):
                summary["creatives_without_asset"].append(c["key"])
                continue
            summary["creative_ids"][c["key"]] = client.create_creative(act, build_creative_payload(spec, c))["id"]
        for ad in spec["ads"]:
            cid = summary["creative_ids"].get(ad["creative_key"])
            if not cid:
                summary["ads_skipped"].append({"name": ad["name"], "reason": "creatividad sin asset"})
                continue
            res = client.create_ad(act, {"name": ad["name"], "adset_id": summary["adset_ids"][ad["adset_key"]],
                                         "creative": {"creative_id": cid}, "status": "PAUSED"})
            summary["ads"].append({"name": ad["name"], "id": res["id"]})
    except MetaAPIError as e:
        summary["error"] = f"Meta devolvió un error a mitad de la creación: {e}"
    if verify and not client.dry_run:
        for obj in client.created:
            if obj["kind"] == "creative":
                continue
            try:
                st = client.read_status(obj["id"])
                ok = str(st.get("status", "")).upper() == "PAUSED"
                summary["verification"].append({**obj, "status": st.get("status"),
                                                "effective_status": st.get("effective_status"), "ok": ok})
            except MetaAPIError as e:
                summary["verification"].append({**obj, "ok": False, "error": str(e)})
    summary["created_objects"] = client.created
    summary["requests"] = client.log if client.dry_run else None
    summary["finished_at"] = dt.datetime.now().isoformat(timespec="seconds")
    return summary
