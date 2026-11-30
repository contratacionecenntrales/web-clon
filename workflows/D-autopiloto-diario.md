# Workflow D — Autopiloto diario (medir → corregir → parar → probar → proponer)

**Comando:** `/autopiloto` · **CLI:** `python3 scripts/metaads.py autopilot [--execute] [--crm crm.csv]`
**Programación:** una vez al día (cron, tarea programada de Claude Code o Jarvis `meta_ads_autopilot`).

## Qué hace cada día
1. **Medir**: descarga (API) o recibe insights del periodo, del periodo anterior, la serie diaria y los desgloses;
   opcionalmente cruza con el CRM. Genera el dashboard con métricas avanzadas.
2. **Decidir** con `config/decision_rules.json` (PAUSAR / ESCALAR / ITERAR / MANTENER / DATOS INSUFICIENTES).
3. **Actuar** según `config/account.json → autopilot` (lo decide la PERSONA):
   | Acción | Interruptor | Qué ocurre |
   |---|---|---|
   | Pausar perdedores | `auto_pause` | Pausa en Meta (reduce gasto). En ad sets de TEST apaga el concepto perdedor; en escalado nunca deja el ad set vacío |
   | Probar nuevos hooks | `auto_create_iterations` | Clona el anuncio (mismo video/imagen) con copy nuevo de la metodología de oferta, **en PAUSA** |
   | Escalar ganadores | — (siempre propuesta) | Queda en `reports/pending_approvals.json` |
   | Activar anuncios | — (no existe) | Lo hace una persona en Ads Manager |
4. **Informar**: `reports/autopilot_<fecha>.md/.json` + dashboard + cola de aprobaciones.

## Memoria y aprobaciones (nuevo)
- Memoria por cuenta en `data/state/<act_id>.db` (SQLite): ejecuciones, acciones, iteraciones, propuestas y ganadores.
- **Idempotencia**: una sola ejecución real por cuenta y día; bloqueo contra ejecuciones simultáneas.
- **Escalados**: una propuesta por ad set; tras aprobarla, 48 h de enfriamiento antes de proponer otra subida.
- **Iteraciones**: solo en ad sets de TEST (o `iterations_test_adset_id`); máx. iteraciones abiertas por anuncio,
  enfriamiento en días y nunca repite un hook ya probado.
- Bandeja: `python3 scripts/metaads.py approvals [list|approve ID --by «nombre»|reject ID --by «nombre»|history]`
  o la pestaña **Hoy** de la app. Aprobar registra quién y cuándo; el cambio de presupuesto se aplica en Ads Manager.
- Notificaciones: `META_ADS_NOTIFY_WEBHOOK` (https; Slack, o Make/Zapier/n8n → WhatsApp/email).
- Códigos de salida para cron: 0 ok · 2 error de configuración/API · 3 errores parciales · 4 bloqueado por
  salvaguardas · 5 otra ejecución en curso.

## Salvaguardas (si falla una, todo queda como propuesta)
Autopiloto habilitado (booleano real: `"false"` entre comillas NO lo activa) · configuración válida · datos con
≤ `max_data_age_days` días en la zona horaria de la cuenta · sin alerta de tracking roto · una ejecución real al día ·
límite de pausas e iteraciones · anuncios protegidos por ID (`protect_ids`) · análisis a nivel anuncio.

## Activarlo (decisión humana)
```json
"autopilot": {"enabled": true, "auto_pause": true, "auto_create_iterations": true,
              "max_pauses_per_run": 3, "max_iterations_per_run": 4, "iterations_per_ad": 2},
"offer": { … ver templates/oferta-hormozi.json … }
```
Empieza 1 semana en simulación (sin `--execute`), revisa los informes, y después activa.

## Para Claude Code
Ejecuta primero en simulación y presenta el informe. `--execute` solo si la persona lo pide en este turno
(el hook pedirá confirmación). Nunca edites `autopilot` en `config/account.json` por iniciativa propia.
