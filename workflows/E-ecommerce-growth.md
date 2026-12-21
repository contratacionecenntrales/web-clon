# Workflow E — Growth ecommerce (vender más, más rápido, ganando dinero)

**Agentes:** 6 Ecommerce (dirige) → 3 Analista → 1 Estratega → 2 Creativo → 4 Auditor → humano.
**Resultado:** diagnóstico con la verdad de caja, palancas priorizadas, plan de escalado y campañas EN PAUSA.

## 0 · Datos (pregunta solo lo que falte, en un bloque numerado)
1. Cuenta `act_…`, página, Instagram, píxel con `Purchase` + valor, moneda, país.
2. Costes de la tienda → `config/account.json → ecommerce` (ver `config/account.example.json`).
3. Export de pedidos (Shopify: *Pedidos → Exportar*; WooCommerce: CSV de pedidos) con ≥ 60 días de histórico previo.
4. Catálogo de Meta: `catalog_id` y `product_set_id` (para retargeting dinámico).
5. Ficha del producto héroe (`templates/producto-ecommerce.json`) y objetivo de facturación mensual.

## 1 · Economía real (Agente 6)
`python3 scripts/metaads.py ecommerce economics` → contribución por pedido, ROAS/CPA de equilibrio y objetivo.
Si la contribución es ≤ 0: **parar aquí**. Ninguna campaña arregla un pedido que pierde dinero.

## 2 · Verdad de la tienda (Agentes 3 + 6)
1. Insights reales del periodo (MCP; fallback `metaads fetch`). Guarda el crudo en `data/raw/`.
2. `python3 scripts/metaads.py report --input data/raw/… --compare … --daily … --orders pedidos.csv`
   → panel **Ecommerce**: MER, nc-CAC, beneficio tras publicidad, % que se atribuye Meta, roles de producto.
3. Si Meta se atribuye > 100 % de la caja → revisa duplicados del píxel/CAPI antes de cualquier decisión de gasto.

## 3 · Palancas (Agente 6 decide, en este orden)
1. **Dejar de perder:** anuncios a PAUSAR, gasto por encima del techo rentable.
2. **Oferta/AOV:** `metaads ecommerce offers --roas <actual>` → pack, umbral de envío gratis, regalo.
3. **Producto:** héroes con presupuesto propio; puertas de entrada para captar; cola → catálogo.
4. **Creatividad:** `metaads ecommerce creatives ficha.json` → 3-5 conceptos/semana por héroe; para volumen,
   prueba por piezas del héroe: `metaads modular plan|specs matriz.json` (gancho × desarrollo × CTA por fases).
5. **Escalado:** `metaads ecommerce scale --spend … --roas … --goal-month …` → calendario de subidas. Antes de
   una subida grande, **prueba de incrementalidad** (`metaads ecommerce lift --spend …`, la subida la aprueba una
   persona) y escala solo si el veredicto es ESCALAR.
6. **Calendario:** `metaads ecommerce calendar` → tareas atrasadas y próximas.

## 4 · Campañas (Agentes 1 + 2 → 4)
`python3 scripts/metaads.py plan brief-ecommerce.json --out specs/` genera SCALE (CBO) + TEST (ABO) + RTG de
catálogo (DPA) con ROAS objetivo derivado de la economía real. Cada spec:
`python3 scripts/metaads.py validate specs/X.json --account config/account.json` sin errores.

## 5 · Resumen al humano y creación en pausa
Presenta estructura, objetivo, evento (Purchase), presupuesto diario y mensual, señales/catálogo, ubicaciones,
copies, ángulos, URLs, ROAS de equilibrio y objetivo. Espera **«OK, crea en pausa»** →
`python3 scripts/metaads.py create specs/X.json --execute`. Activar o subir presupuesto: aprobación explícita aparte.

## 6 · Ritmo diario
`python3 scripts/metaads.py autopilot --orders pedidos.csv` (simulación por defecto): pausa perdedores si está
habilitado, crea iteraciones en pausa y **propone** escalados; con la tienda en pérdidas o atribución imposible
los escalados se omiten automáticamente.
