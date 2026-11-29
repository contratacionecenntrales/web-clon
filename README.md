# Sistema Experto Agéntico de Meta Ads

Agencia de performance de Meta Ads (Facebook + Instagram) operada por Claude Code, conectada al
**MCP oficial de Meta** (`https://mcp.facebook.com/ads`) con fallback a la **Marketing API**.
Analítica, disciplinada con el presupuesto y con **Human-in-the-Loop**: todo nace en `PAUSED`, nada se activa solo.

## Inicio rápido
```bash
# 1. Conecta el MCP (ver docs/setup-meta-mcp.md) — en Claude Code: /mcp → meta-ads → Authenticate
# 2. Configura la cuenta
cp config/account.example.json config/account.json   # act_ID, píxel, evento, KPI, topes de presupuesto
# 3. Prueba el dashboard con datos ficticios
python3 scripts/command_center.py --demo --out reports/
# 4. Tests
python3 -m unittest discover -s tests
```
En Claude Code: `/crear-campana`, `/auditoria`, `/command-center`.

## Arquitectura
```
                        ┌──────────────────────────── CLAUDE.md (orquestador + reglas de oro) ───────────────────────────┐
 Usuario ──/comando──►  │  workflows/A  crear campaña   workflows/B  auditoría   workflows/C  command center              │
                        │      │                              │                         │                                │
                        │  Agente 1 Estratega ─► Agente 2 Creativo ─► Agente 4 Auditor ─► RESUMEN ─► aprobación humana  │
                        │                         Agente 3 Analista (solo lectura) ─► scripts/command_center.py         │
                        └──────────────┬───────────────────────────────────────────────────────────────┬───────────────┘
                                       │ mcp__meta-ads__*                                               │ fallback
                     .claude/hooks/guard_meta_spend.py  (deniega ACTIVE · pide confirmación en budget)   │
                                       ▼                                                               ▼
                           https://mcp.facebook.com/ads                                 graph.facebook.com (scripts/)
```

## Estructura
| Ruta | Qué es |
|---|---|
| `CLAUDE.md` | Cerebro del sistema: rol, reglas de oro, orquestación, uso del MCP |
| `.mcp.json` | Declaración del servidor MCP `meta-ads` |
| `.claude/settings.json` | Habilita el MCP, permisos y registra el hook de seguridad |
| `.claude/hooks/guard_meta_spend.py` | Guardarraíl: bloquea activaciones, pide confirmación en cambios de gasto |
| `.claude/agents/` | 4 subagentes: `meta-strategist`, `meta-creative`, `meta-analyst`, `meta-auditor` |
| `.claude/commands/` | Slash commands `/crear-campana`, `/auditoria`, `/command-center` |
| `workflows/` | Procedimientos paso a paso A, B y C |
| `templates/` | Brief, matriz de testing creativo, criterios de decisión, checklist, schema + ejemplo de spec |
| `config/` | Umbrales de decisión, plantilla de cuenta y de variables de entorno |
| `scripts/meta_ads/` | Núcleo Python (stdlib): métricas, reglas, validación, cliente API, análisis, HTML |
| `scripts/*.py` | CLIs: `command_center`, `validate_campaign_spec`, `create_from_spec`, `fetch_insights`, `make_sample_data` |
| `docs/` | Setup del MCP, fallback Marketing API, diccionario de métricas |
| `data/sample/` | Datos **ficticios** para demo y tests · `data/raw/` (ignorado) para datos reales |
| `specs/` | Specs de campañas generados · `reports/` dashboards generados (ignorados) |

## Seguridad (tres capas)
1. **Instrucciones** — `CLAUDE.md` y agentes: PAUSED por defecto, resumen y aprobación explícita.
2. **Validador** — `validate_campaign_spec.py` bloquea cualquier `status ≠ PAUSED`, presupuesto > aprobado o > topes.
3. **Hook** — Claude Code no puede ejecutar llamadas MCP con `ACTIVE`; cambios de presupuesto requieren confirmación.
   El cliente de Marketing API no tiene método de activación y fuerza `PAUSED`.
