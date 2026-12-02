"""Políticas de publicidad de Meta: detección de riesgos en copies y de categorías especiales no declaradas.

Normaliza antes de buscar (NFKC, sin caracteres de ancho cero ni guiones blandos, leetspeak básico, números en
letra) para que no se pueda evadir el filtro con «ＧＡＲＡＮＴＩＺＡＤＯ», «g4rantizado» o «Pi­erde».

Niveles:
  * BLOCK → error bloqueante en el auditor (atributos personales, curas, promesas de ingresos/inversión,
    funciones falsas de la interfaz). Meta los rechaza y acumulan infracciones en la cuenta.
  * WARN  → riesgo a revisar por una persona (claims de peso, garantías de resultado, urgencia, antes/después).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿­"), None)
LEET = str.maketrans({"4": "a", "3": "e", "0": "o", "1": "i", "5": "s", "@": "a", "$": "s"})
NUM_WORDS = {"uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
             "nueve": 9, "diez": 10, "doce": 12, "quince": 15, "veinte": 20, "treinta": 30, "cincuenta": 50,
             "cien": 100, "mil": 1000}

BLOCK: list[tuple[str, str]] = [
    # Atributos personales (afirmar o insinuar que se conoce salud, finanzas, cuerpo, orientación, etc. del usuario)
    (r"¿\s*(tienes|sufres|padeces)\b", "Pregunta que insinúa un atributo personal"),
    (r"\b(tienes|padeces|sufres( de)?)\s+(diabetes|deudas?|ansiedad|depresi[oó]n|sobrepeso|obesidad|c[aá]ncer|"
     r"artritis|acn[eé]|calvicie|insomnio|infertilidad|vih|herpes|hemorroides)\b", "Atributo personal (salud/finanzas)"),
    (r"¿\s*(est[aá]s|eres|te sientes)\s+(endeudad|deprimid|gord|obes|divorciad|solter|diab[eé]tic|enferm|ansios|calv|"
     r"gay|lesbian|trans|embarazad|parad|desemplead|arruinad)", "Pregunta sobre un atributo personal"),
    (r"\b(sabemos|s[eé]) que (est[aá]s|eres|tienes|sufres)\b", "Afirma conocer la situación personal del usuario"),
    (r"\bpara ti que (sufres|padeces|tienes|est[aá]s)\b", "Afirma un atributo personal del usuario"),
    (r"\b(tus|tu)\s+(diabetes|deudas?|depresi[oó]n|ansiedad|sobrepeso|obesidad|calvicie|acn[eé]|enfermedad|divorcio|"
     r"religi[oó]n|orientaci[oó]n)\b", "Referencia a atributo personal (salud/finanzas/vida privada)"),
    (r"\b(te|le)\s+sobra\w*\s+(unos\s+)?(peso|kilos|grasa|barriga|tripa)", "Atributo personal (peso/cuerpo)"),
    (r"\b(mujeres|hombres|madres|padres|jubilad\w+|mayores)\s+de\s+(m[aá]s\s+de\s+)?\d+", "Llamada por edad/sexo"),
    (r"\b(atenci[oó]n|hola|si eres)\W+\s*(mujeres|hombres|madres|jubilad\w+|diab[eé]tic\w+|divorciad\w+|solter\w+)\b",
     "Llamada al usuario por un atributo personal"),
    (r"\b(do you|are you)\s+(suffer|struggling|overweight|in debt|depressed|gay|lesbian|single|diabetic)",
     "Personal attributes (EN)"),
    (r"\bvoc[eê]\s+(tem|est[aá]|sofre)\s+(d[ií]vidas|diabetes|ansiedade|depress[aã]o|sobrepeso)", "Atributo pessoal (PT)"),
    # Salud: curas y tratamientos milagro
    (r"\b(cur\w*|revierte\w*|reviert\w*|elimina\w*|acaba con)\s+(la |el |tu |tus )?(diabetes|c[aá]ncer|ansiedad|"
     r"depresi[oó]n|artritis|hipertensi[oó]n|psoriasis|fibromialgia|autismo|alzheimer|covid)", "Claim de curación"),
    (r"\b(cures?|reverses?)\s+(diabetes|cancer|anxiety|depression|arthritis)", "Health cure claim (EN)"),
    (r"\bmilagro(so|sa)?\b", "Claim milagroso"),
    # Ingresos e inversión
    (r"\b(gana|ganas|ganar|genera|generar|factura|facturar|ingresa|ingresar|cobra|cobrar|consiguen|generan|facturan|"
     r"ingresan|ganan|alumnos con|clientes con)\s+(hasta\s+|m[aá]s de\s+)?\d[\d.,]*\s*(€|euros|\$|d[oó]lares|k\b|mil)",
     "Promesa de ingresos"),
    (r"\brentabilidad (del |de un )?\d+[\d.,]*\s*%\s*(mensual|semanal|diari[ao]|al mes|a la semana)",
     "Rentabilidad garantizada/irreal"),
    (r"\b(risk[- ]free|sin riesgo)\s+(investment|inversi[oó]n|rentabilidad)|\bdinero f[aá]cil\b|\bhazte rico\b|"
     r"\bget rich\b|\bpassive income guaranteed\b", "Claim financiero engañoso"),
    (r"\b(make|earn)\s+\$\d|\bganhe\s+r\$\s*\d", "Income claim (EN/PT)"),
    # Funcionalidad falsa de la interfaz
    (r"▶️?\s*(reproducir|play)\b|\btienes \d+ (mensajes?|notificaciones?) nuev|🔔\s*\d+|\bplay button\b",
     "Imita funciones de la interfaz (botón falso/notificación)"),
]

WARN: list[tuple[str, str]] = [
    (r"\b(pierd\w*|perd\w*|baj\w*|adelgaz\w*|elimin\w*|perca)\s+(hasta\s+)?\d+[\d.,]*\s*(kg|kilos?|libras|tallas?)\b",
     "Pérdida de peso con cifra (exige 18+ y sin plazos/antes-después)"),
    (r"\b(lose|losing)\s+(\d+\s*(lbs|pounds|kg)|weight fast)", "Weight-loss claim (EN)"),
    (r"\bresultados?\s+garantizad\w*|\bgarantizad\w*\s+(que|perder|ganar|curar|adelgazar|el resultado|resultados?)|"
     r"100\s?%\s*(seguro|efectivo|garantizado)|\bguaranteed results\b", "Promesa de resultado garantizado"),
    (r"antes\s+y\s+despu[eé]s|before\s+and\s+after", "Antes/después: revisar que no sea engañoso"),
    (r"\b(solo hoy|[uú]ltimas? \d+ unidades|quedan \d+)\b", "Urgencia: verificar que sea real y demostrable"),
    (r"\b(bitcoin|cripto\w*|crypto|forex|trading)\b", "Producto financiero restringido: requiere autorización previa"),
]

# Léxico de categorías especiales (obligatorio declararlas: crédito, empleo, vivienda, temas sociales/políticos)
SPECIAL_LEXICON = {
    "CREDIT": r"\b(pr[eé]stamo|cr[eé]dito|financiaci[oó]n|hipoteca|tarjeta de cr[eé]dito|asnef|microcr[eé]dito|loan|mortgage)",
    "EMPLOYMENT": r"\b(oferta de empleo|ofertas de trabajo|buscamos (camarer|conductor|comercial|personal)|vacante|"
                  r"te contratamos|hiring|job opening)",
    "HOUSING": r"\b(alquiler de (pisos?|vivienda)|pisos? en (venta|alquiler)|vivienda en venta|inmobiliaria|for rent|"
               r"apartment for)",
    "ISSUES_ELECTIONS_POLITICS": r"\b(vota (a|por)|elecciones|partido pol[ií]tico|candidat[oa] a|referéndum|vote for)",
}
VALID_SPECIAL = {"CREDIT", "EMPLOYMENT", "HOUSING", "ISSUES_ELECTIONS_POLITICS", "FINANCIAL_PRODUCTS_SERVICES"}
SENSITIVE_INTERESTS = re.compile(r"hipoteca|pr[eé]stamo|cr[eé]dito|deuda|empleo|trabajo|vivienda|alquiler|pol[ií]tic",
                                 re.I)


def normalize(text: Any) -> str:
    t = unicodedata.normalize("NFKC", str(text or "")).translate(ZERO_WIDTH)
    t = re.sub(r"(?<=[a-záéíóúñ])[4301@$5](?=[a-záéíóúñ])", lambda m: m.group(0).translate(LEET), t, flags=re.I)
    t = re.sub(r"\b(" + "|".join(NUM_WORDS) + r")\b(?=\s+(kilos?|kg|euros|€|%|libras))",
               lambda m: str(NUM_WORDS[m.group(1).lower()]), t, flags=re.I)
    return re.sub(r"\s+", " ", t)


def scan(text: Any) -> list[dict[str, str]]:
    """Riesgos encontrados: [{"level": "BLOCK"|"WARN", "match", "why"}]."""
    t = normalize(text)
    out = []
    for level, patterns in (("BLOCK", BLOCK), ("WARN", WARN)):
        for pat, why in patterns:
            m = re.search(pat, t, re.I)
            if m:
                out.append({"level": level, "match": m.group(0), "why": why})
    return out


def is_clean(*texts: Any) -> bool:
    return not any(r["level"] in ("BLOCK", "WARN") for t in texts for r in scan(t))


def special_categories_needed(*texts: Any) -> set[str]:
    t = normalize(" ".join(str(x or "") for x in texts))
    return {cat for cat, pat in SPECIAL_LEXICON.items() if re.search(pat, t, re.I)}


# Compatibilidad: lista plana (patrón, motivo) usada por tests y herramientas antiguas
POLICY_PATTERNS: list[tuple[str, str]] = BLOCK + WARN
