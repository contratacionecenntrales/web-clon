"""Notificaciones (webhook compatible con Slack/Teams/Make/Zapier/n8n) del autopiloto y alertas.

Configura `META_ADS_NOTIFY_WEBHOOK` (variable de entorno) o `account.notify.webhook_url`. Solo https.
Se envía un JSON {"text": "...", "event": {...}}: Slack lo muestra tal cual; Make/Zapier/n8n pueden reenviarlo
a WhatsApp, email o Teams. Nunca incluye tokens.
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Any


def webhook_url(account: dict[str, Any]) -> str | None:
    url = os.environ.get("META_ADS_NOTIFY_WEBHOOK") or (account.get("notify") or {}).get("webhook_url")
    return url if isinstance(url, str) and url.startswith("https://") else None


def send(url: str, text: str, event: dict[str, Any], timeout: int = 10) -> bool:
    body = json.dumps({"text": text, "event": event}, ensure_ascii=False, default=str).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception:  # noqa: BLE001 — una notificación fallida nunca debe parar el autopiloto
        return False


def _clean(name: Any) -> str:
    """Nombre seguro para Slack/WhatsApp: sin marcado, enlaces ni menciones (los nombres vienen de Meta)."""
    import re
    t = re.sub(r"https?://\S+|<[^>]*>|[*_~`|<>@#!\[\]()]", "", str(name or ""))
    return " ".join(t.split())[:60]


def summarize(plan: dict[str, Any], account: dict[str, Any]) -> str:
    name = _clean(account.get("account_name") or account.get("ad_account_id") or "cuenta")
    done = [a for a in plan["actions"] if a["mode"] == "AUTO"]
    pauses = [a for a in done if a["type"] == "PAUSE" and a.get("result") == "PAUSADO"]
    iters = sum(len(a.get("created") or []) for a in done if a["type"] == "ITERATE")
    props = [a for a in plan["actions"] if a["mode"] == "PROPUESTA"]
    errors = [a for a in plan["actions"] if str(a.get("result", "")).startswith("ERROR")]
    lines = [f"Autopiloto Meta Ads · {name} · {plan['date']}"]
    if pauses:
        lines.append(f"⏸ Pausados {len(pauses)}: " + ", ".join(_clean(a["ad_name"]) for a in pauses[:5]))
    if iters:
        lines.append(f"🧪 {iters} anuncios nuevos creados EN PAUSA (actívalos tras revisar)")
    if props:
        lines.append(f"📝 {len(props)} propuestas esperan tu aprobación")
    if errors:
        lines.append(f"⚠️ {len(errors)} errores: revisa el informe")
    if plan.get("gates") and account.get("autopilot", {}).get("enabled") is True:
        lines.append("🛑 Acciones automáticas bloqueadas: " + _clean(plan["gates"][0]))
    return "\n".join(lines)


def notify_autopilot(plan: dict[str, Any], account: dict[str, Any]) -> bool:
    url = webhook_url(account)
    if not url:
        return False
    interesting = any(a["mode"] == "AUTO" for a in plan["actions"]) or plan.get("status") in ("errores_parciales", "bloqueado")
    if not interesting and not any(a["mode"] == "PROPUESTA" for a in plan["actions"]):
        return False
    return send(url, summarize(plan, account), {"type": "autopilot", "date": plan["date"], "counts": plan["counts"],
                                                "status": plan.get("status"), "executed": plan.get("executed")})
