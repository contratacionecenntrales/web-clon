#!/usr/bin/env python3
"""PreToolUse hook — guardarraíl de gasto para Meta Ads (Human-in-the-Loop).

Se ejecuta antes de cada llamada a herramientas `mcp__meta-ads__*` (y a scripts de escritura vía Bash).
Lee el JSON del evento por stdin y decide:

  * DENY  → cualquier intento de poner un objeto en ACTIVE / publicar / reanudar entrega.
            (Se puede relajar a "ask" exportando META_ALLOW_ACTIVATION=1 en una sesión supervisada.)
  * ASK   → cambios de presupuesto, puja o calendario sobre objetos existentes, y cualquier
            creación que no declare explícitamente status=PAUSED.
  * ALLOW → lecturas y creaciones que declaran status=PAUSED (y pausar objetos).

No depende de los nombres exactos de herramientas de Meta: inspecciona el nombre y el payload.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Iterable

STATUS_KEYS = {"status", "configured_status", "effective_status", "desired_status", "new_status"}
ACTIVE_VALUES = {"ACTIVE", "ENABLED", "ON", "RESUME", "LIVE", "PUBLISHED"}
BUDGET_KEYS = {
    "daily_budget", "lifetime_budget", "budget", "spend_cap", "bid_amount", "bid_cap",
    "bid_strategy", "budget_amount", "campaign_budget", "adset_budget", "end_time", "start_time",
}
ACTIVATION_TOKENS = {"activate", "publish", "resume", "enable", "unpause", "launch", "golive", "turnon"}
WRITE_TOKENS = {"create", "update", "edit", "set", "modify", "change", "duplicate", "copy", "post",
                "upsert", "delete", "archive", "add", "remove", "pause", "upload"}


def _tokens(name: str) -> set[str]:
    """'update_adSet-status' -> {'update','ad','set','status'}; también une pares (turn+on -> turnon)."""
    parts = re.sub(r"([a-z])([A-Z])", r"\1_\2", name).lower()
    toks = [t for t in re.split(r"[^a-z0-9]+", parts) if t]
    joined = {a + b for a, b in zip(toks, toks[1:])}
    return set(toks) | joined


def _walk(obj: Any) -> Iterable[tuple[str, Any]]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k), v
            yield from _walk(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk(item)
    elif isinstance(obj, str):
        s = obj.strip()
        if s[:1] in "{[":
            try:
                yield from _walk(json.loads(s))
            except ValueError:
                pass


def classify(tool_name: str, tool_input: Any) -> tuple[str, str]:
    """Devuelve (decision, motivo). decision ∈ {allow, ask, deny}."""
    pairs = list(_walk(tool_input))
    statuses = {str(v).upper() for k, v in pairs if k.lower() in STATUS_KEYS and isinstance(v, str)}
    touches_budget = any(k.lower() in BUDGET_KEYS for k, _ in pairs)
    short = tool_name.split("__")[-1]
    toks = _tokens(short)

    activating = bool(statuses & ACTIVE_VALUES) or bool(toks & ACTIVATION_TOKENS)
    if activating:
        reason = (
            "BLOQUEADO por regla de oro: intento de ACTIVAR/publicar en Meta Ads "
            f"(herramienta '{short}', estados {sorted(statuses) or '-'}). "
            "Los objetos se crean en PAUSED; la activación la hace un humano en Ads Manager "
            "o en una sesión supervisada con META_ALLOW_ACTIVATION=1."
        )
        if os.environ.get("META_ALLOW_ACTIVATION") == "1":
            return "ask", reason.replace("BLOQUEADO", "CONFIRMACIÓN REQUERIDA")
        return "deny", reason

    # "adset" no debe contar como "set": solo tokens completos. "get_adsets" -> lectura.
    write_toks = toks & WRITE_TOKENS
    if toks & {"ad", "ads"} and write_toks == {"set"} and "adset" in short.lower().replace("_", ""):
        write_toks = set()
    if not write_toks:
        return "allow", "Lectura"

    if statuses and statuses <= {"PAUSED", "ARCHIVED", "DELETED"} and not touches_budget:
        return "allow", "Escritura segura (PAUSED/ARCHIVED)"

    if touches_budget:
        return "ask", (
            f"Cambio de presupuesto/puja/calendario vía '{short}'. Es una acción que impacta gasto: "
            "confirma solo si el usuario lo aprobó explícitamente en este turno."
        )
    if write_toks & {"create", "duplicate", "copy", "add", "upload"}:
        return "ask", (
            f"Creación vía '{short}' sin status=PAUSED explícito. Añade status='PAUSED' al payload "
            "o confirma que el objeto quedará pausado."
        )
    return "ask", f"Escritura en Meta Ads vía '{short}'. Requiere confirmación humana."


def classify_bash(command: str) -> tuple[str, str]:
    if re.search(r"scripts/(create_from_spec|meta_write)\.py", command) and "--execute" in command:
        return "ask", "Ejecución real de escritura contra Marketing API (objetos se crean en PAUSED). Confirma."
    if re.search(r"graph\.facebook\.com", command) and re.search(r"-X\s*POST|--data|-d\s|-F\s", command):
        if re.search(r"status[\"']?\s*[:=]\s*[\"']?ACTIVE", command, re.I):
            return "deny", "BLOQUEADO: POST directo a Graph API con status=ACTIVE."
        return "ask", "POST directo a Graph API. Usa scripts/create_from_spec.py o confirma."
    return "allow", ""


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {})

    if tool_name == "Bash":
        decision, reason = classify_bash(str(tool_input.get("command", "")))
    elif tool_name.startswith("mcp__meta-ads__") or tool_name.startswith("mcp__meta_ads__"):
        decision, reason = classify(tool_name, tool_input)
    else:
        return 0

    if decision == "allow":
        return 0
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
