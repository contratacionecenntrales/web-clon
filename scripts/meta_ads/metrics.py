"""Normalización de filas de insights de Meta y cálculo de métricas.

Acepta filas tal como las devuelve la Marketing API / MCP (`actions` como lista de
{action_type, value}) o filas ya planas (export CSV con columnas numéricas).
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Iterable

# Alias de action_type por evento de conversión. El primero que aparezca gana (sin sumar duplicados).
CONVERSION_ALIASES: dict[str, list[str]] = {
    "purchase": ["omni_purchase", "purchase", "offsite_conversion.fb_pixel_purchase", "onsite_web_purchase"],
    "lead": ["lead", "onsite_conversion.lead_grouped", "offsite_conversion.fb_pixel_lead", "leadgen_grouped"],
    "complete_registration": ["complete_registration", "offsite_conversion.fb_pixel_complete_registration"],
    "add_to_cart": ["omni_add_to_cart", "add_to_cart", "offsite_conversion.fb_pixel_add_to_cart"],
    "initiate_checkout": ["omni_initiated_checkout", "initiate_checkout",
                          "offsite_conversion.fb_pixel_initiate_checkout"],
    "messaging": ["onsite_conversion.messaging_conversation_started_7d"],
    "schedule": ["schedule", "offsite_conversion.fb_pixel_custom.schedule"],
}
VIDEO_3S_TYPES = ["video_view"]


def _num(v: Any) -> float:
    if v is None or v == "":
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        return 0.0


def _action_map(items: Any) -> dict[str, float]:
    out: dict[str, float] = {}
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and "action_type" in it:
                out[it["action_type"]] = out.get(it["action_type"], 0.0) + _num(it.get("value"))
    return out


def _pick(amap: dict[str, float], aliases: Iterable[str]) -> float:
    for a in aliases:
        if a in amap:
            return amap[a]
    return 0.0


def _sum_video(items: Any) -> float:
    return sum(_num(it.get("value")) for it in items or [] if isinstance(it, dict))


@dataclass
class Row:
    level: str = "ad"
    id: str = ""
    name: str = ""
    campaign_id: str = ""
    campaign_name: str = ""
    adset_id: str = ""
    adset_name: str = ""
    status: str = ""
    date: str = ""
    spend: float = 0.0
    impressions: float = 0.0
    reach: float = 0.0
    link_clicks: float = 0.0
    conversions: float = 0.0
    conversion_value: float = 0.0
    video_3s: float = 0.0
    thruplays: float = 0.0
    extra: dict = field(default_factory=dict)

    # ---- métricas derivadas -------------------------------------------------
    @property
    def frequency(self) -> float:
        return self.impressions / self.reach if self.reach else 0.0

    @property
    def cpm(self) -> float:
        return self.spend / self.impressions * 1000 if self.impressions else 0.0

    @property
    def ctr_link(self) -> float:  # %
        return self.link_clicks / self.impressions * 100 if self.impressions else 0.0

    @property
    def cpc_link(self) -> float:
        return self.spend / self.link_clicks if self.link_clicks else 0.0

    @property
    def cpa(self) -> float | None:
        return self.spend / self.conversions if self.conversions else None

    @property
    def roas(self) -> float | None:
        return self.conversion_value / self.spend if self.spend and self.conversion_value else None

    @property
    def cvr(self) -> float:  # % conversiones / link clicks
        return self.conversions / self.link_clicks * 100 if self.link_clicks else 0.0

    @property
    def hook_rate(self) -> float | None:  # %
        return self.video_3s / self.impressions * 100 if self.video_3s and self.impressions else None

    @property
    def hold_rate(self) -> float | None:  # %
        return self.thruplays / self.video_3s * 100 if self.video_3s and self.thruplays else None

    def metrics(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("extra")
        for k in ("frequency", "cpm", "ctr_link", "cpc_link", "cpa", "roas", "cvr", "hook_rate", "hold_rate"):
            v = getattr(self, k)
            d[k] = round(v, 4) if isinstance(v, float) else v
        return d


def normalize(raw: dict[str, Any], conversion_event: str = "purchase", level: str | None = None) -> Row:
    """Convierte una fila cruda de insights (API/MCP/CSV) en Row."""
    aliases = CONVERSION_ALIASES.get(conversion_event, [conversion_event])
    actions = _action_map(raw.get("actions"))
    values = _action_map(raw.get("action_values"))

    lvl = level or raw.get("level") or (
        "ad" if raw.get("ad_id") else "adset" if raw.get("adset_id") else "campaign"
    )
    oid = raw.get(f"{lvl}_id") or raw.get("id") or ""
    oname = raw.get(f"{lvl}_name") or raw.get("name") or ""

    conversions = _pick(actions, aliases) if actions else _num(raw.get("conversions"))
    conv_value = _pick(values, aliases) if values else _num(raw.get("conversion_value"))
    if not conv_value and isinstance(raw.get("purchase_roas"), list) and conversion_event == "purchase":
        roas = _pick(_action_map(raw["purchase_roas"]), aliases)
        conv_value = roas * _num(raw.get("spend"))

    # action_type "video_view" = reproducciones de 3 s. (video_play_actions son arranques, no se usan para hook rate.)
    video_3s = (_pick(actions, VIDEO_3S_TYPES) if actions else 0.0) or _num(raw.get("video_3s"))
    thru = _sum_video(raw.get("video_thruplay_watched_actions")) if isinstance(
        raw.get("video_thruplay_watched_actions"), list) else _num(raw.get("thruplays"))

    return Row(
        level=lvl, id=str(oid), name=str(oname),
        campaign_id=str(raw.get("campaign_id", "")), campaign_name=str(raw.get("campaign_name", "")),
        adset_id=str(raw.get("adset_id", "")), adset_name=str(raw.get("adset_name", "")),
        status=str(raw.get("effective_status") or raw.get("status") or ""),
        date=str(raw.get("date_start", "")),
        spend=_num(raw.get("spend")), impressions=_num(raw.get("impressions")), reach=_num(raw.get("reach")),
        link_clicks=_num(raw.get("inline_link_clicks", raw.get("link_clicks"))),
        conversions=conversions, conversion_value=conv_value,
        video_3s=video_3s, thruplays=thru,
    )


def aggregate(rows: Iterable[Row], key: str = "id") -> list[Row]:
    """Agrega filas (p. ej. diarias) por objeto. Reach se suma (aprox.: Meta deduplica, la suma lo sobreestima)."""
    acc: dict[str, Row] = {}
    for r in rows:
        k = getattr(r, key)
        if k not in acc:
            acc[k] = Row(level=r.level, id=r.id, name=r.name, campaign_id=r.campaign_id,
                         campaign_name=r.campaign_name, adset_id=r.adset_id, adset_name=r.adset_name,
                         status=r.status)
        a = acc[k]
        for f in ("spend", "impressions", "reach", "link_clicks", "conversions", "conversion_value",
                  "video_3s", "thruplays"):
            setattr(a, f, getattr(a, f) + getattr(r, f))
    return list(acc.values())


def totals(rows: Iterable[Row]) -> Row:
    t = Row(level="account", id="total", name="Total cuenta")
    for r in rows:
        for f in ("spend", "impressions", "reach", "link_clicks", "conversions", "conversion_value",
                  "video_3s", "thruplays"):
            setattr(t, f, getattr(t, f) + getattr(r, f))
    return t


def pct_change(new: float | None, old: float | None) -> float | None:
    if new is None or old in (None, 0):
        return None
    return (new - old) / old * 100
