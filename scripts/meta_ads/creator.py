"""Creación de una campaña completa EN PAUSA desde un campaign spec (usado por la CLI y la app web)."""
from __future__ import annotations

import copy
import datetime as dt
import time
from typing import Any

from .api_client import MetaAdsClient, MetaAPIError
from .validation import asset_problems, resolve_asset_path, validate_spec

# Monedas sin decimales en Meta (offset 1). Resto: offset 100. Verifica en la doc de Meta si usas otra.
ZERO_DECIMAL = {"CLP", "COP", "CRC", "HUF", "ISK", "IDR", "JPY", "KRW", "PYG", "TWD", "VND"}
CAMPAIGN_FIELDS = {"name", "objective", "status", "special_ad_categories", "special_ad_category_country",
                   "buying_type", "bid_strategy", "end_time", "start_time", "promoted_object", "spend_cap"}
ADSET_FIELDS = {"name", "status", "optimization_goal", "billing_event", "bid_strategy", "targeting",
                "promoted_object", "start_time", "end_time", "destination_type"}


def to_minor(amount: float, currency: str) -> int:
    return int(round(float(amount) * (1 if currency.upper() in ZERO_DECIMAL else 100)))


def build_creative_payload(spec: dict, c: dict) -> dict:
    link = c["link"]
    if str(c.get("format", "")) == "CATALOG":
        # Anuncio dinámico de catálogo: Meta rellena {{product.name}}, {{product.price}} e imagen por producto
        story_c: dict[str, Any] = {"page_id": spec.get("page_id", ""), "template_data": {
            "link": link, "message": c["primary_text"], "name": c["headline"],
            "description": c.get("description") or "{{product.price}}",
            "call_to_action": {"type": str(c["cta"]).upper()}, "multi_share_end_card": False}}
        if spec.get("instagram_actor_id"):
            story_c["instagram_user_id"] = spec["instagram_actor_id"]
        payload_c: dict[str, Any] = {"name": c["name"], "object_story_spec": story_c,
                                     "product_set_id": str(spec["catalog"]["product_set_id"])}
        if c.get("url_tags"):
            payload_c["url_tags"] = c["url_tags"]
        return payload_c
    cta_value: dict[str, Any] = {"link": link}
    if c.get("lead_gen_form_id"):
        cta_value["lead_gen_form_id"] = str(c["lead_gen_form_id"])   # anuncio de formulario instantáneo
    cta = {"type": str(c["cta"]).upper(), "value": cta_value}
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
    for b in ("daily_budget", "lifetime_budget", "spend_cap"):
        if camp.get(b):
            p[b] = to_minor(camp[b], cur)
    if not (camp.get("daily_budget") or camp.get("lifetime_budget")):
        p.pop("bid_strategy", None)   # en ABO la estrategia de puja va en cada ad set (Meta da error 100 en campaña)
        if "is_adset_budget_sharing_enabled" in camp:
            p["is_adset_budget_sharing_enabled"] = bool(camp["is_adset_budget_sharing_enabled"])
    return p


def build_adset_payload(spec: dict, a: dict, campaign_id: str) -> dict:
    cur = spec["meta"]["currency"]
    p = {k: v for k, v in a.items() if k in ADSET_FIELDS}
    p.setdefault("billing_event", "IMPRESSIONS")
    if a.get("optimization_goal") in ("LEAD_GENERATION", "QUALITY_LEAD"):
        p.setdefault("destination_type", "ON_AD")
        po = dict(p.get("promoted_object") or {})
        po.setdefault("page_id", spec.get("page_id", ""))
        p["promoted_object"] = po
    p["campaign_id"] = campaign_id
    for b in ("daily_budget", "lifetime_budget", "bid_amount"):
        if a.get(b):
            p[b] = to_minor(a[b], cur)
    return p


def upload_assets(client: MetaAdsClient, account_id: str, creatives: list[dict[str, Any]],
                  video_wait: float = 600, poll: float = 10, sleep=time.sleep) -> list[dict[str, str]]:
    """Sube image_path (carpeta assets/) y video_file_url (https) → image_hash / video_id en cada creatividad.

    Subir a la biblioteca de la cuenta no genera gasto. Los vídeos se esperan hasta estar «ready» (Meta no
    permite crear la creatividad antes). En dry-run solo se registra la petición y se usan identificadores
    simulados. Imágenes repetidas se suben una sola vez.
    """
    done: list[dict[str, str]] = []
    cache: dict[str, str] = {}
    for c in creatives:
        probs = asset_problems(c)
        if probs:
            raise MetaAPIError(f"Creatividad '{c.get('key')}': " + "; ".join(probs))
        if c.get("image_path") and not c.get("image_hash"):
            p = resolve_asset_path(c["image_path"])
            key = str(p)
            if key not in cache:
                cache[key] = client.upload_image(account_id, p)
                done.append({"creative": str(c.get("key")), "kind": "image", "file": p.name, "image_hash": cache[key]})
            c["image_hash"] = cache[key]
        if c.get("video_file_url") and not c.get("video_id"):
            vid = client.upload_video(account_id, c["video_file_url"], str(c.get("name", c.get("key", ""))))
            c["video_id"] = vid
            done.append({"creative": str(c.get("key")), "kind": "video", "video_id": vid})
            if not client.dry_run:
                waited = 0.0
                while (st := client.video_status(vid)) != "ready":
                    if st == "error" or waited >= video_wait:
                        raise MetaAPIError(f"Vídeo {vid} no procesado por Meta (estado {st or 'desconocido'}); "
                                           "crea la campaña cuando esté listo")
                    sleep(poll)
                    waited += poll
    return done


def create_from_spec(spec: dict, account: dict | None, client: MetaAdsClient, verify: bool = True,
                     video_wait: float = 600) -> dict[str, Any]:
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
    spec = copy.deepcopy(spec)            # la subida de assets completa image_hash/video_id sin tocar el original
    try:
        # Assets primero: si una subida falla no queda ninguna campaña a medias en la cuenta.
        summary["uploaded_assets"] = upload_assets(client, act, spec["creatives"], video_wait=video_wait)
        summary["campaign_id"] = client.create_campaign(act, build_campaign_payload(spec))["id"]
        for a in spec["adsets"]:
            summary["adset_ids"][a["key"]] = client.create_adset(
                act, build_adset_payload(spec, a, summary["campaign_id"]))["id"]
        for c in spec["creatives"]:
            if c.get("format") != "CATALOG" and not (c.get("image_hash") or c.get("image_url") or c.get("video_id")):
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


def clone_ad_with_new_copy(client: MetaAdsClient, account_id: str, source_ad_id: str, copy: dict[str, str],
                           new_name: str, adset_id: str | None = None) -> dict[str, Any]:
    """Clona un anuncio reutilizando su MISMO asset (video/imagen) con copy nuevo → creatividad + anuncio en PAUSED.

    Es la forma estándar de testear hooks/textos sin producir nuevos videos: el asset ganador se mantiene y solo
    cambia el mensaje. Devuelve {"creative_id", "ad_id", "adset_id"}.
    """
    src = client.get(source_ad_id, fields="id,name,adset_id,creative{object_story_spec,url_tags}")
    creative = src.get("creative") or {}
    src_story = creative.get("object_story_spec") or {}
    if not src_story or creative.get("asset_feed_spec") or src_story.get("template_data"):
        raise MetaAPIError(f"El anuncio {source_ad_id} no es clonable con copy nuevo (publicación existente, dinámico, "
                           "catálogo o asset_feed_spec): crea la iteración desde el spec con su asset")
    # Se RECONSTRUYE la creatividad con los campos mínimos (no se reenvía lo leído): evita campos obsoletos
    # (instagram_actor_id), URLs temporales de fbcdn y combinaciones inválidas (image_url + image_hash).
    story: dict[str, Any] = {"page_id": src_story.get("page_id")}
    ig = src_story.get("instagram_user_id") or src_story.get("instagram_actor_id")
    if ig:
        story["instagram_user_id"] = ig
    if not story["page_id"]:
        raise MetaAPIError(f"El anuncio {source_ad_id} no tiene page_id en su creatividad")
    if "video_data" in src_story:
        vd_src = src_story["video_data"]
        vd: dict[str, Any] = {"video_id": vd_src.get("video_id"), "message": copy["primary_text"],
                              "title": copy["headline"], "call_to_action": vd_src.get("call_to_action")}
        if vd_src.get("image_hash"):
            vd["image_hash"] = vd_src["image_hash"]
        elif vd_src.get("image_url"):
            vd["image_url"] = vd_src["image_url"]
        else:
            raise MetaAPIError("El vídeo original no tiene miniatura (image_hash/image_url) reutilizable")
        if copy.get("description"):
            vd["link_description"] = copy["description"]
        story["video_data"] = {k: v for k, v in vd.items() if v}
    elif "link_data" in src_story and not src_story["link_data"].get("child_attachments"):
        ld_src = src_story["link_data"]
        ld: dict[str, Any] = {"link": ld_src.get("link"), "message": copy["primary_text"], "name": copy["headline"],
                              "call_to_action": ld_src.get("call_to_action")}
        if ld_src.get("image_hash"):
            ld["image_hash"] = ld_src["image_hash"]
        elif ld_src.get("picture"):
            ld["picture"] = ld_src["picture"]
        if copy.get("description"):
            ld["description"] = copy["description"]
        story["link_data"] = {k: v for k, v in ld.items() if v}
    else:
        raise MetaAPIError("Formato no soportado para clonar (solo vídeo o imagen simple; carrusel vía spec/MCP)")
    payload: dict[str, Any] = {"name": f"{new_name}_CR", "object_story_spec": story}
    if creative.get("url_tags"):
        payload["url_tags"] = creative["url_tags"]
    cid = client.create_creative(account_id, payload)["id"]
    target_adset = adset_id or src.get("adset_id")
    if not target_adset:
        raise MetaAPIError("No se pudo determinar el ad set del anuncio original")
    ad = client.create_ad(account_id, {"name": new_name, "adset_id": target_adset,
                                       "creative": {"creative_id": cid}, "status": "PAUSED"})
    return {"creative_id": cid, "ad_id": ad["id"], "adset_id": target_adset}
