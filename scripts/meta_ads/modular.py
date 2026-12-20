"""Fábrica de creatividades por piezas: GANCHO × DESARROLLO × CTA, prueba por fases y análisis por pieza.

Método (marcos públicos de Alex Hormozi sobre volumen creativo, aplicados — no se habla en su nombre):
  * Un anuncio de vídeo = gancho (0-5 s) + desarrollo (explicación, demostración, romper una creencia) + CTA.
  * Se graban muchos ganchos (30-50) y pocos desarrollos (3-5) y CTAs (2-3): 50 × 3 × 3 = 450 combinaciones.
  * El nombre de cada anuncio lleva sus piezas (`VID_H17_M2_C1_V1`), así cada métrica se atribuye a su pieza.
  * Se prueba por FASES para que el presupuesto alcance: primero ganchos (métrica barata: % que ve 3 s),
    luego desarrollos (clic) y por último CTAs (compra). Lo que gana pasa a ser el CONTROL y los retadores
    intentan batirlo.

No se inventan datos: los ganchos salen de la ficha del producto / la oferta o de los que escriba la persona,
y todo texto pasa el filtro de políticas. Todo lo que se crea nace en PAUSED.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from collections import defaultdict
from typing import Any

from .advanced import _z_crit, two_prop_p_value, wilson
from .ecom_creative import _hooks as _product_hooks
from .ecom_creative import _proof_line, angles_available
from .policy import is_clean

CODE_RE = re.compile(r"(?:^|_)H(\d{1,3})_M(\d{1,2})_C(\d{1,2})(?:_V(\d{1,2}))?(?=_|$)")
BODY_TYPES = ["DEMOSTRACION", "ROMPER_CREENCIA", "EDUCACION", "PRUEBA_SOCIAL", "COMPARATIVA", "OFERTA"]
MAX_ADS_PER_ADSET = 8           # el validador avisa por encima de 8: reparto más parejo de impresiones
MAX_HOOK_CHARS = 80             # ~5 s dicho en voz alta
DEFAULTS = {"cpm": 8.0, "ctr_pct": 1.0, "impressions_per_hook": 2000, "clicks_per_body": 150,
            "conversions_per_cta": 15, "top_hooks": 5, "top_combos": 2, "days": [4, 5, 7]}
# Muestra mínima por pieza antes de juzgarla
MIN_SAMPLE = {"hook": 1000, "body": 3000, "cta": 60}


class ModularError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------ nombres
def code(h: int, m: int, c: int, v: int = 1) -> str:
    return f"H{h:02d}_M{m}_C{c}_V{v}"


def parse_code(name: str) -> dict[str, str] | None:
    up = re.sub(r"[^A-Z0-9_]+", "_", str(name or "").upper())
    mt = CODE_RE.search(up)
    if not mt:
        return None
    return {"hook": f"H{int(mt.group(1)):02d}", "body": f"M{int(mt.group(2))}", "cta": f"C{int(mt.group(3))}",
            "version": f"V{int(mt.group(4) or 1)}"}


# ------------------------------------------------------------------------------------------------ ganchos
def _cap(s: str) -> str:
    s = " ".join(str(s or "").split())
    return s[:1].upper() + s[1:] if s else s


def _product_hook_pool(p: dict[str, Any]) -> list[tuple[str, str]]:
    """Ganchos con datos de la ficha: los de cada ángulo disponible + fórmulas neutras (sin afirmar nada que la
    ficha no diga)."""
    n, b = p["name"], p["benefit"]
    out: list[tuple[str, str]] = []
    for angle in angles_available(p):
        out += [(angle, h) for h in _product_hooks(p, angle)]
    generic = [
        ("EDUCACION", f"Cómo {b}"), ("DESEO", f"Si quieres {b}, mira esto"), ("DESEO", f"¿Y si pudieras {b}?"),
        ("DEMO", f"Esto es {n} y así se usa"), ("DEMO", f"{n} en 3 pasos"), ("DEMO", f"POV: acabas de recibir {n}"),
        ("EDUCACION", f"Guárdalo para luego: {b}"), ("OBJECION", f"Antes de comprar {n}, mira esto"),
        ("OBJECION", f"Lo que nadie te cuenta antes de comprar {n}"), ("EDUCACION", f"3 motivos para probar {n}"),
        ("ROMPER_CREENCIA", f"No necesitas gastar más para {b}"),
        ("ROMPER_CREENCIA", f"{_cap(b)} no tiene por qué ser complicado"),
    ]
    if p.get("price") not in (None, ""):
        price = (f"{float(p['price']):.2f}".replace(".", ",").replace(",00", "") + " €"
                 if isinstance(p["price"], (int, float)) else str(p["price"]))
        generic.append(("OBJECION", f"{n} por {price}: ¿merece la pena?"))
    if p.get("guarantee"):
        generic.append(("OBJECION", f"{n}, con {str(p['guarantee'])[:1].lower() + str(p['guarantee'])[1:]}"))
    return out + generic


def _offer_hook_pool(offer: dict[str, Any], n: int) -> list[tuple[str, str]]:
    from .hormozi import hooks as offer_hooks
    return [(h["angle"], h["hook"]) for h in offer_hooks(offer, n)]


def build_matrix(m: dict[str, Any]) -> dict[str, Any]:
    """Matriz de piezas desde `templates/matriz-modular.json`: ganchos (manuales + generados), desarrollos y CTAs."""
    if not isinstance(m, dict):
        raise ModularError("La matriz debe ser un objeto JSON")
    product = m.get("product") if isinstance(m.get("product"), dict) else None
    offer = m.get("offer") if isinstance(m.get("offer"), dict) else None
    if product:
        for k in ("name", "benefit"):
            if not str(product.get(k) or "").strip():
                raise ModularError(f"product.{k} es obligatorio")
    target = int(m.get("target_hooks") or 50)
    if not 3 <= target <= 99:
        raise ModularError("target_hooks debe estar entre 3 y 99")
    warnings: list[str] = []
    pool: list[tuple[str, str, str]] = []           # (origen, ángulo, texto)
    for h in m.get("hooks") or []:
        if isinstance(h, str):
            pool.append(("manual", "MANUAL", h))
        elif isinstance(h, dict) and h.get("text"):
            pool.append(("manual", str(h.get("angle") or "MANUAL").upper(), str(h["text"])))
    if product:
        pool += [("ficha", a, t) for a, t in _product_hook_pool(product)]
    if offer:
        pool += [("oferta", a, t) for a, t in _offer_hook_pool(offer, target)]
    hooks, seen, rejected = [], set(), 0
    for origin, angle, text in pool:
        t = _cap(text.strip(" :"))
        k = t.lower()
        if len(t) < 6 or k in seen or (origin != "manual" and len(t) > MAX_HOOK_CHARS):
            continue                       # un gancho se dice en ≤ 5 s: los generados largos no sirven
        seen.add(k)
        if not is_clean(t):
            rejected += 1
            continue
        if len(hooks) >= target:
            break
        hooks.append({"id": f"H{len(hooks) + 1:02d}", "angle": angle, "text": t[:125], "origin": origin})
    if rejected:
        warnings.append(f"{rejected} ganchos descartados por riesgo de políticas de Meta")
    if len(hooks) < target:
        warnings.append(f"Solo hay {len(hooks)} ganchos con datos reales (objetivo {target}). Escribe más en «hooks» "
                        "(frases que digas tú a cámara): el sistema no inventa reseñas, cifras ni testimonios.")
    if len(hooks) < 3:
        raise ModularError("Hacen falta al menos 3 ganchos: añade «hooks», «product» o «offer» a la matriz")
    bodies = _bodies(m, product, offer)
    ctas = _ctas(m, product, offer)
    angles = defaultdict(int)
    for h in hooks:
        angles[h["angle"]] += 1
    return {"hooks": hooks, "bodies": bodies, "ctas": ctas,
            "combinations": len(hooks) * len(bodies) * len(ctas),
            "angles": dict(sorted(angles.items(), key=lambda x: -x[1])), "warnings": warnings,
            "recording_plan": recording_plan(hooks, bodies, ctas)}


def _bodies(m: dict, product: dict | None, offer: dict | None) -> list[dict[str, str]]:
    manual = [b for b in (m.get("bodies") or []) if isinstance(b, (dict, str))]
    out: list[dict[str, str]] = []
    for b in manual:
        if isinstance(b, str):
            b = {"type": "MANUAL", "outline": b}
        if b.get("outline") and is_clean(b["outline"]):
            out.append({"id": f"M{len(out) + 1}", "type": str(b.get("type") or "MANUAL").upper(),
                        "outline": str(b["outline"])[:600]})
    src = product or {}
    name = src.get("name") or (offer or {}).get("dream_outcome") or "el producto"
    benefit = src.get("benefit") or (offer or {}).get("dream_outcome") or ""
    mech = src.get("differentiator") or (offer or {}).get("mechanism") or ""
    proof = _proof_line(src) if product else str((offer or {}).get("proof") or "")
    auto = {
        "DEMOSTRACION": f"5-20 s · {name} en uso real, plano a plano: cómo se usa y qué cambia"
                        + (f" ({mech})" if mech else "") + ". Sin cortes de logo; subtítulos.",
        "ROMPER_CREENCIA": "5-20 s · La creencia que frena la compra («es caro», «no es para mí», «ya lo probé y no "
                           "funcionó») → por qué no es así"
                           + (f": {mech}" if mech else "") + ". Una sola idea, sin promesas absolutas.",
        "EDUCACION": f"5-20 s · Enseña algo útil sobre cómo {benefit} y presenta {name} como la forma fácil de hacerlo.",
        "PRUEBA_SOCIAL": f"5-20 s · Reseñas y clientes reales: {proof}. Capturas o vídeos con permiso." if proof else "",
        "COMPARATIVA": f"5-20 s · {name} frente a la alternativa habitual: {mech}. Compara hechos, no marcas ajenas."
                       if mech else "",
        "OFERTA": f"5-20 s · Qué recibe exactamente y por qué ahora: {src.get('offer') or (offer or {}).get('guarantee')}."
                  if (src.get("offer") or (offer or {}).get("guarantee")) else "",
    }
    if out or not (product or offer):     # los de la persona mandan; sin ficha ni oferta no hay nada que contar
        if not out:
            raise ModularError("Sin desarrollos: añade «bodies» o una ficha de producto / oferta")
        return out
    wanted = [str(t).upper() for t in (m.get("body_types") or ["DEMOSTRACION", "ROMPER_CREENCIA", "EDUCACION"])]
    for t in wanted:
        if len(out) >= int(m.get("max_bodies") or 5):
            break
        text = auto.get(t, "")
        if text and is_clean(text) and t not in {b["type"] for b in out}:
            out.append({"id": f"M{len(out) + 1}", "type": t, "outline": text})
    if not out:
        raise ModularError("Sin desarrollos: añade «bodies» o una ficha de producto")
    return out


def _ctas(m: dict, product: dict | None, offer: dict | None) -> list[dict[str, str]]:
    sales = str(m.get("business_type") or ("sales" if product else "leads")).lower() != "leads"
    button = "SHOP_NOW" if sales else "SIGN_UP"
    out: list[dict[str, str]] = []
    for c in m.get("ctas") or []:
        if isinstance(c, str):
            c = {"text": c}
        if isinstance(c, dict) and c.get("text") and is_clean(c["text"]):
            out.append({"id": f"C{len(out) + 1}", "text": str(c["text"])[:120],
                        "button": str(c.get("button") or button).upper()})
    if out:
        return out
    src = product or {}
    auto = []
    if src.get("offer"):
        auto.append(f"{src['offer']}: pídelo hoy en la web")
    if src.get("guarantee") or (offer or {}).get("guarantee"):
        auto.append(f"Pruébalo sin riesgo: {src.get('guarantee') or offer.get('guarantee')}")
    auto.append("Descúbrelo en nuestra web" if sales else "Déjanos tus datos y te llamamos")
    for t in auto:
        if len(out) >= int(m.get("max_ctas") or 3):
            break
        if is_clean(t) and t.lower() not in {c["text"].lower() for c in out}:
            out.append({"id": f"C{len(out) + 1}", "text": t, "button": button})
    return out


def recording_plan(hooks: list[dict], bodies: list[dict], ctas: list[dict]) -> list[str]:
    return [
        f"Sesión única de grabación: {len(hooks)} ganchos (0-5 s cada uno, misma luz y plano para que solo cambie la "
        "frase), luego cada desarrollo y cada CTA por separado.",
        "Formato 9:16, primer plano, producto en mano en el primer segundo, subtítulos grandes; sin intro de logo.",
        "Archivos: H01.mp4…, M1.mp4…, C1.mp4… → el montaje es concatenar gancho + desarrollo + CTA "
        "(p. ej. ffmpeg concat o una plantilla del editor); el nombre del anuncio repite el código (H07_M2_C1_V1).",
        "V2 de un gancho = misma frase con otro fondo, plano o persona (para batir al control sin cambiar el mensaje).",
    ]


# ------------------------------------------------------------------------------------------------ fases
def phase_plan(n_hooks: int, n_bodies: int, n_ctas: int, target_cpa: float | None, cpm: float | None = None,
               ctr_pct: float | None = None, settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Presupuesto y reglas de cada fase. Las cifras de CPM/CTR por defecto son SUPUESTOS hasta medir la cuenta."""
    s = {**DEFAULTS, **{k: v for k, v in (settings or {}).items() if k in DEFAULTS and v is not None}}
    assumptions = []
    if not cpm:
        assumptions.append(f"CPM supuesto {s['cpm']:.2f} (usa el de tu cuenta: informe → KPIs)")
    if not ctr_pct:
        assumptions.append(f"CTR de enlace supuesto {s['ctr_pct']} % (usa el de tu cuenta)")
    cpm = float(cpm or s["cpm"])
    ctr = float(ctr_pct or s["ctr_pct"]) / 100
    if cpm <= 0 or not 0 < ctr < 1:
        raise ModularError("cpm debe ser > 0 y ctr_pct entre 0 y 100")
    top_h, top_c = min(int(s["top_hooks"]), n_hooks), int(s["top_combos"])
    d1, d2, d3 = (list(s["days"]) + [4, 5, 7])[:3]
    p1_budget = n_hooks * s["impressions_per_hook"] * cpm / 1000
    p2_budget = n_bodies * s["clicks_per_body"] / ctr * cpm / 1000
    phases = [
        {"phase": 1, "name": "Ganchos", "ads": n_hooks, "combo": f"{n_hooks} ganchos × M1 × C1",
         "adsets": math.ceil(n_hooks / MAX_ADS_PER_ADSET), "days": d1, "budget": round(p1_budget, 2),
         "daily_budget": round(p1_budget / d1, 2), "metric": "% que ve 3 s (hook rate)",
         "sample": f"≥ {MIN_SAMPLE['hook']} impresiones por gancho (objetivo {s['impressions_per_hook']})",
         "decision": f"Pasan los {top_h} ganchos con mayor límite inferior de confianza; los «peores» "
                     "con significancia se descartan"},
        {"phase": 2, "name": "Desarrollos", "ads": top_h * n_bodies, "combo": f"top {top_h} ganchos × {n_bodies} × C1",
         "adsets": math.ceil(top_h * n_bodies / MAX_ADS_PER_ADSET), "days": d2, "budget": round(p2_budget, 2),
         "daily_budget": round(p2_budget / d2, 2), "metric": "CTR de enlace (y % que sigue viendo)",
         "sample": f"≥ {s['clicks_per_body']} clics por desarrollo", "decision": "Gana el desarrollo con CTR "
                                                                                "significativamente mejor"},
    ]
    if target_cpa:
        p3_budget = n_ctas * s["conversions_per_cta"] * float(target_cpa)
        phases.append({"phase": 3, "name": "CTA", "ads": top_c * n_ctas, "combo": f"top {top_c} (gancho+desarrollo) "
                       f"× {n_ctas} CTAs", "adsets": 1, "days": d3, "budget": round(p3_budget, 2),
                       "daily_budget": round(p3_budget / d3, 2), "metric": "Conversión tras el clic y coste por compra",
                       "sample": f"≥ {s['conversions_per_cta']} compras por CTA",
                       "decision": "El ganador (gancho + desarrollo + CTA) pasa a ser el CONTROL de escalado"})
    else:
        assumptions.append("Sin CPA objetivo no se presupuesta la fase 3 (CTA): indica target_cpa o la economía")
    total = sum(p["budget"] for p in phases)
    full = n_hooks * n_bodies * n_ctas
    out = {"phases": phases, "total_budget": round(total, 2), "full_grid_ads": full,
           "tested_ads": sum(p["ads"] for p in phases), "assumptions": assumptions,
           "rules": [
               "Cada fase va en su propia campaña de TEST (presupuesto por conjunto, ≤ 8 anuncios por conjunto) "
               "creada EN PAUSA; activarla es una decisión humana.",
               "No juzgues una pieza antes de su muestra mínima; el sistema marca «Datos insuficientes».",
               "Si Meta no reparte impresiones a algunos anuncios de un conjunto, muévelos a otro conjunto en la "
               "siguiente tanda (no los des por perdedores).",
               "Optimiza siempre al evento real (compra / lead): el gancho se mide con hook rate, pero la entrega "
               "busca compradores.",
           ]}
    if target_cpa:
        full_cost = full * s["conversions_per_cta"] * float(target_cpa)
        out["full_grid_cost"] = round(full_cost, 2)
        out["savings_note"] = (f"Probar las {full} combinaciones hasta {s['conversions_per_cta']} compras cada una "
                               f"costaría ~{full_cost:,.0f}; por fases ~{total:,.0f}.".replace(",", "."))
    return out


# ------------------------------------------------------------------------------------------------ specs
def phase_spec(m: dict[str, Any], matrix: dict[str, Any], phase: int, plan: dict[str, Any],
               winners: dict[str, list[str]] | None = None, today: dt.date | None = None) -> dict[str, Any]:
    """Campaign spec de la fase (todo en PAUSED). `winners`: {"hooks": [...], "bodies": [...], "ctas": [...]}"""
    today = today or dt.date.today()
    st = m.get("settings") or {}
    sales = str(m.get("business_type") or "sales").lower() != "leads"
    winners = winners or {}
    hooks = {h["id"]: h for h in matrix["hooks"]}
    bodies = {b["id"]: b for b in matrix["bodies"]}
    ctas = {c["id"]: c for c in matrix["ctas"]}

    def pick(kind: str, pool: dict, n: int | None = None) -> list[str]:
        ids = [str(x).upper() for x in winners.get(kind) or []]
        ids = [i if i in pool else re.sub(r"^H(\d)$", r"H0\1", i) for i in ids]
        bad = [i for i in ids if i not in pool]
        if bad:
            raise ModularError(f"{kind}: {', '.join(bad)} no existen en la matriz")
        return ids or list(pool)[: n or len(pool)]

    ph = next((p for p in plan["phases"] if p["phase"] == phase), None)
    if ph is None:
        raise ModularError(f"La fase {phase} no está en el plan (¿falta target_cpa para la fase 3?)")
    if phase == 1:
        combos = [(h, "M1", "C1") for h in hooks]
    elif phase == 2:
        if not winners.get("hooks"):
            raise ModularError("Fase 2 necesita los ganchos ganadores de la fase 1 (--hooks H03,H17…)")
        combos = [(h, b, "C1") for h in pick("hooks", hooks) for b in bodies]
    elif phase == 3:
        hs, bs = pick("hooks", hooks), pick("bodies", bodies)
        if not (winners.get("hooks") and winners.get("bodies")):
            raise ModularError("Fase 3 necesita ganchos y desarrollos ganadores (--hooks … --bodies …)")
        pairs = list(zip(hs, bs)) if len(hs) == len(bs) else [(h, bs[0]) for h in hs]
        combos = [(h, b, c) for h, b in pairs[: max(1, int((m.get("settings") or {}).get("top_combos") or 2))]
                  for c in ctas]
    else:
        raise ModularError("phase debe ser 1, 2 o 3")
    market = re.sub(r"[^A-Z]", "", str(st.get("country") or "ES").upper())[:2] or "ES"
    prod = re.sub(r"[^A-Z0-9]", "", str((m.get("product") or {}).get("name") or st.get("product") or "X").upper())[:12]
    date = today.strftime("%Y%m%d")
    link = str(st.get("link") or (m.get("product") or {}).get("link") or "https://")
    n_sets = math.ceil(len(combos) / MAX_ADS_PER_ADSET)
    per_set = math.floor(ph["daily_budget"] / n_sets * 100) / 100
    event = "PURCHASE" if sales else "LEAD"
    adsets, creatives, ads = [], [], []
    for i in range(n_sets):
        key = f"as{i + 1}"
        adsets.append({
            "key": key, "name": f"TEST_{market}_BROAD_F{phase}{['GANCHOS', 'DESARROLLOS', 'CTA'][phase - 1]}_{i + 1}_{date}",
            "status": "PAUSED", "stage": "TEST", "optimization_goal": "OFFSITE_CONVERSIONS", "billing_event": "IMPRESSIONS",
            "promoted_object": {"pixel_id": str(st.get("pixel_id") or ""), "custom_event_type": event},
            "targeting": {"geo_locations": {"countries": [market]}, "age_min": 18,
                          "targeting_automation": {"advantage_audience": 1}},
            "daily_budget": per_set, "bid_strategy": "LOWEST_COST_WITHOUT_CAP"})
    for j, (h, b, c) in enumerate(combos):
        cd = code(int(h[1:]), int(b[1:]), int(c[1:]))
        hk, bd, ct = hooks[h], bodies[b], ctas[c]
        ck = f"c{j + 1}"
        creatives.append({
            "key": ck, "name": f"VID_{cd}", "format": "VIDEO_REEL", "angle": hk["angle"], "hook": hk["text"],
            "primary_text": f"{hk['text']}\n\n{ct['text']}", "headline": str((m.get("product") or {}).get("name")
                                                                             or st.get("headline") or hk["text"])[:40],
            "description": "", "cta": ct["button"], "link": link,
            "url_tags": "utm_source=meta&utm_medium=paid_social&utm_campaign={{campaign.name}}&utm_content={{ad.name}}",
            "asset_brief": f"Montar {h}.mp4 + {b}.mp4 + {c}.mp4 · {bd['type']}: {bd['outline'][:160]}"})
        ads.append({"name": f"AD_{cd}", "adset_key": f"as{j // MAX_ADS_PER_ADSET + 1}", "creative_key": ck,
                    "status": "PAUSED"})
    return {
        "meta": {"brief_ref": f"matriz modular fase {phase}", "currency": st.get("currency", "EUR"),
                 "approved_budget_daily": round(per_set * n_sets, 2),
                 "notes": f"Fase {phase} ({ph['name']}): {ph['combo']}. Métrica: {ph['metric']}. Sube los vídeos "
                          "montados (video_file_url o video_id) antes de crear."},
        "account_id": st.get("account_id", "act_0"), "page_id": st.get("page_id", ""),
        "instagram_actor_id": st.get("instagram_actor_id", ""), "pixel_id": str(st.get("pixel_id") or ""),
        "kpi": {"type": "CPA", "target_cpa": st.get("target_cpa")},
        "campaign": {"name": f"{'SALES' if sales else 'LEADS'}_TEST_{market}_{prod}_F{phase}_{date}",
                     "objective": "OUTCOME_SALES" if sales else "OUTCOME_LEADS", "status": "PAUSED",
                     "special_ad_categories": [], "buying_type": "AUCTION"},
        "adsets": adsets, "creatives": creatives, "ads": ads,
    }


# ------------------------------------------------------------------------------------------------ análisis
_DIM = {"hook": ("video_3s", "impressions", "hook rate"), "body": ("link_clicks", "impressions", "CTR de enlace"),
        "cta": ("conversions", "link_clicks", "conversión tras el clic")}


def module_report(items: list[dict[str, Any]], level: float = 0.95, top_hooks: int = 5) -> dict[str, Any] | None:
    """Agrega los anuncios por pieza (gancho, desarrollo, CTA) y declara ganadores con significancia (Holm).

    `items`: anuncios del análisis (r.metrics()). Devuelve None si ningún anuncio usa la nomenclatura modular."""
    coded = [(parse_code(i.get("name", "")), i) for i in items]
    coded = [(c, i) for c, i in coded if c]
    if not coded:
        return None
    z, alpha = _z_crit(level), 1 - level
    has_video = sum(i.get("video_3s") or 0 for _, i in coded) > 0
    dims: dict[str, Any] = {}
    for dim, (num_k, den_k, label) in _DIM.items():
        if dim == "hook" and not has_video:
            num_k, den_k, label = "link_clicks", "impressions", "CTR de enlace (sin datos de vídeo)"
        groups: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for c, i in coded:
            g = groups[c[dim]]
            g["ads"] += 1
            for k in ("spend", "impressions", "video_3s", "thruplays", "link_clicks", "conversions", "conversion_value"):
                g[k] += float(i.get(k) or 0)
        # Referencia = la pieza MEDIANA (por tasa) con muestra suficiente. Comparar con «el resto» falla: las piezas
        # que ya ganaron acumulan mucha más muestra en fases posteriores y todo lo normal parecería perdedor.
        valid = sorted(((min(g[num_k], g[den_k]) / g[den_k], k) for k, g in groups.items()
                        if g[den_k] >= MIN_SAMPLE[dim]), key=lambda t: t[0])
        med_key = valid[len(valid) // 2][1] if valid else None
        ref_n = groups[med_key][den_k] if med_key else 0.0
        ref_x = min(groups[med_key][num_k], ref_n) if med_key else 0.0
        rows, tested = [], []
        for key, g in groups.items():
            n, x = g[den_k], min(g[num_k], g[den_k])
            row = {"id": key, "ads": int(g["ads"]), "spend": round(g["spend"], 2), "impressions": int(g["impressions"]),
                   "rate_pct": round(x / n * 100, 3) if n else None, "ci_low_pct": None, "p_adjusted": None,
                   "hook_rate_pct": round(g["video_3s"] / g["impressions"] * 100, 2) if g["impressions"] and g["video_3s"] else None,
                   "hold_rate_pct": round(g["thruplays"] / g["video_3s"] * 100, 2) if g["video_3s"] and g["thruplays"] else None,
                   "ctr_pct": round(g["link_clicks"] / g["impressions"] * 100, 3) if g["impressions"] else None,
                   "conversions": g["conversions"],
                   "cpa": round(g["spend"] / g["conversions"], 2) if g["conversions"] else None,
                   "roas": round(g["conversion_value"] / g["spend"], 2) if g["spend"] and g["conversion_value"] else None}
            if n < MIN_SAMPLE[dim]:
                row["verdict"] = "Datos insuficientes"
                rows.append(row)
                continue
            lo, _ = wilson(x, n, z)
            row["ci_low_pct"] = round(lo * 100, 3)
            if len(valid) < 2:
                row["verdict"] = "Sin comparación"
                rows.append(row)
                continue
            if len(valid) <= 3:          # pocas variantes: contra el resto agrupado (la mediana sería una rival)
                rn = sum(groups[k][den_k] for _, k in valid if k != key)
                rx = sum(min(groups[k][num_k], groups[k][den_k]) for _, k in valid if k != key)
                row["reference"] = "resto"
            else:
                if key == med_key:
                    row.update(verdict="No concluyente", reference="mediana")
                    rows.append(row)
                    continue
                rn, rx = ref_n, ref_x
                row["reference"] = med_key
            row["rest_rate_pct"] = round(rx / rn * 100, 3)
            row["p_value"] = two_prop_p_value(x, n, rx, rn)
            rows.append(row)
            if row["p_value"] is not None:
                tested.append(row)
        m = len(tested)
        running = 0.0
        for rank, r in enumerate(sorted(tested, key=lambda r: r["p_value"])):
            running = max(running, min(1.0, r["p_value"] * (m - rank)))
            r["p_adjusted"] = round(running, 4)
        for r in rows:
            if "verdict" in r:
                continue
            if r["p_adjusted"] is not None and r["p_adjusted"] < alpha and r.get("rest_rate_pct") is not None:
                r["verdict"] = "GANADOR" if r["rate_pct"] > r["rest_rate_pct"] else "PERDEDOR"
            else:
                r["verdict"] = "No concluyente"
            r.pop("p_value", None)
        order = {"GANADOR": 0, "No concluyente": 1, "Sin comparación": 1, "PERDEDOR": 2, "Datos insuficientes": 3}
        rows.sort(key=lambda r: (order[r["verdict"]], -(r["ci_low_pct"] if r["ci_low_pct"] is not None else -1)))
        # Mejores: primero los GANADORES; solo si hay menos de 3 se completa con los no concluyentes de mayor mínimo
        ranked = sorted((r for r in rows if r["ci_low_pct"] is not None and r["verdict"] != "PERDEDOR"),
                        key=lambda r: (r["verdict"] != "GANADOR", -r["ci_low_pct"]))
        n_win = sum(1 for r in ranked if r["verdict"] == "GANADOR")
        if n_win >= 3:
            ranked = ranked[:n_win]
        dims[dim] = {"metric": label, "rows": rows, "tested": m,
                     "insufficient": sum(1 for r in rows if r["verdict"] == "Datos insuficientes"),
                     "top": [r["id"] for r in ranked[: top_hooks if dim == "hook" else 2]]}
    # Control: mejor anuncio completo con muestra de compras
    full = [(c, i) for c, i in coded if (i.get("conversions") or 0) >= 10]
    control = None
    if full:
        c, i = min(full, key=lambda ci: ci[1]["spend"] / ci[1]["conversions"])
        control = {"name": i["name"], "code": f"{c['hook']}_{c['body']}_{c['cta']}_{c['version']}",
                   "cpa": round(i["spend"] / i["conversions"], 2), "conversions": i["conversions"],
                   "roas": round(i["conversion_value"] / i["spend"], 2) if i.get("conversion_value") and i["spend"] else None}
    return {"ads": len(coded), "level": level, "correction": "Holm-Bonferroni", "dimensions": dims,
            "control": control, "next_steps": _next_steps(dims, control)}


def _next_steps(dims: dict[str, Any], control: dict | None) -> list[str]:
    h, b, c = dims["hook"], dims["body"], dims["cta"]
    steps = []
    body_won = any(r["verdict"] == "GANADOR" for r in b["rows"])
    if h["top"] and len(h["top"]) >= min(3, len(h["rows"])) and not body_won:
        steps.append(f"Fase 2: combina los ganchos {', '.join(h['top'])} con todos los desarrollos "
                     f"(metaads modular specs matriz.json --phase 2 --hooks {','.join(h['top'])})")
    elif h["insufficient"]:
        steps.append(f"Fase 1 en curso: {h['insufficient']} ganchos aún sin muestra mínima ({MIN_SAMPLE['hook']} impresiones)")
    losers = [r["id"] for r in h["rows"] if r["verdict"] == "PERDEDOR"]
    if losers:
        steps.append(f"Descarta los ganchos {', '.join(losers[:10])} (peores con significancia)")
    if b["top"] and body_won:
        steps.append(f"Fase 3: desarrollo {b['top'][0]} con los mejores ganchos y todos los CTAs "
                     f"(--phase 3 --hooks {','.join(h['top'][:2])} --bodies {b['top'][0]})")
    if c["top"] and any(r["verdict"] == "GANADOR" for r in c["rows"]):
        steps.append(f"CTA ganador: {c['top'][0]}: úsalo en todos los anuncios nuevos")
    if control:
        steps.append(f"Control actual: {control['name']} (CPA {control['cpa']}). Retadores: el mismo gancho en V2 "
                     "(otro fondo/plano) y ganchos nuevos del ángulo ganador; solo lo sustituye quien lo bata con "
                     "significancia (propuesta para aprobar).")
    return steps or ["Aún no hay piezas con muestra suficiente: deja correr la fase actual"]
