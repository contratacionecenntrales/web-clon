# Sistema Experto Agéntico de Meta Ads

Agencia de performance de Meta Ads (Facebook + Instagram) operada por Claude Code, conectada al
**MCP oficial de Meta** (`https://mcp.facebook.com/ads`) con fallback a la **Marketing API**, más una
**app web local** (Command Center) y una **CLI**. Analítica, disciplinada con el presupuesto y con
**Human-in-the-Loop**: todo nace en `PAUSED`, nada se activa solo.

## Inicio rápido
```bash
python3 scripts/metaads.py doctor                 # diagnóstico de instalación
cp config/account.example.json config/account.json   # act_ID, píxel, evento, KPI, topes de presupuesto
python3 scripts/metaads.py serve --open           # app web en http://127.0.0.1:8765
python3 scripts/metaads.py demo                   # dashboard con datos ficticios
python3 -m unittest discover -s tests             # 195+ tests
```
En Claude Code (con el MCP conectado, ver `docs/setup-meta-mcp.md`): `/crear-campana`, `/auditoria`, `/command-center`.

## Qué incluye
| Capa | Componentes |
|---|---|
| **Agentes** (`.claude/agents/`) | Estratega · Creativo/Copywriter · Analista · Auditor · Oferta y Leads (marcos de Hormozi) · Growth Ecommerce |
| **Autopiloto diario** (`metaads autopilot`) | Mide, pausa perdedores, crea en pausa nuevos hooks sobre el asset ganador, propone escalados |
| **Leads** | Formulario instantáneo, oferta Grand Slam, imán de leads; descarga de leads, € por lead cualificado con el CRM, envío de calidad a Conversions API y webhooks firmados (`metaads leads`) |
| **Ecommerce** (`metaads ecommerce`, `/ecommerce`, Agente 6) | Margen real por pedido y ROAS de equilibrio, verdad de caja desde el export de Shopify/WooCommerce (MER, nc-CAC, beneficio tras publicidad, atribución de Meta vs. tienda), roles de producto, laboratorio de ofertas, plan de escalado con rendimientos decrecientes, calendario comercial, creatividades de producto, retargeting de catálogo (DPA) y freno de escalados si la tienda pierde dinero |
| **Creatividades por piezas** (`metaads modular`) | Matriz gancho × desarrollo × CTA (p. ej. 50 × 3 × 3 = 450 anuncios) con plan de grabación, prueba por fases con presupuesto (ganchos → desarrollos → CTA), specs EN PAUSA con código por pieza, panel de ganadores por pieza con significancia, **control y retadores**
(«batir al control») y **biblioteca de ganadores** |
| **Garantías antes de gastar** | `metaads preflight` (píxel vivo con el evento, URLs, UTMs, economía), tope de pérdida por prueba (`spend_cap`) y prueba de incrementalidad del escalado (`metaads ecommerce lift`) |
| **Multicliente** | `--client NOMBRE`: cuenta, memoria, datos, leads e informes aislados por cliente (`metaads clients`) |
| **Assets** | Subida de imágenes (`assets/`) y vídeos (https) al crear, con espera de procesado; informes asíncronos para periodos largos |
| **Workflows** (`workflows/`, `.claude/commands/`) | A crear campaña en PAUSA · B auditoría · C command center · D autopiloto · E growth ecommerce |
| **App web** (`metaads serve`) | Panel con dashboard, planificador, validar y crear con confirmación, configuración |
| **CLI** (`scripts/metaads.py`) | `doctor` `serve` `demo` `report` `fetch` `plan` `validate` `create` `sample` |
| **Motor** (`scripts/meta_ads/`) | métricas, importación CSV, reglas de decisión, planificador, auditor, cliente API, reporting |
| **Plantillas** (`templates/`) | brief, matriz de testing creativo, criterios de decisión, checklist, schema + ejemplo de spec |
| **Seguridad** | hook PreToolUse, validador, cliente que fuerza PAUSED, frase de confirmación en la app |

## CLI
```bash
python3 scripts/metaads.py fetch --list-accounts
python3 scripts/metaads.py fetch --account act_123 --last 7 --compare --daily --with-status
python3 scripts/metaads.py report --input data/raw/<actual>.json --compare data/raw/<anterior>.json
python3 scripts/metaads.py report --input export_ads_manager.csv          # CSV ES/EN de Ads Manager
python3 scripts/metaads.py plan brief.json --out specs/                   # estrategia + specs PAUSED
python3 scripts/metaads.py validate specs/mi_campana.json
python3 scripts/metaads.py create specs/mi_campana.json                   # dry-run
python3 scripts/metaads.py create specs/mi_campana.json --execute         # crea en PAUSED (pide confirmación)
# Ecommerce
python3 scripts/metaads.py demo --ecommerce                               # tienda ficticia completa
python3 scripts/metaads.py ecommerce economics                            # margen real y ROAS de equilibrio
python3 scripts/metaads.py ecommerce offers --roas 2.6                    # qué oferta deja más
python3 scripts/metaads.py ecommerce scale --spend 200 --roas 3.2 --goal-month 120000
python3 scripts/metaads.py ecommerce store pedidos.csv --since 2026-11-01 --until 2026-11-30 --spend 6000 --meta-revenue 15000
python3 scripts/metaads.py ecommerce calendar --country ES
python3 scripts/metaads.py ecommerce creatives templates/producto-ecommerce.json
python3 scripts/metaads.py plan templates/brief-ecommerce.json --out specs/   # SCALE + TEST + RTG catálogo
python3 scripts/metaads.py report --input … --orders pedidos.csv          # panel Ecommerce en el dashboard
# Creatividades por piezas (gancho × desarrollo × CTA)
python3 scripts/metaads.py modular build templates/matriz-modular.json    # matriz + plan de grabación
python3 scripts/metaads.py modular plan templates/matriz-modular.json --cpm 9 --ctr 1.2
python3 scripts/metaads.py modular specs templates/matriz-modular.json --phase 1 --out specs/
python3 scripts/metaads.py modular analyze data/raw/<insights>.json       # ganadores por pieza
python3 scripts/metaads.py demo --modular                                 # prueba ficticia en el dashboard
python3 scripts/metaads.py modular challengers templates/matriz-modular.json --control H03_M2_C1_V1 --target-cpa 25
python3 scripts/metaads.py modular analyze data/raw/<insights>.json --matrix matriz.json --save   # biblioteca
# Garantías antes de gastar
python3 scripts/metaads.py preflight specs/X.json                       # BLOQUEADO = no crear
python3 scripts/metaads.py ecommerce lift --spend 200                    # diseño de la prueba de incrementalidad
```
Ejemplo de `brief.json` para `plan`:
```json
{"business_type": "sales", "product": "Soporte lumbar", "link": "https://tienda.com/p", "country": "ES",
 "currency": "EUR", "aov": 60, "gross_margin": 0.6, "daily_budget": 120, "has_history": false,
 "concepts": ["DOLOR", "MECANISMO", "PRUEBA_SOCIAL"]}
```

## Seguridad (defensa en profundidad)
1. **Instrucciones** — `CLAUDE.md` y agentes: PAUSED por defecto, resumen y aprobación explícita.
2. **Validador** — bloquea cualquier `status ≠ PAUSED`, presupuesto > aprobado o > topes de cuenta, copies PENDIENTE.
3. **Cliente API** — fuerza `PAUSED`, no tiene métodos de activación ni de cambio de presupuesto, dry-run por defecto,
   verifica el estado tras crear.
4. **Hook** — Claude Code no puede llamar al MCP con `ACTIVE` ni publicar; cambios de presupuesto piden confirmación.
5. **App** — clave de acceso de arranque, CSRF, solo localhost; creación con la frase `CREAR EN PAUSA`, cambios del
   autopiloto con `CAMBIAR AUTOPILOTO`; informes aislados (CSP + sandbox).
6. **Políticas** — `policy.py` normaliza el texto (anti-evasión) y bloquea atributos personales, curas, promesas de
   ingresos y funciones falsas; el autopiloto nunca crea copies con riesgo; categorías especiales obligatorias.
7. **Token** — viaja en la cabecera `Authorization`, solo hacia `https://graph.facebook.com`.

## Integrar en otra plataforma (Jarvis, orquestadores con la API de Claude)
Ver **`INTEGRACION_JARVIS.md`**: herramientas listas para *tool use* (`integration/tools.json` +
`integration/jarvis_adapter.py`), system prompt de la agencia (`integration/SYSTEM_PROMPT.md`) y contrato de seguridad
(la creación real solo con aprobación humana gestionada por la plataforma).

## Documentación
`docs/setup-meta-mcp.md` (conectar el MCP) · `docs/app-web.md` · `docs/arquitectura.md` ·
`docs/fallback-marketing-api.md` · `docs/metricas.md` · `docs/ecommerce.md` · `docs/creatividades-por-piezas.md` · `docs/leads-capi.md` · `docs/multicliente.md`

## Instalación como paquete (opcional)
`pip install -e .` → comando `metaads` disponible en el entorno (sin dependencias externas).
