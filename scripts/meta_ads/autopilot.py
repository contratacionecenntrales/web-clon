"""Autopiloto diario de la agencia: medir → corregir → parar → probar → proponer escalado.

Qué hace SOLO (si la persona lo habilitó en config/account.json → "autopilot"):
  * PAUSAR anuncios con decisión PAUSAR (pausar reduce gasto), con salvaguardas.
  * CREAR EN PAUSA iteraciones de copy (mismo asset, hook nuevo con la metodología de oferta) para anuncios
    fatigados/en ITERAR y ganadores, SOLO en ad sets de TEST (o en el ad set de test configurado): añadir anuncios
    a un ad set de escalado reiniciaría su aprendizaje.
Qué NUNCA hace: activar anuncios, subir presupuestos, cambiar pujas. Eso queda como PROPUESTA en la bandeja
de aprobaciones (state.py), agrupada por ad set y con enfriamiento de 48 h entre subidas.

Salvaguardas (si falla cualquiera, no se ejecuta ninguna acción automática, solo propuestas):
  * autopilot.enabled === true (booleano real); cada acción tiene su interruptor (auto_pause, auto_create_iterations).
  * Una sola ejecución real por cuenta y día (idempotencia) y bloqueo contra ejecuciones simultáneas.
  * Datos frescos (fin del periodo ≤ max_data_age_days, en la zona horaria de la cuenta) y sin tracking roto.
  * Nunca deja un ad set de escalado/retargeting sin anuncios activos; en TEST apaga el concepto perdedor.
  * Límite de pausas e iteraciones por ejecución; tope de iteraciones abiertas y enfriamiento por anuncio.
  * Anuncios protegidos por ID (protect_ids) — los nombres los puede cambiar cualquiera; `protect` por nombre se
    mantiene solo como ayuda adicional.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .api_client import MetaAdsClient, MetaAPIError, SpendSafetyError
from .creator import clone_ad_with_new_copy
from .hormozi import ad_copy, hooks, more_better_new
from .policy import is_clean, special_categories_needed
from .rules import ITERATE, KILL, SCALE, load_rules

BOOL_KEYS = ("enabled", "auto_pause", "auto_create_iterations", "pause_losing_test_adsets")
INT_KEYS = {"max_pauses_per_run": (0, 50), "max_iterations_per_run": (0, 50), "iterations_per_ad": (1, 5),
            "min_active_ads_per_adset": (1, 20), "max_data_age_days": (0, 30), "max_open_iterations_per_ad": (1, 20),
            "iteration_cooldown_days": (0, 30), "proposal_expiry_days": (1, 60)}
DEFAULTS: dict[str, Any] = {
    "enabled": False, "auto_pause": False, "auto_create_iterations": False, "pause_losing_test_adsets": True,
    "max_pauses_per_run": 3, "max_iterations_per_run": 4, "iterations_per_ad": 2, "min_active_ads_per_adset": 1,
    "max_data_age_days": 2, "max_open_iterations_per_ad": 4, "iteration_cooldown_days": 3, "proposal_expiry_days": 7,
    "protect": [], "protect_ids": [], "iterations_test_adset_id": "",
}
ACTIVE_STATES = {"ACTIVE", "ACTIVE_LEARNING", "LEARNING_LIMITED", "IN_PROCESS", "WITH_ISSUES", ""}


def validate_settings(raw: Any) -> list[str]:
    """Errores de tipo en account.autopilot (se usan también en config.check_account)."""
    if raw is None:
        return []
    if not isinstance(raw, dict):
        return ["autopilot debe ser un objeto"]
    errs = []
    for k in BOOL_KEYS:
        if k in raw and not isinstance(raw[k], bool):
            errs.append(f"autopilot.{k} debe ser true o false sin comillas (valor: {raw[k]!r})")
    for k, (lo, hi) in INT_KEYS.items():
        if k in raw and (isinstance(raw[k], bool) or not isinstance(raw[k], int) or not lo <= raw[k] <= hi):
            errs.append(f"autopilot.{k} debe ser un entero entre {lo} y {hi}")
    for k in ("protect", "protect_ids"):
        if k in raw and not isinstance(raw[k], list):
            errs.append(f"autopilot.{k} debe ser una lista")
    unknown = set(raw) - set(DEFAULTS) - {"_doc"}
    if unknown:
        errs.append(f"autopilot: claves desconocidas {sorted(unknown)} (¿errata?)")
    return errs


def settings(account: dict[str, Any]) -> dict[str, Any]:
    raw = account.get("autopilot") or {}
    errs = validate_settings(raw)
    cfg = dict(DEFAULTS)
    if not errs:
        cfg.update({k: v for k, v in raw.items() if k in DEFAULTS})
    cfg["config_errors"] = errs
    if errs:
        cfg["enabled"] = False            # config dudosa → no se automatiza nada
    cfg["protect"] = [str(p).lower() for p in cfg.get("protect") or []]
    cfg["protect_ids"] = {str(p) for p in cfg.get("protect_ids") or []}
    return cfg


def account_today(account: dict[str, Any]) -> dt.date:
    """Fecha de HOY en la zona horaria de la cuenta publicitaria (no la del servidor)."""
    tz = account.get("timezone") or account.get("timezone_name")
    if tz:
        try:
            from zoneinfo import ZoneInfo
            return dt.datetime.now(ZoneInfo(str(tz))).date()
        except Exception:  # noqa: BLE001 — zona no válida o sin tzdata: se usa la local
            pass
    return dt.date.today()


def _gates(analysis: dict[str, Any], cfg: dict[str, Any], today: dt.date) -> list[str]:
    problems = list(cfg.get("config_errors") or [])
    if not cfg["enabled"]:
        problems.append("Autopiloto deshabilitado (account.autopilot.enabled = false)")
    if analysis.get("level") != "ad":
        problems.append("El análisis no es a nivel anuncio: no se puede actuar con precisión")
    until = (analysis.get("period") or {}).get("until") or ""
    try:
        age = (today - dt.date.fromisoformat(until)).days
        if age > cfg["max_data_age_days"]:
            problems.append(f"Datos con {age} días de antigüedad (> {cfg['max_data_age_days']}): no se actúa con datos viejos")
    except ValueError:
        problems.append("Periodo del análisis desconocido: no se puede comprobar la frescura de los datos")
    for al in analysis.get("alerts", []):
        if al["level"] == "critical" and re.search(r"tracking|Conversiones a 0", al["text"], re.I):
            problems.append(f"Posible tracking roto («{al['text'][:80]}»): no se pausa nada hasta revisarlo")
    return problems


def _protected(item: dict, cfg: dict) -> bool:
    if str(item.get("id")) in cfg["protect_ids"]:
        return True
    name = str(item.get("name", "")).lower()
    return any(p and p in name for p in cfg["protect"])


def _is_test_adset(name: str) -> bool:
    return bool(re.search(r"(^|_)TEST(_|$)", str(name or "").upper()))


def plan_actions(analysis: dict[str, Any], account: dict[str, Any], today: dt.date | None = None,
                 state: Any = None) -> dict[str, Any]:
    """Decide (sin ejecutar) qué hacer hoy. Determinista y testeable. `state` (StateStore) es opcional."""
    today = today or account_today(account)
    cfg = settings(account)
    gates = _gates(analysis, cfg, today)
    if state is not None and state.run_done_today(today.isoformat()):
        gates.append("Ya hubo una ejecución real hoy para esta cuenta: no se repiten acciones (idempotencia)")
    items = [i for i in analysis.get("items", []) if i.get("level") == "ad"]
    offer = account.get("offer") if isinstance(account.get("offer"), dict) and account["offer"].get("dream_outcome") else None
    rules = load_rules(None, account.get("decision_rules_overrides"))

    active_by_adset: dict[str, int] = defaultdict(int)
    for i in items:
        if str(i.get("status") or "").upper() in ACTIVE_STATES:
            active_by_adset[i.get("adset_id") or i.get("adset_name") or "?"] += 1

    actions: list[dict[str, Any]] = []
    pauses = 0
    for i in sorted((x for x in items if x["decision"] == KILL), key=lambda x: -x["spend"]):
        adset = i.get("adset_id") or i.get("adset_name") or "?"
        base = {"type": "PAUSE", "ad_id": i["id"], "ad_name": i["name"], "adset": i.get("adset_name"),
                "adset_id": i.get("adset_id"), "spend": i["spend"], "reason": "; ".join(i["reasons"])}
        status = str(i.get("status") or "").upper()
        if status and status not in ACTIVE_STATES:
            actions.append({**base, "mode": "OMITIDA", "why": f"Ya no está activo ({status})"})
            continue
        if _protected(i, cfg):
            actions.append({**base, "mode": "PROPUESTA", "why": "Anuncio protegido: requiere decisión humana"})
            continue
        if active_by_adset[adset] - 1 < cfg["min_active_ads_per_adset"] and not (
                _is_test_adset(i.get("adset_name")) and cfg["pause_losing_test_adsets"]):
            actions.append({**base, "mode": "PROPUESTA", "why": "Es el último anuncio activo del ad set: pausarlo pararía "
                                                                "el conjunto. Revisa y lanza una iteración antes."})
            continue
        if gates or not cfg["auto_pause"] or pauses >= cfg["max_pauses_per_run"]:
            why = gates[0] if gates else ("auto_pause desactivado" if not cfg["auto_pause"]
                                          else f"Límite de {cfg['max_pauses_per_run']} pausas por ejecución")
            actions.append({**base, "mode": "PROPUESTA", "why": why})
            continue
        actions.append({**base, "mode": "AUTO"})
        active_by_adset[adset] -= 1
        pauses += 1

    # Escalado: SIEMPRE propuesta, una por ad set (dueño del presupuesto), con enfriamiento entre subidas
    step = rules["scale"]["budget_step_pct"]
    cooldown_h = rules["scale"]["min_hours_between_steps"]
    by_adset: dict[str, list[dict]] = defaultdict(list)
    for i in (x for x in items if x["decision"] == SCALE):
        by_adset[i.get("adset_id") or i.get("adset_name") or i["id"]].append(i)
    store = (analysis.get("growth") or {}).get("store") or {}
    scale_plan = (analysis.get("growth") or {}).get("scale") or {}
    store_block = None
    if store.get("profitable") is False:
        store_block = (f"La tienda pierde dinero tras publicidad (MER {store.get('mer')}): no se proponen subidas "
                       "de gasto hasta volver a beneficio, aunque Meta muestre buen ROAS")
    elif (store.get("meta_attribution_share") or 0) > 1:
        store_block = ("Meta se atribuye más ventas de las que registra la tienda: escalado en espera hasta revisar "
                       "la medición (píxel/CAPI)")
    for adset_key, winners in by_adset.items():
        names = ", ".join(w["name"] for w in winners)
        base = {"type": "SCALE", "mode": "PROPUESTA", "adset_id": adset_key, "adset": winners[0].get("adset_name"),
                "ad_name": names, "ads": [w["id"] for w in winners],
                "proposal": f"Subir +{step}% el presupuesto del ad set «{winners[0].get('adset_name')}» (si la campaña usa "
                            "presupuesto de campaña, súbelo en la campaña), o graduar los ganadores a la campaña de escalado",
                "reason": " | ".join("; ".join(w["reasons"]) for w in winners),
                "why": "Aumentar gasto requiere aprobación humana"}
        if store_block:
            actions.append({**base, "mode": "OMITIDA", "why": store_block})
            continue
        if scale_plan.get("verdict") in ("REDUCIR", "NO ESCALAR"):
            base["why"] += (f" · Aviso ecommerce: el plan de escalado de la cuenta dice {scale_plan['verdict']}; "
                            "sube este ad set solo si compensas recortando perdedores")
        last = state.last_approved("SCALE", adset_key) if state is not None else None
        if last:
            hours = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(last)).total_seconds() / 3600
            if hours < cooldown_h:
                actions.append({**base, "mode": "OMITIDA", "why": f"Enfriamiento: última subida aprobada hace "
                                                                  f"{hours:.0f} h (< {cooldown_h} h)"})
                continue
        actions.append(base)

    # Iteraciones (Better): copy nuevo sobre el asset de anuncios en ITERAR/fatiga y de ganadores
    iters = 0
    sources = [x for x in items if x["decision"] == ITERATE or x.get("fatigue")] + \
              [x for x in items if x["decision"] == SCALE]
    seen: set[str] = set()
    for i in sources:
        if i["id"] in seen:
            continue
        seen.add(i["id"])
        angle = _angle_of(i["name"])
        target_adset = cfg["iterations_test_adset_id"] or (i.get("adset_id") if _is_test_adset(i.get("adset_name")) else "")
        stats = state.iteration_stats(i["id"], 30, today) if state is not None else {"open": 0, "last_day": None,
                                                                                     "used_hooks": set()}
        variants = _variants(offer, angle, i["name"], cfg["iterations_per_ad"], today, stats["used_hooks"]) if offer else []
        base = {"type": "ITERATE", "source_ad_id": i["id"], "source_ad_name": i["name"], "adset_id": target_adset or None,
                "source_adset": i.get("adset_name"), "angle": angle, "variants": variants,
                "reason": "Ganador: probar nuevos hooks sobre el mismo asset (More → Better)" if i["decision"] == SCALE
                else "; ".join(i["reasons"])}
        why = None
        if not offer:
            why = "Sin account.offer: define la oferta para generar copies"
        elif not variants:
            why = ("Sin variantes limpias disponibles (hooks ya usados o con riesgo de políticas de Meta): revisa la "
                   "oferta (proof/guarantee sin claims) o crea creatividad nueva")
        elif not target_adset:
            why = ("El anuncio está en un ad set de escalado: añadir anuncios reiniciaría su aprendizaje. Configura "
                   "autopilot.iterations_test_adset_id para probar las iteraciones en un ad set de TEST")
        elif stats["open"] >= cfg["max_open_iterations_per_ad"]:
            why = f"Ya hay {stats['open']} iteraciones abiertas de este anuncio (máx. {cfg['max_open_iterations_per_ad']})"
        elif stats["last_day"] and (today - dt.date.fromisoformat(stats["last_day"])).days < cfg["iteration_cooldown_days"]:
            why = f"Enfriamiento: última iteración el {stats['last_day']} (< {cfg['iteration_cooldown_days']} días)"
        elif gates or not cfg["auto_create_iterations"] or iters >= cfg["max_iterations_per_run"]:
            why = gates[0] if gates else ("auto_create_iterations desactivado" if not cfg["auto_create_iterations"]
                                          else f"Límite de {cfg['max_iterations_per_run']} iteraciones por ejecución")
        if why:
            actions.append({**base, "mode": "PROPUESTA", "why": why})
        else:
            actions.append({**base, "mode": "AUTO"})
            iters += 1

    summary = {"decisions": [{"name": i["name"], "decision": i["decision"]} for i in items]}
    return {"date": today.isoformat(), "settings": {k: (sorted(v) if isinstance(v, set) else v) for k, v in cfg.items()},
            "gates": gates, "actions": actions, "more_better_new": more_better_new(summary),
            "counts": {k: sum(1 for a in actions if a["type"] == k) for k in ("PAUSE", "SCALE", "ITERATE")}}


ANGLE_FROM_NAME = [("DOLOR", r"DOLOR|PAIN"), ("DESEO", r"DESEO|DESIRE"), ("PRUEBA_SOCIAL", r"PRUEBA|SOCIAL|TESTIMONI|UGC"),
                   ("OBJECION", r"OBJECION|PRECIO"), ("MECANISMO", r"MECANISMO|DEMO"), ("URGENCIA_OFERTA", r"OFERTA|URGENCIA|BF|PROMO")]


def _angle_of(name: str) -> str:
    up = (name or "").upper()
    return next((a for a, pat in ANGLE_FROM_NAME if re.search(pat, up)), "DESEO")


def _variants(offer: dict, angle: str, source_name: str, n: int, today: dt.date,
              used_hooks: set[str] | None = None) -> list[dict[str, str]]:
    used = used_hooks or set()
    all_hooks = hooks(offer, 80)
    pool = [h for h in all_hooks if h["angle"] == angle and h["hook"] not in used] or \
           [h for h in all_hooks if h["hook"] not in used]
    lead_ad = bool(offer.get("lead_magnet"))
    stamp = today.strftime("%y%m%d")
    base = re.sub(r"[^A-Z0-9_]+", "_", source_name.upper())[:40].strip("_")
    out = []
    for h in pool:
        if len(out) >= n:
            break
        cp = ad_copy(offer, h["hook"], angle, lead_ad, variant=len(out))
        texts = [cp[x] for x in ("hook", "primary_text", "headline", "description")]
        # Filtro de políticas: el autopiloto NUNCA crea copies con riesgo (ni de categoría especial no declarada)
        if not is_clean(*texts) or special_categories_needed(*texts):
            continue
        out.append({"name": f"{base}_IT{stamp}_{len(out) + 1}", **{x: cp[x] for x in ("hook", "primary_text", "headline", "description")}})
    return out


def execute_actions(plan: dict[str, Any], client: MetaAdsClient | None, account_id: str, state: Any = None,
                    run_key: str = "") -> dict[str, Any]:
    """Ejecuta SOLO las acciones en modo AUTO. Sin cliente (o dry-run) registra lo que haría."""
    day = plan["date"]
    for a in plan["actions"]:
        if a["mode"] != "AUTO":
            continue
        if client is None or client.dry_run:
            a["result"] = "SIMULADO (no se envió nada a Meta)"
            continue
        try:
            if a["type"] == "PAUSE":
                client.pause(a["ad_id"])
                a["result"] = "PAUSADO"
                if state is not None:
                    state.record_action(run_key, day, "PAUSE", a["ad_id"], a["ad_name"], "PAUSADO", {"reason": a["reason"]})
            elif a["type"] == "ITERATE":
                a["created"] = []
                for v in a["variants"]:
                    if state is not None and state.name_exists(v["name"]):
                        continue                                        # ya creada en otra ejecución
                    created = clone_ad_with_new_copy(client, account_id, a["source_ad_id"], v, v["name"], a.get("adset_id"))
                    a["created"].append(created)                        # se registra en cuanto existe
                    if state is not None:
                        state.record_iteration(a["source_ad_id"], created, v["name"], v["hook"], day)
                        state.record_action(run_key, day, "ITERATE", created["ad_id"], v["name"], "CREADO EN PAUSA",
                                            {"source": a["source_ad_id"], "hook": v["hook"]})
                a["result"] = f"CREADAS {len(a['created'])} EN PAUSA"
            else:   # SCALE es siempre PROPUESTA
                a["result"] = "IGNORADO"
        except (MetaAPIError, SpendSafetyError) as e:
            done = len(a.get("created") or [])
            a["result"] = f"ERROR: {e}" + (f" (ya creadas {done} en pausa, ver 'created')" if done else "")
            if state is not None:
                state.record_action(run_key, day, a["type"], a.get("ad_id") or a.get("source_ad_id", ""),
                                    a.get("ad_name") or a.get("source_ad_name", ""), "ERROR", {"error": str(e)})
    return plan


def run(analysis: dict[str, Any], account: dict[str, Any], client: MetaAdsClient | None = None,
        out_dir: str | Path | None = None, today: dt.date | None = None, state: Any = None,
        notify: bool = True) -> dict[str, Any]:
    today = today or account_today(account)
    executing = bool(client and not client.dry_run)
    if state is not None and executing:
        with state.lock():
            return _run_locked(analysis, account, client, out_dir, today, state, notify)
    return _run_locked(analysis, account, client, out_dir, today, state, notify)


def _run_locked(analysis, account, client, out_dir, today, state, notify) -> dict[str, Any]:
    executing = bool(client and not client.dry_run)
    plan = plan_actions(analysis, account, today, state)
    run_key = state.start_run(plan["date"], executing) if state is not None else ""
    execute_actions(plan, client, str(account.get("ad_account_id") or ""), state, run_key)
    plan["executed"] = executing
    errors = [a for a in plan["actions"] if str(a.get("result", "")).startswith("ERROR")]
    plan["status"] = "errores_parciales" if errors else ("bloqueado" if plan["gates"] and account.get("autopilot", {}).get(
        "enabled") is True else "ok")
    if state is not None:
        cfg = plan["settings"]
        state.expire_old(today, cfg.get("proposal_expiry_days", 7))
        for a in plan["actions"]:
            if a["mode"] == "PROPUESTA":
                obj = str(a.get("adset_id") or a.get("ad_id") or a.get("source_ad_id") or "")
                pid, _ = state.add_proposal(plan["date"], a["type"], obj, a.get("ad_name") or a.get("source_ad_name") or "",
                                            {k: v for k, v in a.items() if k not in ("variants",)})
                a["proposal_id"] = pid
        for i in analysis.get("items", []):          # banco de ganadores (memoria de qué funciona)
            if i.get("decision") == SCALE:
                state.learn(plan["date"], "winner", i["name"], {"ad_id": i["id"], "cpa": i.get("cpa"), "roas": i.get("roas"),
                                                                "conversions": i.get("conversions"), "angle": _angle_of(i["name"])})
        state.finish_run(run_key, "ok" if not errors else "partial", plan["counts"])
        plan["pending_approvals"] = len(state.proposals("pending"))
    if out_dir:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        (out / f"autopilot_{stamp}.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1, default=str),
                                                     encoding="utf-8")
        (out / f"autopilot_{stamp}.md").write_text(render_markdown(plan), encoding="utf-8")
        plan["files"] = {"json": str(out / f"autopilot_{stamp}.json"), "md": str(out / f"autopilot_{stamp}.md")}
    if notify:
        from .notify import notify_autopilot
        plan["notified"] = notify_autopilot(plan, account)
    return plan


def render_markdown(plan: dict[str, Any]) -> str:
    L = [f"# Autopiloto Meta Ads — {plan['date']}", ""]
    if plan["gates"]:
        L += ["**Acciones automáticas bloqueadas:**"] + [f"- {g}" for g in plan["gates"]] + [""]
    L += ["| Tipo | Modo | Anuncio | Resultado / motivo |", "|---|---|---|---|"]
    for a in plan["actions"]:
        name = a.get("ad_name") or a.get("source_ad_name")
        res = a.get("result") or a.get("why") or ""
        pid = f" (propuesta {a['proposal_id']})" if a.get("proposal_id") else ""
        L.append(f"| {a['type']} | {a['mode']} | {name} | {res}{pid} — {a.get('reason', '')} |")
    L += ["", "## More → Better → New"] + [f"- **{m['step']}**: {m['action']}" for m in plan["more_better_new"]]
    L += ["", "_Las PROPUESTAS esperan aprobación humana: `metaads approvals` o la bandeja de la app._"]
    return "\n".join(L) + "\n"
