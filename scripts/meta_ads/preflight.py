"""Comprobaciones ANTES de gastar: que la medición y la web no tiren el dinero de la prueba.

Revisa, sin escribir nada en Meta:
  * el spec pasa la auditoría (validación) y está todo en PAUSED;
  * la economía del pedido es positiva (si la cuenta es ecommerce);
  * el píxel existe, ha disparado en las últimas 48 h y ha recibido el evento de optimización (Purchase, Lead…)
    en los últimos 7 días;
  * cada URL de destino responde 200 por https y carga en < 3 s (aviso) / < 8 s (bloqueo), y lleva UTMs.

Resultado: OK · AVISOS · BLOQUEADO. Lo BLOQUEADO no debe crearse hasta resolverlo.
"""
from __future__ import annotations

import datetime as dt
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from .validation import validate_spec

EVENT_NAMES = {"PURCHASE": "Purchase", "LEAD": "Lead", "COMPLETE_REGISTRATION": "CompleteRegistration",
               "ADD_TO_CART": "AddToCart", "INITIATED_CHECKOUT": "InitiateCheckout", "VIEW_CONTENT": "ViewContent"}
SLOW_S, TOO_SLOW_S = 3.0, 8.0
UrlFetcher = Callable[[str], dict[str, Any]]


def fetch_url(url: str, timeout: float = 10.0) -> dict[str, Any]:
    """GET real (lee solo el principio): estado, URL final tras redirecciones y segundos hasta la respuesta."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; metaads-preflight)"})
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — solo https comprobado antes
            r.read(2048)
            return {"status": r.status, "final_url": r.geturl(), "seconds": time.monotonic() - t0}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "final_url": url, "seconds": time.monotonic() - t0}
    except Exception as e:  # noqa: BLE001 — DNS, TLS, timeout… se informa como fallo de la URL
        return {"status": None, "final_url": url, "seconds": time.monotonic() - t0, "error": type(e).__name__}


def _parse_ts(v: Any) -> dt.datetime | None:
    if not v:
        return None
    s = str(v).replace("Z", "+00:00")
    if len(s) > 5 and s[-5] in "+-" and s[-3] != ":":
        s = s[:-2] + ":" + s[-2:]                       # 2026-12-20T10:00:00+0000 → +00:00
    try:
        d = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def run(spec: dict[str, Any], account: dict[str, Any] | None = None, client: Any = None,
        http: bool = True, fetcher: UrlFetcher | None = None, now: dt.datetime | None = None) -> dict[str, Any]:
    checks: list[dict[str, str]] = []

    def add(name: str, level: str, detail: str) -> None:
        checks.append({"check": name, "level": level, "detail": detail})

    now = now or dt.datetime.now(dt.timezone.utc)
    account = account or {}
    rep = validate_spec(spec, account)
    if rep.errors:
        add("Auditoría del spec", "BLOQUEA", f"{len(rep.errors)} error(es): " + "; ".join(rep.errors[:3]))
    else:
        add("Auditoría del spec", "OK", f"0 errores · {len(rep.warnings)} avisos")

    if isinstance(account.get("ecommerce"), dict):
        from .ecommerce import EcomError, unit_economics
        try:
            ue = unit_economics(account["ecommerce"])
            if ue["contribution"] <= 0:
                add("Economía del pedido", "BLOQUEA", "Cada pedido pierde dinero antes de publicidad: no hay ROAS que "
                                                       "lo arregle")
            else:
                add("Economía del pedido", "OK", f"Contribución {ue['contribution']} por pedido · ROAS de equilibrio "
                                                 f"{ue['breakeven_roas']}")
        except EcomError as e:
            add("Economía del pedido", "AVISO", str(e))

    # ---------- píxel
    events = {str((a.get("promoted_object") or {}).get("custom_event_type") or "").upper()
              for a in spec.get("adsets") or []} - {""}
    # Manda el píxel del conjunto (es el que optimiza); el del spec es solo el valor por defecto
    pixel_id = str(next(((a.get("promoted_object") or {}).get("pixel_id") for a in spec.get("adsets") or []
                         if (a.get("promoted_object") or {}).get("pixel_id")), None) or spec.get("pixel_id") or "")
    if events and not pixel_id.strip("0"):
        add("Píxel", "BLOQUEA", "El spec optimiza a un evento del píxel pero no tiene pixel_id real")
    elif events and client is None:
        add("Píxel", "AVISO", "Sin conexión a Meta (token): revisa a mano en el Administrador de eventos que el píxel "
                              f"recibe {', '.join(sorted(events))} con valor y moneda")
    elif events:
        try:
            info = client.pixel(pixel_id)
            last = _parse_ts(info.get("last_fired_time"))
            if info.get("is_unavailable"):
                add("Píxel", "BLOQUEA", "Meta marca el píxel como no disponible")
            elif last is None:
                add("Píxel", "BLOQUEA", "El píxel nunca ha disparado")
            elif now - last > dt.timedelta(hours=48):
                add("Píxel", "BLOQUEA", f"El píxel no dispara desde {last:%Y-%m-%d %H:%M} UTC (> 48 h)")
            else:
                add("Píxel", "OK", f"Último disparo {last:%Y-%m-%d %H:%M} UTC")
            counts = client.pixel_event_counts(pixel_id, int((now - dt.timedelta(days=7)).timestamp()))
            for ev in sorted(events):
                name = EVENT_NAMES.get(ev, ev.title())
                n = counts.get(name, 0)
                if n <= 0:
                    add(f"Evento {name}", "BLOQUEA", f"Meta no ha recibido {name} en 7 días: optimizar a un evento sin "
                                                    "datos tira el presupuesto (revisa píxel/CAPI o baja de evento)")
                elif ev == "PURCHASE" and n < 10:
                    add(f"Evento {name}", "AVISO", f"Solo {n:.0f} {name} en 7 días: aprendizaje lento; comprueba que "
                                                   "llega con value y currency")
                else:
                    add(f"Evento {name}", "OK", f"{n:.0f} en 7 días (comprueba en el Administrador de eventos que "
                                                "lleva value/currency y deduplicación píxel+CAPI)")
        except Exception as e:  # noqa: BLE001 — un fallo de lectura no debe ocultarse ni romper el resto
            add("Píxel", "AVISO", f"No se pudo leer el píxel ({type(e).__name__}): revísalo a mano")

    # ---------- URLs
    links = sorted({str(c.get("link") or "") for c in spec.get("creatives") or [] if c.get("format") != "CATALOG"}
                   - {""})
    for c in spec.get("creatives") or []:
        if "utm_" not in str(c.get("link", "")) + str(c.get("url_tags", "")):
            add("UTMs", "AVISO", f"«{c.get('name')}» sin UTMs: no podrás cruzar ventas por anuncio en la tienda")
            break
    for url in links:
        if not url.startswith("https://"):
            add(f"URL {url}", "BLOQUEA", "No es https")
            continue
        if not http:
            add(f"URL {url}", "AVISO", "No comprobada (sin red): ábrela en el móvil antes de crear")
            continue
        r = (fetcher or fetch_url)(url)
        st, sec = r.get("status"), float(r.get("seconds") or 0)
        if st is None or st >= 400:
            add(f"URL {url}", "BLOQUEA", f"No responde ({st or r.get('error', 'error')}): el tráfico pagado iría a un error")
        elif not str(r.get("final_url", url)).startswith("https://"):
            add(f"URL {url}", "BLOQUEA", f"Redirige a una URL sin https ({r.get('final_url')})")
        elif sec > TOO_SLOW_S:
            add(f"URL {url}", "BLOQUEA", f"Tarda {sec:.1f} s en responder: la mayoría se irá antes de ver la página")
        elif sec > SLOW_S:
            add(f"URL {url}", "AVISO", f"Responde en {sec:.1f} s (> {SLOW_S:.0f} s): cada segundo extra baja la conversión")
        else:
            add(f"URL {url}", "OK", f"{st} en {sec:.1f} s")

    levels = {c["level"] for c in checks}
    status = "BLOQUEADO" if "BLOQUEA" in levels else ("AVISOS" if "AVISO" in levels else "OK")
    return {"status": status, "checks": checks,
            "summary": {k: sum(1 for c in checks if c["level"] == k) for k in ("BLOQUEA", "AVISO", "OK")}}


def render(res: dict[str, Any]) -> str:
    icon = {"BLOQUEA": "✗", "AVISO": "!", "OK": "✓"}
    lines = [f"PREFLIGHT: {res['status']}"]
    lines += [f"  {icon[c['level']]} {c['check']}: {c['detail']}" for c in res["checks"]]
    if res["status"] == "BLOQUEADO":
        lines.append("No crees esta campaña hasta resolver lo marcado con ✗.")
    return "\n".join(lines)
