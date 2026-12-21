# Ecommerce — vender mucho, rápido y ganando dinero

Módulos: `scripts/meta_ads/ecommerce.py` (economía, tienda, productos, ofertas, escalado, calendario),
`ecom_creative.py` (creatividades de producto), `report_ecommerce.py` (panel del dashboard).
Agente 6 `meta-ecommerce` · workflow `workflows/E-ecommerce-growth.md` · comando `/ecommerce`.

## 1. Configuración (`config/account.json → ecommerce`)
| Campo | Qué es | Por defecto |
|---|---|---|
| `aov` | Pedido medio bruto (lo que reporta Meta como valor de compra) | obligatorio |
| `prices_include_vat`, `vat_rate` | Si los precios llevan IVA y el tipo | `true`, `0.21` |
| `cogs_pct` o `cogs_per_order` | Coste de producto (% del precio sin IVA o € por pedido) | obligatorio uno |
| `shipping_charged`, `shipping_cost` | Envío cobrado al cliente / coste real | 0 |
| `payment_fee_pct`, `payment_fee_fixed` | Pasarela (Stripe, Shopify Payments…) | 0 |
| `fulfilment_cost` | Preparación y embalaje por pedido | 0 |
| `return_rate`, `return_cost` | % de pedidos devueltos y coste logístico de cada devolución | 0 |
| `repeat_orders_12m` | Pedidos por cliente en 12 meses (LTV) | 1 |
| `profit_share_target` | Parte de la contribución que debe quedar como beneficio | 0.35 |
| `monthly_revenue_goal` | Objetivo de facturación (plan de escalado) | — |
| `other_channels_share` | Parte de la venta que no viene de Meta (para leer la atribución) | — |
| `catalog_id`, `product_set_id` | Catálogo de Meta para retargeting dinámico | — |
| `sku_cogs` | Coste por SKU para el margen por producto | — |

Con esta sección, si no hay KPI explícito, el análisis pasa a **ROAS objetivo = el calculado** y el informe muestra el
panel **Ecommerce**.

## 2. Fórmulas
- **Contribución por pedido** = AOV − IVA − producto − (envío pagado − envío cobrado) − pasarela − preparación −
  devoluciones esperadas (producto no recuperado + coste logístico).
- **ROAS de equilibrio** = AOV ÷ contribución. **CPA máximo** = contribución.
- **ROAS objetivo** = AOV ÷ (contribución × (1 − `profit_share_target`)).
- **ROAS de 1.er pedido con LTV** = AOV ÷ (contribución × pedidos/cliente/año): lo mínimo aceptable en adquisición si
  la caja aguanta la espera de la recompra.
- **MER** = ingresos netos de la tienda ÷ gasto en Meta. **nc-CAC** = gasto ÷ clientes nuevos.
- **Beneficio tras publicidad** = pedidos × contribución − gasto.
- **Atribución de Meta** = ingresos que reporta Meta ÷ ingresos de la tienda. > 100 % = imposible (píxel/CAPI
  duplicado, ventanas): no se escala con esos números y el autopiloto omite los escalados.

## 3. Ofertas (`metaads ecommerce offers --roas X`)
Los descuentos bajan el precio pero **no el coste del producto**. Para cada oferta: nuevo pedido medio, contribución,
ROAS de equilibrio y **pedidos extra necesarios** para ganar lo mismo. También el **descuento máximo** que aguanta el
ROAS actual. Orden de preferencia habitual: pack/bundle → umbral de envío gratis → regalo → descuento.

## 4. Escalado (`metaads ecommerce scale`)
Modelo de rendimientos decrecientes `ROAS(S) = ROAS₀ · (S/S₀)^(−k)`. `k` es la elasticidad medida en el informe
(si es concluyente) o 0,25 como **supuesto**. Se calcula:
- **Óptimo de beneficio**: gasto donde el ROAS marginal = ROAS de equilibrio.
- **Techo**: gasto donde el ROAS medio = ROAS de equilibrio (por encima se pierde dinero).
- **Modo growth** (por defecto): máximo volumen manteniendo ROAS ≥ equilibrio × 1,15. **Modo profit**: el óptimo.
- Veredicto ESCALAR / MANTENER / REDUCIR / NO ESCALAR y calendario: +20 % cada 48 h, horizontal (duplicar ganadores)
  cada dos escalones; producción creativa ≈ 1 creatividad nueva/semana por cada 150 de gasto diario (mínimo 3).
**Cada subida es una propuesta**: la aprueba una persona.

## 5. Export de pedidos (`--orders`)
Acepta CSV de Shopify (una fila por línea de producto), WooCommerce, CSV genérico (`order_id,date,email,total,…`) o
JSON con `line_items`. Excluye cancelados/pendientes/fallidos; los reembolsos restan. Fechas ISO o `dd/mm/aaaa`.
Los emails se convierten en un hash (no se guardan ni muestran). Incluye **≥ 60 días de histórico previo** para saber
quién es cliente nuevo.

### Roles de producto
| Rol | Criterio | Qué hacer en Meta |
|---|---|---|
| HÉROE | Mucho peso en ventas y margen sano | Prospección con presupuesto propio, 3-5 ángulos nuevos/semana |
| PUERTA DE ENTRADA | Primer pedido frecuente y recompra alta | Captación en frío aceptando ROAS de 1.er pedido menor |
| UPSELL/PACK | Se compra junto a otros | Packs, venta cruzada, regalo de umbral |
| VOLUMEN SIN MARGEN | Vende mucho pero deja poco | No anunciar solo; subir precio o empaquetar |
| COLA | El resto | Catálogo dinámico (DPA) |

## 6. Campañas (`metaads plan` con `business_type: "ecommerce"`)
Plantilla `templates/brief-ecommerce.json`. Genera, todo en PAUSED:
- **SCALE** (CBO, Advantage+ / broad) y **TEST** (ABO, 3-5 conceptos) con ROAS objetivo de la economía real.
- **RTG de catálogo (DPA)** con ~15 % del presupuesto si hay histórico: visitantes y carritos 14 días, excluye
  compradores; creatividad `{{product.name}}` / `{{product.price}}`.
El validador exige `catalog_id` y `product_set_id` numéricos y coherentes entre campaña, conjunto y anuncio.

## 7. Creatividades de producto
`metaads ecommerce creatives ficha.json` (plantilla `templates/producto-ecommerce.json`). Ángulos: DEMO,
PROBLEMA_SOLUCION, RESENAS, COMPARATIVA, UNBOXING, OFERTA, REGALO, FUNDADOR, ESCASEZ. Un ángulo solo se genera si
la ficha tiene los datos reales que lo sostienen; todo texto pasa el filtro de políticas.

### Prueba de incrementalidad del escalado (`metaads ecommerce lift`)
El ROAS de Meta mide ventas **atribuidas**; al escalar, Meta puede atribuirse pedidos que habrían llegado igual.
1. **Diseño:** `metaads ecommerce lift --spend 200 [--increase 0.3]` → base de 14 días, prueba de 7 días a +30 %,
   reglas (no tocar precios, ofertas, emails ni otros canales) y avisos si cae en fechas comerciales. La subida es
   una acción de gasto: **requiere aprobación explícita**.
2. **Lectura:** `metaads ecommerce lift pedidos.csv --spend-file gasto_diario.csv --baseline A:B --test C:D` →
   ROAS incremental = Δ ventas/día de la **tienda** ÷ Δ gasto/día, con intervalo al 95 % (Welch) frente al ROAS de
   equilibrio: **ESCALAR** (mínimo ≥ equilibrio) · **NO RENTABLE** (máximo < equilibrio) · **NO CONCLUYENTE**.
   El gasto diario sale del export del Administrador con desglose «Día» o de insights con `time_increment=1`.

## 8. Calendario comercial
`metaads ecommerce calendar --country ES|MX` → fechas (Black Friday, Cyber Monday, Navidad, Reyes, rebajas, San
Valentín, Día de la Madre/Padre, Hot Sale/Buen Fin…) con tareas de preparación y las que van atrasadas.
