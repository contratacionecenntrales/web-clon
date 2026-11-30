"""Metodología de oferta y captación inspirada en los marcos PÚBLICOS de Alex Hormozi
(libros «$100M Offers» y «$100M Leads»), reescritos y operacionalizados para Meta Ads.

No reproduce texto de los libros ni habla en nombre del autor: convierte sus marcos en reglas y plantillas
deterministas. Los copies son BORRADORES de respuesta directa que el agente creativo debe pulir y que el auditor
(validation.py) revisa contra las políticas de Meta. Nunca inventa pruebas, cifras, garantías, bonos ni urgencia:
una fórmula que necesita un dato ausente simplemente no se usa.

Marcos implementados:
  * Ecuación de Valor: valor = (resultado soñado × probabilidad percibida) / (tiempo de espera × esfuerzo y sacrificio)
  * Oferta Grand Slam: resultado claro + mecanismo + prueba + garantía + bonos + escasez/urgencia REAL + buen nombre
  * Nombres MAGIC: razón Magnética + Avatar + objetivo (Goal) + Intervalo + Contenedor
  * Imanes de leads: revelar un problema · muestra/prueba · un paso de un proceso de varios pasos
  * Anuncios Hook → Retain → Reward; muchos hooks por cada cuerpo ganador
  * Escalar con More → Better → New
  * Seguimiento del lead: velocidad de contacto, guion de cualificación y secuencia de toques
"""
from __future__ import annotations

import math
import re
from typing import Any

SOURCE = "Marcos públicos de Alex Hormozi ($100M Offers, $100M Leads), adaptados; no es contenido del autor."

MAX_HEADLINE = 40
MAX_FIRST_LINE = 125
MAX_DESCRIPTION = 30

CONTAINERS = ["Método", "Sistema", "Programa", "Plan", "Reto"]
MAGNETIC_REASONS = ["Exprés", "Acelerador", "Intensivo", "Lanzamiento", "Esencial"]
# Categorías sensibles para Meta: sin cifras de resultado con plazo, sin garantías de resultado, sin llamar al avatar
SENSITIVE_CATEGORIES = {"salud", "health", "adelgazamiento", "peso", "estetica", "ingresos", "finanzas", "income",
                        "inversion", "cripto", "credito", "empleo", "vivienda"}
# Llamadas al avatar que Meta considera atributos personales (edad, sexo, salud, situación económica…)
DEMOGRAPHIC_AVATAR = re.compile(
    r"\b(mujer(es)?|hombre(s)?|madres?|padres?|mam[aá]s|pap[aá]s|chic[oa]s|j[oó]venes|mayores|ancian|jubilad|"
    r"de m[aá]s de \d+|\d+\s*años|embarazad|divorciad|solter|gais?|lesbian|trans\b|discapacit|diab[eé]tic|"
    r"endeudad|parad[oa]s|desemplead|obes|con sobrepeso)", re.I)
INFINITIVE = re.compile(r"^(\w+?(ar|er|ir|ír))(te|se|lo|la|los|las|le|les)?\b", re.I)


# ------------------------------------------------------------------------------------------------ utilidades
def _clean(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _cap(s: str) -> str:
    s = _clean(s)
    return s[:1].upper() + s[1:] if s else s


def _low(s: str) -> str:
    s = _clean(s)
    if len(s) > 1 and s[:2].isupper():      # siglas (SEO, CRM) se respetan
        return s
    return s[:1].lower() + s[1:] if s else s


def _fit(s: str, n: int) -> str:
    """Recorta en límite de palabra sin superar n caracteres."""
    s = _clean(s)
    if len(s) <= n:
        return s
    cut = s[: n - 1].rsplit(" ", 1)[0].rstrip(",.;:-")
    return cut + "…"


def _tidy(s: str) -> str:
    s = re.sub(r"\s+([,.:;…!?])", r"\1", _clean(s))
    s = re.sub(r":\s*([^:]*):", r": \1 —", s, count=1) if s.count(":") > 1 else s   # evita «x: y: z»
    return re.sub(r"\.\.+", ".", s)


def _score(v: Any, default: float = 5.0) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if math.isnan(f):
        return default
    return min(10.0, max(1.0, f))


def is_sensitive(offer: dict[str, Any]) -> bool:
    cat = _clean(offer.get("category")).lower()
    return any(c in cat for c in SENSITIVE_CATEGORIES) if cat else False


def avatar_is_callable(offer: dict[str, Any]) -> bool:
    """True si se puede nombrar al avatar en el anuncio sin afirmar un atributo personal."""
    av = _clean(offer.get("avatar"))
    return bool(av) and not DEMOGRAPHIC_AVATAR.search(av) and not is_sensitive(offer)


def _strip_claims(s: str) -> str:  # utilidad para validar copies externos
    """Quita cifras de resultado («8 kilos», «5.000 €/mes», «30 %») para categorías sensibles."""
    s = re.sub(r"\b\d[\d.,]*\s*(kilos?|kg|libras|lbs|tallas?|€|euros?|\$|d[oó]lares|%|por ciento)(\s*/\s*\w+|\s+al\s+\w+)?",
               "", s, flags=re.I)
    return _clean(re.sub(r"\b\d[\d.,]*\b", "", s))


def dream_as_action(offer: dict[str, Any]) -> str:
    """Resultado soñado como acción en infinitivo: «llenar tu agenda…» o «conseguir una cocina nueva».

    En categorías sensibles usa `dream_safe` si existe; si no, elimina las cifras de resultado (política de Meta).
    """
    if offer.get("dream_verb"):
        d = _low(offer["dream_verb"])
    elif is_sensitive(offer) and offer.get("dream_safe"):
        d = _low(offer["dream_safe"])
    else:
        d = _low(offer.get("dream_outcome") or offer.get("product") or "conseguir resultados")
    if is_sensitive(offer) and not offer.get("dream_safe") and not offer.get("dream_verb"):
        # Sin formulación segura no se nombra el resultado (cifras de peso/ingresos): se habla del producto
        return "dar el primer paso"
    return d if INFINITIVE.match(d) else f"conseguir {d}"


# ------------------------------------------------------------------------------------------------ ecuación de valor
def value_equation(offer: dict[str, Any]) -> dict[str, Any]:
    """Puntúa cada palanca de 1 a 10. Para tiempo y esfuerzo, 10 = mucho tiempo / mucho esfuerzo (peor)."""
    dream = _score(offer.get("dream_outcome_score"), 6)
    likelihood = _score(offer.get("likelihood_score"), 5)
    time_delay = _score(offer.get("time_delay_score"), 5)
    effort = _score(offer.get("effort_score"), 5)
    raw = (dream * likelihood) / (time_delay * effort)            # 0.01 … 100
    index = round(min(100.0, max(0.0, 50 + 25 * math.log10(raw))), 1)   # escala logarítmica: 1 → 50 · 100 → 100
    levers = {"dream_outcome": dream, "likelihood": likelihood, "time_delay": 11 - time_delay, "effort": 11 - effort}
    weakest = min(levers, key=levers.get)
    fixes = {
        "dream_outcome": "Concreta el resultado soñado con una cifra y un estado final deseable (no el proceso).",
        "likelihood": "Sube la probabilidad percibida: casos con números, testimonios, demostración, garantía fuerte.",
        "time_delay": "Reduce el tiempo hasta el primer resultado: victoria rápida en días, entregable inmediato.",
        "effort": "Reduce esfuerzo y sacrificio: hazlo por ellos, plantillas, sin requisitos previos, sin cambiar hábitos.",
    }
    return {"dream_outcome": dream, "likelihood": likelihood, "time_delay": time_delay, "effort": effort,
            "ratio": round(raw, 3), "value_index": index, "weakest_lever": weakest, "fix": fixes[weakest]}


# ------------------------------------------------------------------------------------------------ oferta grand slam
GUARANTEE_TYPES = [
    {"type": "Incondicional", "example": "Si no te convence en 30 días, te devolvemos el 100 %, sin preguntas",
     "when": "Ticket bajo/medio y producto que cumple: la que más convierte"},
    {"type": "Condicional", "example": "Si haces X y no consigues Y en Z días, te devolvemos el dinero / trabajamos gratis",
     "when": "Servicios y programas: protege frente a clientes que no ejecutan"},
    {"type": "Anti-garantía", "example": "No hay reembolsos porque entregamos el valor desde el primer día (explica por qué)",
     "when": "Productos digitales consumibles al instante"},
    {"type": "Implícita (por resultados)", "example": "Solo pagas por resultado / comisión sobre resultados",
     "when": "Cuando puedes medir el resultado y asumir el riesgo"},
]


def offer_audit(offer: dict[str, Any]) -> dict[str, Any]:
    checks = [
        ("dream_outcome", "Resultado soñado concreto", 20),
        ("avatar", "Avatar específico (a quién es y a quién no)", 10),
        ("mechanism", "Mecanismo único (por qué funciona cuando lo demás no)", 10),
        ("proof", "Prueba verificable (casos, cifras, testimonios)", 15),
        ("guarantee", "Garantía que revierte el riesgo", 15),
        ("bonuses", "Bonos que resuelven las siguientes objeciones", 10),
        ("timeframe", "Plazo hasta el resultado", 10),
        ("scarcity", "Escasez o urgencia REAL y demostrable", 5),
        ("lead_magnet", "Imán de leads (para captación en frío)", 5),
    ]
    present, missing, score = [], [], 0
    for key, label, pts in checks:
        v = offer.get(key)
        ok = bool(v) and (not isinstance(v, list) or len(v) > 0)
        (present if ok else missing).append(label)
        score += pts if ok else 0
    ve = value_equation(offer)
    recs = [f"Falta: {m}" for m in missing]
    recs.append(f"Palanca más débil de la Ecuación de Valor: {ve['weakest_lever']} → {ve['fix']}")
    if offer.get("scarcity") and not offer.get("scarcity_is_real", True):
        recs.append("La urgencia debe ser real (fecha o plazas verificables): Meta rechaza urgencia falsa.")
    if is_sensitive(offer):
        recs.append("Categoría sensible: los anuncios no prometerán cifras con plazo ni nombrarán al avatar; la garantía "
                    "va en la landing, no en el anuncio." + ("" if offer.get("dream_safe") else
                    " Añade «dream_safe» (p. ej. «sentirte con más energía») para hooks más naturales."))
    elif _clean(offer.get("avatar")) and not avatar_is_callable(offer):
        recs.append("El avatar describe un atributo personal (edad, sexo, salud, situación económica): no se nombrará "
                    "en el anuncio. Describe la situación o el negocio en su lugar.")
    bonus_ideas = [f"Bono contra «{_clean(o)}»: un recurso que elimine esa objeción" for o in offer.get("objections") or []][:5]
    return {"grand_slam_score": score, "present": present, "missing": missing, "value_equation": ve,
            "names": offer_names(offer), "lead_magnets": lead_magnet_ideas(offer), "recommendations": recs,
            "guarantee_types": GUARANTEE_TYPES if not offer.get("guarantee") else [],
            "bonus_ideas": bonus_ideas, "source": SOURCE}


def offer_names(offer: dict[str, Any], n: int = 5) -> list[str]:
    """Nombres MAGIC cortos (3-6 palabras): contenedor + objetivo + (avatar o intervalo)."""
    goal = _clean(offer.get("goal_short") or "")
    if not goal and is_sensitive(offer) and not offer.get("dream_safe"):
        goal = _fit(_clean(offer.get("product") or "Programa"), 28)
    if not goal:
        goal = _fit(re.sub(r"^(conseguir|lograr|tener)\s+", "", dream_as_action(offer)), 28)
    goal = re.sub(r"^(un|una|el|la|los|las|unos|unas)\s+", "", goal.rstrip("…"), flags=re.I)
    goal = _cap(goal)
    avatar = _clean(offer.get("avatar_short") or "")
    interval = _clean(offer.get("timeframe") or "")
    shapes = [
        lambda c, r: f"{c} {goal}",
        lambda c, r: f"{c} {r}: {goal}",
        lambda c, r: f"{goal} {interval}".strip(),
        lambda c, r: f"{c} {goal} para {avatar}" if avatar and avatar_is_callable(offer) else f"{c} {r} {goal}",
        lambda c, r: f"{r} {goal}",
    ]
    out: list[str] = []
    for i in range(n * 2):
        name = _clean(shapes[i % len(shapes)](CONTAINERS[i % len(CONTAINERS)], MAGNETIC_REASONS[i % len(MAGNETIC_REASONS)]))
        if name and name not in out and len(name.split()) <= 8:
            out.append(name)
        if len(out) >= n:
            break
    return out


def lead_magnet_ideas(offer: dict[str, Any]) -> list[dict[str, str]]:
    """Tres tipos de imán de leads: revelar un problema, muestra/prueba, un paso del proceso."""
    action = dream_as_action(offer)
    product = _low(offer.get("product") or "tu servicio")
    return [
        {"type": "Revelar un problema", "idea": f"Diagnóstico gratuito de 10 minutos: qué te impide {action}",
         "format": "Formulario + llamada o informe automático", "why": "Hace visible el coste de no actuar"},
        {"type": "Muestra o prueba", "idea": f"Prueba gratuita o primera sesión de {product}",
         "format": "Prueba limitada / sesión", "why": "Demuestra el resultado antes de pagar"},
        {"type": "Un paso del proceso", "idea": f"Plantilla o checklist con el primer paso para {action}",
         "format": "Plantilla, checklist o mini-curso", "why": "Victoria rápida que genera confianza y reciprocidad"},
    ]


# ------------------------------------------------------------------------------------------------ hooks
# (ángulo, fórmula, campos obligatorios, flags) — flags: "avatar" (nombra al avatar), "claim" (promete resultado
# con plazo/cifra: no se usa en categorías sensibles), "guarantee" (menciona garantía: tampoco en sensibles)
HOOK_FORMULAS: list[tuple[str, str, tuple[str, ...], tuple[str, ...]]] = [
    # Deseo / resultado
    ("DESEO", "Cómo {action} {timeframe} {effort}", (), ("claim",)),
    ("DESEO", "{Action} {timeframe}: te enseñamos cómo", ("timeframe",), ("claim",)),
    ("DESEO", "Imagina {action} {effort}", ("effort_removed",), ()),
    ("DESEO", "Para {avatar} que quieren {action3p}", ("avatar",), ("avatar",)),
    ("DESEO", "Lo que cambia cuando consigues {action_noun}", (), ()),
    # Dolor / problema
    ("DOLOR", "Si {pain}, esto es para ti", ("pain",), ()),
    ("DOLOR", "3 errores que te impiden {action}", (), ()),
    ("DOLOR", "Lo que de verdad te está frenando para {action}", (), ()),
    ("DOLOR", "{stop_old_way}", ("old_way",), ()),
    ("DOLOR", "El coste oculto de no {action}", (), ()),
    # Prueba social
    ("PRUEBA_SOCIAL", "{proof}. Así lo hacemos", ("proof",), ()),
    ("PRUEBA_SOCIAL", "{proof}. ¿Por qué no tú?", ("proof",), ()),
    # Mecanismo
    ("MECANISMO", "El método para {action} sin {sacrifice}", ("effort_removed",), ()),
    ("MECANISMO", "Olvídate de {old_way}: hay una forma mejor", ("old_way",), ()),
    ("MECANISMO", "{Mechanism_short}: así funciona", ("mechanism_short_ok",), ()),
    ("MECANISMO", "La diferencia entre quien consigue {action_noun} y quien no", (), ()),
    # Objeción
    ("OBJECION", "¿Y si ya lo has probado todo? Esto es distinto", (), ()),
    ("OBJECION", "{action_cap}… o no pagas. {guarantee_short}", ("guarantee",), ("guarantee", "claim")),
    ("OBJECION", "¿Sin tiempo? {Effort_cap} y sin complicarte", ("effort_removed",), ()),
    ("OBJECION", "Riesgo cero: {guarantee_short}", ("guarantee",), ("guarantee",)),
    # Urgencia / oferta / imán
    ("URGENCIA_OFERTA", "{magnet_free}", ("lead_magnet",), ()),
    ("URGENCIA_OFERTA", "{Magnet} para {action}", ("lead_magnet",), ()),
    ("URGENCIA_OFERTA", "{Scarcity}", ("scarcity",), ()),
    ("URGENCIA_OFERTA", "{Magnet} en 2 minutos, desde aquí", ("lead_magnet",), ()),
    # Curiosidad / contraria (se reparten entre ángulos para variedad)
    ("DESEO", "Nadie te cuenta esto sobre {action_noun}", (), ()),
    ("MECANISMO", "Hacer más de lo mismo no te va a llevar a {action_noun}", (), ()),
    ("DOLOR", "¿Por qué sigue sin funcionar? La respuesta te sorprenderá", (), ()),
    ("OBJECION", "Pensabas que no era para ti. Mira esto", (), ()),
]


def _fields(offer: dict[str, Any]) -> dict[str, str]:
    action = dream_as_action(offer)
    noun = _low(offer.get("goal_short") or re.sub(r"^(conseguir|lograr|tener)\s+", "", action))
    effort = _clean(offer.get("effort_removed") or "")
    proof = _clean(offer.get("proof") or "")
    guarantee = _clean(offer.get("guarantee") or "")
    magnet = _clean(offer.get("lead_magnet") or "")
    mechanism = _clean(offer.get("mechanism") or "")
    return {
        "action": action, "Action": _cap(action), "action_cap": _cap(action), "action_noun": noun,
        "action3p": _third_person(action),
        "timeframe": _clean(offer.get("timeframe") or ""),
        "effort": effort, "Effort_cap": _cap(effort) if effort else "",
        "sacrifice": re.sub(r"^sin\s+", "", effort, flags=re.I) or "complicarte",
        "proof": proof, "proof_lower": _low(proof),
        "pain": _low(offer.get("pain") or ""),
        "guarantee_short": _fit(_cap(guarantee), 70) if guarantee else "",
        "magnet": magnet, "Magnet": _cap(magnet), "magnet_lower": _low(magnet),
        "avatar": _clean(offer.get("avatar") or ""),
        "old_way": _low(offer.get("old_way") or ""),
        "Mechanism_short": _cap(mechanism),
        "Scarcity": _cap(offer.get("scarcity") or ""),
        "stop_old_way": (f"Deja de {_low(offer.get('old_way'))}" if INFINITIVE.match(_low(offer.get("old_way") or ""))
                         else f"Deja de perder tiempo con {_low(offer.get('old_way') or '')}"),
        "magnet_free": (f"{_cap(magnet)}, sin compromiso" if re.search(r"grat|free|sin coste", magnet, re.I)
                        else f"{_cap(magnet)}: gratis y sin compromiso"),
    }


def _third_person(s: str) -> str:
    """'llenar tu agenda' → 'llenar su agenda' (frases dirigidas a un avatar en tercera persona)."""
    for a, b in ((r"\btus\b", "sus"), (r"\btu\b", "su"), (r"\bte\b", "se"), (r"\bcontigo\b", "con ellos")):
        s = re.sub(a, b, s, flags=re.I)
    return s


def hooks(offer: dict[str, Any], n: int = 10) -> list[dict[str, str]]:
    f = _fields(offer)
    sensitive, can_call = is_sensitive(offer), avatar_is_callable(offer)
    out, seen = [], set()
    virtual = {"mechanism_short_ok": 0 < len(_clean(offer.get("mechanism"))) <= 70}
    no_outcome = sensitive and not (offer.get("dream_safe") or offer.get("dream_verb"))
    for angle, tpl, needs, flags in HOOK_FORMULAS:
        if any(not (virtual[k] if k in virtual else _clean(offer.get(k))) for k in needs):
            continue
        if no_outcome and re.search(r"\{[Aa]ction", tpl):
            continue          # categoría sensible sin dream_safe: no se formula el resultado
        if ("avatar" in flags and not can_call) or (sensitive and ({"claim", "guarantee"} & set(flags))):
            continue
        h = _tidy(tpl.format(**f))
        h = _cap(_fit(h, MAX_FIRST_LINE))
        if h.lower() not in seen and len(h) > 8:
            seen.add(h.lower())
            out.append({"angle": angle, "hook": h})
        if len(out) >= n:
            break
    return out


# ------------------------------------------------------------------------------------------------ cuerpo y cierre
def _bodies(offer: dict[str, Any], f: dict[str, str]) -> list[str]:
    sensitive = is_sensitive(offer)
    who = f"Si quieres {f['action']}" + (f" {f['effort']}" if f["effort"] else "") + ", sigue leyendo."
    mech = (_cap(_clean(offer.get("mechanism"))) + ".") if offer.get("mechanism") else ""
    proof = (_cap(_clean(offer.get("proof"))) + ".") if offer.get("proof") else ""
    guar = (_cap(_clean(offer.get("guarantee"))) + ".") if offer.get("guarantee") and not sensitive else ""
    pain = (_cap(f["pain"]) + ".") if f["pain"] else ""
    if not f["old_way"]:
        old = ""
    elif INFINITIVE.match(f["old_way"]):
        old = f"{_cap(f['old_way'])} ya no basta."                    # «Depender del boca a boca ya no basta.»
    else:
        old = f"La mayoría sigue con {f['old_way']} y se queda igual."
    return [
        _clean(" ".join([pain or who, old, mech, proof, guar])),                         # problema → agitación → solución
        _clean(" ".join([proof or who, mech, f"Sin trucos raros: un proceso claro para {f['action']}.", guar])),  # prueba → mecanismo
        _clean(" ".join([who, "No necesitas hacerlo todo tú: te damos el sistema y el acompañamiento.", mech, guar])),
    ]


def _rewards(offer: dict[str, Any], f: dict[str, str], lead_ad: bool) -> list[str]:
    if lead_ad:
        m = f["Magnet"] or "Más información"
        return [f"👉 {m}: déjanos tus datos y te escribimos hoy mismo.",
                f"👉 Pide {(f['magnet_lower'] or 'información')} en 30 segundos: pulsa «Registrarte».",
                f"👉 {m}. Sin compromiso: solo tienes que rellenar el formulario."]
    cta = _cap(offer.get("cta_text") or "Descubre cómo funciona")
    return [f"👉 {cta}.", "👉 Mira cómo funciona en la web.", f"👉 {cta} hoy."]


def ad_copy(offer: dict[str, Any], hook: str, angle: str, lead_ad: bool, variant: int = 0) -> dict[str, str]:
    """Hook → Retain → Reward dentro de los límites de Meta. `variant` rota cuerpo, cierre y titular."""
    f = _fields(offer)
    bodies, rewards = _bodies(offer, f), _rewards(offer, f, lead_ad)
    body, reward = bodies[variant % len(bodies)], rewards[variant % len(rewards)]
    primary = "\n\n".join(x for x in [_fit(hook, MAX_FIRST_LINE), body, reward] if x)
    headlines = [offer.get("headline"), f["Magnet"] if lead_ad else None, _cap(f["action_noun"]),
                 _cap(f"{f['action_noun']} {f['timeframe']}") if not is_sensitive(offer) else None]
    headlines = [h for h in headlines if h]
    headline = headlines[variant % len(headlines)] if headlines else _cap(f["action"])
    descs = [offer.get("description"), "Sin compromiso", f["timeframe"] if not is_sensitive(offer) else None, "Plazas limitadas"
             if offer.get("scarcity") else None]
    descs = [d for d in descs if d]
    return {"hook": _fit(hook, MAX_FIRST_LINE), "primary_text": primary, "headline": _fit(_cap(headline), MAX_HEADLINE),
            "description": _fit(_cap(descs[variant % len(descs)]), MAX_DESCRIPTION), "angle": angle}


def creatives_for(offer: dict[str, Any], angles: list[str], per_angle: int, link: str, lead_form_id: str | None,
                  cta: str, prefix: str = "c") -> list[dict[str, Any]]:
    """Creatividades compatibles con el campaign spec: varios hooks distintos por ángulo, cuerpos rotados."""
    pool = hooks(offer, n=len(HOOK_FORMULAS))
    used: set[str] = set()
    out = []
    for ai, angle in enumerate(angles):
        options = [h["hook"] for h in pool if h["angle"] == angle and h["hook"] not in used]
        options += [h["hook"] for h in pool if h["angle"] != angle and h["hook"] not in used and h["hook"] not in options]
        for j in range(per_angle):
            if not options:
                break
            hook = options.pop(0)
            used.add(hook)
            cp = ad_copy(offer, hook, angle, bool(lead_form_id), variant=j)
            c: dict[str, Any] = {"key": f"{prefix}{ai + 1}_{j + 1}", "name": f"VID_{angle}_H{j + 1}_V1",
                                 "format": "VIDEO_REEL", "angle": angle, "cta": cta, "link": link,
                                 "url_tags": "utm_source=meta&utm_medium=paid_social&utm_campaign={{campaign.name}}"
                                             "&utm_content={{ad.name}}",
                                 **{k: cp[k] for k in ("hook", "primary_text", "headline", "description")},
                                 "asset_brief": f"Reel 9:16 · 0-3 s: «{cp['hook']}» en pantalla · 3-20 s: retener con "
                                                f"prueba/mecanismo · cierre: {('imán de leads' if lead_form_id else 'CTA')}."}
            if lead_form_id:
                c["lead_gen_form_id"] = lead_form_id
            out.append(c)
    return out


# ------------------------------------------------------------------------------------------------ formulario y seguimiento
def form_spec(offer: dict[str, Any]) -> dict[str, Any]:
    """Formulario instantáneo de alta intención: intro, 2-3 preguntas de cualificación y pantalla final."""
    action = dream_as_action(offer)
    qs = [{"question": "¿Cuál describe mejor tu situación?",
           "options": [o for o in (offer.get("qualify_options") or []) if o] or
           [f"Ya lo intento y quiero {action} cuanto antes", "Estoy empezando y busco ayuda",
            "Solo me estoy informando"],
           "disqualifying": ["Solo me estoy informando"]},
          {"question": "¿Cuándo te gustaría empezar?", "options": ["Este mes", "En los próximos 3 meses", "Más adelante"],
           "disqualifying": ["Más adelante"]}]
    if offer.get("price") or offer.get("budget_question"):
        qs.append({"question": offer.get("budget_question") or "¿Qué inversión tienes prevista?",
                   "options": offer.get("budget_options") or ["Menos de 500 €", "500–2.000 €", "Más de 2.000 €"],
                   "disqualifying": (offer.get("budget_options") or ["Menos de 500 €"])[:1]})
    return {"type": "MAYOR_INTENCION", "intro": {"headline": _fit(_cap(offer.get("lead_magnet") or action), 60),
                                                 "description": f"Para quienes quieren {action}."},
            "contact_fields": ["FULL_NAME", "PHONE", "EMAIL"], "questions": qs,
            "not_for": offer.get("not_for") or [],
            "thank_you": {"headline": "¡Recibido!", "body": "Te escribimos por WhatsApp en menos de 5 minutos.",
                          "cta": "Hablar por WhatsApp"},
            "privacy_policy_url_required": True}


def followup_scripts(offer: dict[str, Any]) -> dict[str, Any]:
    """Guion de primer contacto (WhatsApp/llamada) y secuencia de 5 toques en 7 días."""
    action = dream_as_action(offer)
    magnet = _clean(offer.get("lead_magnet") or "la información que pediste")
    opener = f"Hola {{nombre}}, soy {{agente}} de {{empresa}}. Acabas de pedir {_low(magnet)}. ¿Tienes 2 minutos?"
    return {
        "speed_to_lead": "Primer contacto en < 5 minutos (mide first_contact_minutes en el CRM)",
        "first_contact": [opener,
                          "Cuéntame: ¿qué te gustaría conseguir y qué has probado hasta ahora?",
                          "¿Para cuándo lo necesitas?",
                          f"Perfecto. Lo mejor es una llamada de 15 minutos para ver cómo {action} en tu caso. "
                          "¿Te va mejor hoy o mañana?"],
        "sequence": [
            {"day": 0, "channel": "WhatsApp + llamada", "message": opener},
            {"day": 0, "channel": "Email", "message": f"Aquí tienes {_low(magnet)} + enlace para agendar"},
            {"day": 1, "channel": "WhatsApp", "message": "¿Pudiste verlo? Te dejo 2 huecos para hablar: {hueco1} / {hueco2}"},
            {"day": 3, "channel": "WhatsApp", "message": (f"Caso real: {_low(offer['proof'])}" if offer.get("proof")
                                                         else "¿Te ayudo a resolver alguna duda?")},
            {"day": 7, "channel": "WhatsApp", "message": "Cierro tu solicitud esta semana. ¿Quieres que la mantenga abierta?"},
        ],
        "source": SOURCE,
    }


# ------------------------------------------------------------------------------------------------ escalar
def more_better_new(summary: dict[str, Any]) -> list[dict[str, str]]:
    """Ordena las recomendaciones del análisis según More → Better → New."""
    decisions = summary.get("decisions") or summary.get("items") or []
    winners = [d["name"] for d in decisions if d.get("decision") == "ESCALAR"]
    iterate = [d["name"] for d in decisions if d.get("decision") == "ITERAR"]
    out = []
    if winners:
        out.append({"step": "MORE", "action": f"Más volumen de lo que ya funciona: {', '.join(winners)} "
                                               "(+15–20 % cada 48–72 h, requiere aprobación)"})
    if iterate:
        out.append({"step": "BETTER", "action": f"Mejorar lo que casi funciona: nuevos hooks/formatos para {', '.join(iterate)}"})
    out.append({"step": "NEW", "action": "Solo cuando MORE y BETTER se agoten: nuevos ángulos, públicos o formatos"})
    return out
