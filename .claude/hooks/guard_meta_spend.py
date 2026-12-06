#!/usr/bin/env python3
"""PreToolUse hook — guardarraíl de gasto para Meta Ads (Human-in-the-Loop).

Claude Code lo ejecuta antes de cada herramienta MCP de Meta/Facebook y de cada comando Bash.
Lee el evento JSON por stdin y decide:

  * DENY  → poner un objeto en ACTIVE / publicar / reanudar entrega (por nombre de herramienta o por payload,
            aunque la herramienta se llame «get_…» o «preview_…»). Con META_ALLOW_ACTIVATION=1 en el entorno
            (sesión supervisada, decidida por el usuario) pasa a "ask".
  * ASK   → cambios de presupuesto, puja o calendario (en cualquier herramienta); creaciones sin status=PAUSED;
            cualquier otra escritura; código o comandos que pueden escribir en Meta; ediciones de archivos
            protegidos (este hook, permisos, config de cuenta, reglas) desde la terminal.
  * ALLOW → lecturas reales (nombre de lectura y payload sin estados ni claves de escritura) y escrituras que
            solo ponen PAUSED/ARCHIVED.

El CONTENIDO del payload se evalúa antes que el nombre de la herramienta. Fail-closed: si el evento de una
herramienta de Meta no se puede interpretar, se pide confirmación.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Iterable

STATUS_KEYS = {"status", "configured_status", "effective_status", "desired_status", "new_status", "state",
               "status_option", "target_status"}
ACTIVE_VALUES = {"ACTIVE", "ENABLED", "ON", "RESUME", "RESUMED", "LIVE", "PUBLISHED", "UNPAUSED",
                 "INHERITED_FROM_SOURCE"}
SAFE_VALUES = {"PAUSED", "ARCHIVED", "DELETED"}
BUDGET_KEYS = {
    "daily_budget", "lifetime_budget", "budget", "spend_cap", "bid_amount", "bid_cap", "bid_constraints",
    "bid_strategy", "budget_amount", "campaign_budget", "adset_budget", "end_time", "start_time",
    "budget_rebalance_flag", "daily_spend_cap", "lifetime_spend_cap", "roas_average_floor",
    "budget_schedule_specs", "daily_min_spend_target", "lifetime_min_spend_target", "spend_cap_action",
    "bid_adjustments", "min_budget", "max_budget",
}
ACTIVATION_TOKENS = {"activate", "publish", "resume", "enable", "unpause", "launch", "golive", "turnon"}
WRITE_TOKENS = {"create", "update", "edit", "set", "modify", "change", "duplicate", "copy", "post", "upsert",
                "delete", "archive", "add", "remove", "pause", "upload", "write", "patch", "put", "submit",
                "apply", "bulk", "mutate"}
READ_TOKENS = {"get", "list", "read", "fetch", "search", "insights", "insight", "report", "reports", "describe",
               "lookup", "query", "preview", "estimate", "reach", "status", "find", "show", "view", "summary"}


def _tokens(name: str) -> set[str]:
    """'update_adSet-status' -> {'update','ad','set','status','adset',...}: une pares contiguos (turn+on)."""
    parts = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()
    toks = [t for t in re.split(r"[^a-z0-9]+", parts) if t]
    return set(toks) | {a + b for a, b in zip(toks, toks[1:])}


def _walk(obj: Any, depth: int = 0) -> Iterable[tuple[str, Any]]:
    if depth > 25:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k), v
            yield from _walk(v, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            yield "", item                     # permite ver pares {"name": ..., "value": ...} en listas
            yield from _walk(item, depth + 1)
    elif isinstance(obj, str):
        s = obj.strip()
        if s[:1] in "{[":
            try:
                yield from _walk(json.loads(s), depth + 1)
            except ValueError:
                pass


def _status_values(pairs: list[tuple[str, Any]]) -> set[str]:
    out: set[str] = set()

    def add(v: Any) -> None:
        if isinstance(v, str):
            out.add(v.strip().upper())
        elif isinstance(v, list):
            for x in v:
                add(x)
        elif isinstance(v, dict):                       # {"status": {"value": "ACTIVE"}}
            for kk in ("value", "status", "new"):
                if kk in v:
                    add(v[kk])

    for k, v in pairs:
        if k.lower() in STATUS_KEYS:
            add(v)
        if isinstance(v, dict):                         # pares nombre/valor: {"name": "status", "value": "ACTIVE"}
            label = str(v.get("name") or v.get("field") or v.get("key") or "").lower()
            if label in STATUS_KEYS and "value" in v:
                add(v["value"])
    return out


def _strip_read_filters(obj: Any, depth: int = 0) -> Any:
    """Copia sin las claves de filtro de una lectura (filtering, effective_status, *_filter)."""
    if depth > 25:
        return None
    if isinstance(obj, dict):
        return {k: _strip_read_filters(v, depth + 1) for k, v in obj.items()
                if str(k).lower() not in ("filtering", "effective_status", "filter", "filters")
                and not str(k).lower().endswith("_filter")}
    if isinstance(obj, list):
        return [_strip_read_filters(x, depth + 1) for x in obj]
    if isinstance(obj, str) and obj.strip()[:1] in "{[":
        try:
            return _strip_read_filters(json.loads(obj), depth + 1)
        except ValueError:
            return obj
    return obj


BUDGET_PATTERN = re.compile(r"budget|bid|spend_cap|spend_target|min_spend|max_spend", re.I)


def _touches_budget(pairs: list[tuple[str, Any]]) -> bool:
    for k, v in pairs:
        if k.lower() in BUDGET_KEYS or BUDGET_PATTERN.search(k):     # también variantes: daily_budget_cents…
            return True
        if isinstance(v, dict) and str(v.get("name") or v.get("field") or v.get("key") or "").lower() in BUDGET_KEYS:
            return True
    return False


def classify(tool_name: str, tool_input: Any) -> tuple[str, str]:
    """Devuelve (decision, motivo). decision ∈ {allow, ask, deny}."""
    short = tool_name.split("__")[-1]
    toks = _tokens(short)
    write_toks = toks & WRITE_TOKENS
    # "get_ad_set" → tokens {get, ad, set, adset}: "set" ahí es parte de "ad set", no un verbo.
    if write_toks == {"set"} and "adset" in toks:
        write_toks = set()
    activation_name = bool(toks & ACTIVATION_TOKENS)
    read_name = bool(toks & READ_TOKENS) and not write_toks
    # En lecturas, `effective_status` (campo de solo lectura en Meta) y `filtering` son FILTROS, no escrituras
    pairs = list(_walk(_strip_read_filters(tool_input) if read_name else tool_input))
    statuses = _status_values(pairs)
    touches_budget = _touches_budget(pairs)

    # 1) El contenido manda: estado activo o activación por nombre → denegar, se llame como se llame la herramienta
    if activation_name or statuses & ACTIVE_VALUES:
        reason = (f"BLOQUEADO por regla de oro: intento de ACTIVAR/publicar en Meta Ads (herramienta '{short}', "
                  f"estados {sorted(statuses) or '-'}). Los objetos se crean en PAUSED; la activación la hace un "
                  "humano en Ads Manager o en una sesión supervisada habilitada por el usuario.")
        if os.environ.get("META_ALLOW_ACTIVATION") == "1":
            return "ask", reason.replace("BLOQUEADO por regla de oro", "CONFIRMACIÓN REQUERIDA")
        return "deny", reason
    # 2) Presupuesto/puja/calendario en el payload → confirmación, sea cual sea el nombre
    if touches_budget:
        return "ask", (f"Cambio de presupuesto/puja/calendario vía '{short}'. Impacta gasto: confirma solo si el "
                       "usuario lo aprobó explícitamente en este turno.")
    # 3) Lectura real: nombre de lectura y payload sin estados ni presupuestos (fuera de los filtros)
    if read_name and not statuses:
        return "allow", "Lectura"
    if not write_toks:
        return "ask", f"Herramienta de Meta no clasificada ('{short}'). Confirma que es de solo lectura."
    if statuses and statuses <= SAFE_VALUES:
        return "allow", "Escritura segura (PAUSED/ARCHIVED)"
    if write_toks & {"create", "duplicate", "copy", "add", "upload", "post", "upsert", "bulk"}:
        return "ask", (f"Creación vía '{short}' sin status='PAUSED' explícito. Añade status='PAUSED' al payload "
                       "o confirma que el objeto quedará pausado.")
    return "ask", f"Escritura en Meta Ads vía '{short}'. Requiere confirmación humana."


PROTECTED_FILES = re.compile(r"guard_meta_spend\.py|\.claude/settings(\.local)?\.json|config/account\.json|"
                             r"decision_rules\.json")
FILE_WRITE = re.compile(r"\bsed\s+-i|>>?|\btee\b|\bcp\b|\bmv\b|\brm\b|\btruncate\b|\bchmod\b|\bln\b|"
                        r"open\([^)]*['\"][wa]|write_text|\.unlink\(|\bpatch\b", re.I)
META_WRITE_CODE = re.compile(r"MetaAdsClient|\b_request\s*\(|\.pause\s*\(|create_from_spec\s*\(|clone_ad_with_new_copy|"
                             r"\bcreate_(campaign|adset|ad|creative)\s*\(|dry_run\s*=\s*False|execute_actions\s*\(|"
                             r"autopilot\.run\s*\(|decide_(proposal|approval)\s*\(|upload_(image|video|assets)\s*\(|"
                             r"send_conversions\s*\(|/events\b.*\bdata=|capi_sync", re.I)
GRAPH_HOST = re.compile(r"graph\.|facebook|book\.com|fb\.com", re.I)
POSTISH = re.compile(r"(-X\s*POST|--data|\s-d\s|\s-F\s|--form|method\W{0,3}post|\bPOST\b|urlopen\s*\(|"
                     r"requests\.(post|put|patch)|http\.client|Request\s*\()", re.I)
ALLOW_FLAG = re.compile(r"META_ALLOW_ACTIVATION\s*=\s*1\b")


def classify_bash(command: str) -> tuple[str, str]:
    cmd = command or ""
    flat = cmd.replace("'", "").replace('"', "")
    if ALLOW_FLAG.search(flat) and re.search(r"\bexport\b|\benv\b|^\s*META_ALLOW|;\s*META_ALLOW|&&\s*META_ALLOW", flat, re.M):
        return "deny", "BLOQUEADO: solo el usuario puede habilitar la activación supervisada, no Claude."
    activates = re.search(r"\bACTIVE\b|\bENABLED\b", cmd) is not None
    if re.search(r"(create_from_spec\.py|metaads\.py\s+(--client[=\s]\S+\s+)?(create|autopilot|approvals|leads))\b",
                 cmd) and re.search(r"--e\w*|\bapprove\b|\breject\b|\bpostpone\b", cmd):
        return "ask", "Ejecución REAL contra Meta o decisión de aprobación: confirma con el usuario."
    if re.search(r"(^|[\s/'\"=<])\.env(\.\w+)?\b", cmd):
        return "ask", "Acceso al archivo .env (contiene el token de Meta): solo con aprobación del usuario."
    if re.search(r"(127\.0\.0\.1|localhost|\[::1\]):\d+/api/(?!create|approvals/decide|account)", cmd) and \
            POSTISH.search(cmd):
        return "ask", "Petición de escritura a la app web local: las acciones de la app son humanas; confirma."
    if re.search(r"/api/(create|approvals/decide|account)\b", cmd) and POSTISH.search(cmd):
        return "deny", ("BLOQUEADO: crear, aprobar o cambiar la cuenta desde la app web es una acción humana "
                        "(botón + frase/nombre). Usa los comandos de la CLI, que piden confirmación.")
    if META_WRITE_CODE.search(cmd):
        if activates:
            return "deny", "BLOQUEADO: código que usa el cliente de Meta con un estado activo."
        return "ask", "Código que puede escribir en Meta (cliente/creación/pausa/autopiloto): confirma con el usuario."
    if GRAPH_HOST.search(cmd) and POSTISH.search(cmd):
        if activates:
            return "deny", "BLOQUEADO: petición directa a la API de Meta con status ACTIVE."
        return "ask", "Petición de escritura directa a la API de Meta. Usa scripts/ o confirma con el usuario."
    if re.search(r"\$\{?\w+\}?\w*\.(com|net)\b", cmd) and POSTISH.search(cmd):
        return "ask", "Petición HTTP de escritura a un host construido con variables: confirma con el usuario."
    if PROTECTED_FILES.search(cmd) and FILE_WRITE.search(cmd):
        return "ask", ("Modificación de un archivo protegido (hook, permisos, config de cuenta o reglas): solo con "
                       "aprobación del usuario.")
    return "allow", ""


def decide_event(event: Any) -> tuple[str, str]:
    if not isinstance(event, dict):
        return "allow", ""
    tool_name = str(event.get("tool_name") or "")
    tool_input = event.get("tool_input") or {}
    if tool_name == "Bash":
        return classify_bash(str(tool_input.get("command", "")) if isinstance(tool_input, dict) else "")
    m = re.match(r"^mcp__(?P<server>.+?)__", tool_name)
    if m and re.search(r"meta|facebook|(^|[-_])fb([-_]|$)|instagram", m.group("server"), re.I):
        return classify(tool_name, tool_input)
    return "allow", ""


def main() -> int:
    raw = sys.stdin.read()
    try:
        event = json.loads(raw)
    except ValueError:
        if re.search(r"meta[-_]ads|facebook", raw, re.I):   # fail-closed para herramientas de Meta
            decision, reason = "ask", "Evento de herramienta Meta no interpretable: confirma manualmente."
        else:
            return 0
    else:
        decision, reason = decide_event(event)
    if decision == "allow":
        return 0
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                             "permissionDecisionReason": reason}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
