"""Creatividades de producto para ecommerce: ángulos que venden en Meta, hooks, textos y guiones listos.

Entrada: la ficha del producto (no se inventa nada: sin reseñas no hay ángulo de reseñas, sin stock limitado
real no hay escasez). Cada texto pasa por el filtro de políticas (`policy.scan`): lo que tenga riesgo se descarta.

Ficha (`product`):
  name*            Nombre del producto
  benefit*         Resultado principal en positivo y sin promesas médicas («trabajar sentado con la espalda recta»)
  audience         Para quién, sin atributos personales («quien pasa horas frente al ordenador»)
  differentiator   Qué lo hace distinto (material, mecanismo, diseño)
  price            Precio (texto o número)
  offer            Oferta vigente REAL («Envío gratis desde 50 €», «2.ª unidad −30 %»)
  guarantee        Garantía REAL («30 días de prueba»)
  proof            {"rating": 4.8, "reviews": 1200, "units_sold": 20000, "quote": "…", "press": "…"}
  founder_reason   Por qué existe la marca (ángulo FUNDADOR)
  scarcity         Escasez REAL y verificable («Edición limitada de 500 uds.»). Sin esto no hay ángulo de escasez.
  gift             true si es buen regalo (ángulo REGALO)
"""
from __future__ import annotations

from typing import Any

from .policy import is_clean

ECOM_ANGLES = ["DEMO", "PROBLEMA_SOLUCION", "RESENAS", "COMPARATIVA", "UNBOXING", "OFERTA", "REGALO", "FUNDADOR",
               "ESCASEZ"]
# Qué datos REALES necesita cada ángulo (si faltan, el ángulo no se genera)
NEEDS = {"RESENAS": ("proof",), "COMPARATIVA": ("differentiator",), "OFERTA": ("offer",), "REGALO": ("gift",),
         "FUNDADOR": ("founder_reason",), "ESCASEZ": ("scarcity",), "PROBLEMA_SOLUCION": ("audience",)}
FORMAT_BY_ANGLE = {"DEMO": "VIDEO_REEL", "PROBLEMA_SOLUCION": "VIDEO_REEL", "RESENAS": "UGC", "COMPARATIVA": "IMAGE",
                   "UNBOXING": "UGC", "OFERTA": "IMAGE", "REGALO": "IMAGE", "FUNDADOR": "VIDEO_REEL",
                   "ESCASEZ": "IMAGE"}


def _proof_line(p: dict[str, Any]) -> str:
    pr = p.get("proof") or {}
    bits = []
    if pr.get("rating") and pr.get("reviews"):
        rating = str(pr["rating"]).replace(".", ",")
        bits.append(f"{rating}★ en " + f"{int(pr['reviews']):,}".replace(",", ".") + " reseñas")
    if pr.get("units_sold"):
        bits.append(f"más de {int(pr['units_sold']):,} unidades vendidas".replace(",", "."))
    if pr.get("press"):
        bits.append(f"visto en {pr['press']}")
    return " · ".join(bits)


def _hooks(p: dict[str, Any], angle: str) -> list[str]:
    n, b = p["name"], p["benefit"]
    aud, diff = p.get("audience", ""), p.get("differentiator", "")
    pr = p.get("proof") or {}
    proof = _proof_line(p)
    return {
        "DEMO": [f"Así funciona {n} en 10 segundos", f"Mira lo que cambia al usar {n}",
                 f"El detalle de {n} que nadie te enseña"],
        "PROBLEMA_SOLUCION": [f"Para {aud}: esto lo cambia todo", f"Hecho para {aud}",
                              f"{aud[:1].upper() + aud[1:]}: guarda este vídeo"],
        "RESENAS": ([f"«{pr['quote']}»"] if pr.get("quote") else []) +
                   ([f"{proof}: por algo será"] if proof else []) + ([f"Leímos las reseñas de {n}"] if proof else []),
        "COMPARATIVA": [f"{n} vs. lo de siempre", f"La diferencia: {diff}", f"El secreto de {n}: {diff}"],
        "UNBOXING": [f"Abrimos {n}: esto es lo que trae la caja", f"Primeras impresiones de {n}"],
        "OFERTA": [f"{p.get('offer', '')}: {n}", f"{n} + {p.get('offer', '')}"],
        "REGALO": [f"El regalo que sí se va a usar: {n}", f"¿Sin idea de regalo? {n}"],
        "FUNDADOR": [f"Creamos {n} porque {p.get('founder_reason', '')}", f"La historia detrás de {n}"],
        "ESCASEZ": [f"{p.get('scarcity', '')}", f"{n}: {p.get('scarcity', '')}"],
    }.get(angle, [f"{n}: {b}"])


def _body(p: dict[str, Any], hook: str, variant: int) -> str:
    lines = [hook, "", f"{p['name']}: {p['benefit']}."]
    if p.get("differentiator"):
        lines.append(f"La clave: {p['differentiator']}.")
    proof = _proof_line(p)
    if proof:
        lines.append(f"✔ {proof}")
    if p.get("offer"):
        lines.append(f"✔ {p['offer']}")
    if p.get("guarantee"):
        lines.append(f"✔ {p['guarantee']}")
    lines.append(["Pídelo hoy en nuestra web.", "Descúbrelo en nuestra web.", "Consíguelo en nuestra web."][variant % 3])
    return "\n".join(lines)


def _script(p: dict[str, Any], angle: str, hook: str) -> str:
    proof = _proof_line(p) or "demostración real del producto"
    return (f"Reel 9:16, 15-25 s · 0-3 s: «{hook}» en pantalla + producto en mano (primer plano, sin intro de logo) · "
            f"3-10 s: {p['name']} en uso ({p.get('differentiator') or p['benefit']}) · 10-18 s: {proof} · "
            f"18-25 s: {p.get('offer') or 'precio y envío'} + CTA. Subtítulos siempre; música con licencia. "
            f"Ángulo {angle}: grábalo también en 4:5 y como imagen estática con el hook como titular.")


def angles_available(p: dict[str, Any]) -> list[str]:
    return [a for a in ECOM_ANGLES if all(p.get(k) for k in NEEDS.get(a, ()))]


def check_product(p: Any) -> list[str]:
    if not isinstance(p, dict):
        return ["product debe ser un objeto"]
    out = [f"product.{k} es obligatorio" for k in ("name", "benefit") if not str(p.get(k) or "").strip()]
    pr = p.get("proof")
    if pr is not None and not isinstance(pr, dict):
        out.append("product.proof debe ser un objeto {rating, reviews, units_sold, quote, press}")
    return out


def creatives_for_product(p: dict[str, Any], angles: list[str] | None, per_angle: int, link: str,
                          cta: str = "SHOP_NOW", prefix: str = "c") -> list[dict[str, Any]]:
    """Creatividades compatibles con el campaign spec. Descarta ángulos sin datos reales y textos con riesgo."""
    probs = check_product(p)
    if probs:
        raise ValueError("; ".join(probs))
    avail = angles_available(p)
    use = [a for a in (angles or avail) if a in avail] or avail
    out: list[dict[str, Any]] = []
    for ai, angle in enumerate(use):
        made = 0
        for j, hook in enumerate(_hooks(p, angle)):
            if made >= per_angle:
                break
            hook = hook.strip(" :")
            body = _body(p, hook, j)
            headline = (p.get("offer") if angle == "OFERTA" and p.get("offer") else p["name"])[:40]
            desc = (p.get("guarantee") or (f"{p['price']} €" if isinstance(p.get("price"), (int, float))
                                           else str(p.get("price") or "")))[:30]
            if not hook or not is_clean(hook, body, headline, desc):
                continue
            made += 1
            fmt = FORMAT_BY_ANGLE.get(angle, "VIDEO_REEL")
            short = "VID" if fmt in ("VIDEO_REEL", "UGC") else "IMG"
            out.append({"key": f"{prefix}{ai + 1}_{made}", "name": f"{short}_{angle}_H{made}_V1", "format": fmt,
                        "angle": angle, "hook": hook, "primary_text": body, "headline": headline,
                        "description": desc, "cta": cta, "link": link,
                        "url_tags": "utm_source=meta&utm_medium=paid_social&utm_campaign={{campaign.name}}"
                                    "&utm_content={{ad.name}}",
                        "asset_brief": _script(p, angle, hook) if short == "VID" else
                        (f"Imagen 4:5 y 9:16 · titular: «{hook}» · producto protagonista sobre fondo limpio · "
                         f"{_proof_line(p) or p['benefit']} · {p.get('offer') or ''}").strip(" ·")})
    return out


def catalog_creative(p: dict[str, Any] | None, link: str, key: str = "cat_1") -> dict[str, Any]:
    """Creatividad de catálogo dinámico (DPA): Meta rellena nombre, precio e imagen de cada producto."""
    msg = "¿Te lo pensaste? Sigue disponible."
    if p and p.get("offer"):
        msg += f" {p['offer']}."
    if p and p.get("guarantee"):
        msg += f" {p['guarantee']}."
    return {"key": key, "name": "CAT_DPA_RTG_V1", "format": "CATALOG", "angle": "CATALOGO", "hook": msg,
            "primary_text": msg, "headline": "{{product.name}}", "description": "{{product.price}}",
            "cta": "SHOP_NOW", "link": link,
            "url_tags": "utm_source=meta&utm_medium=paid_social&utm_campaign={{campaign.name}}&utm_content={{ad.name}}"}
