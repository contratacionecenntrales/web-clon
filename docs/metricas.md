# Diccionario de métricas (fuente: `scripts/meta_ads/metrics.py`)

| Métrica | Fórmula | Campo(s) de insights | Lectura |
|---|---|---|---|
| Spend | — | `spend` | Inversión en la moneda de la cuenta |
| Impressions | — | `impressions` | |
| Reach | — | `reach` | Al sumar filas se sobreestima (Meta deduplica) |
| Frequency | impressions / reach | `frequency` | Prospecting > 3 (7 d) = riesgo de fatiga |
| CPM | spend / impressions × 1000 | `cpm` | Coste de subasta; sube con competencia, audiencia estrecha o baja relevancia |
| CTR link | inline_link_clicks / impressions | `inline_link_clicks` | Mide al hook/ángulo. **No** usar CTR "all" |
| CPC link | spend / inline_link_clicks | | |
| CVR | conversiones / link clicks | | Mide landing + oferta + tracking |
| Conversiones | action_type del evento | `actions` | Ver alias abajo; sin doble conteo |
| CPA | spend / conversiones | | KPI principal en leads / ecommerce con margen estable |
| ROAS | valor conversiones / spend | `action_values`, `purchase_roas` | KPI principal en ecommerce con AOV variable |
| Hook rate | reproducciones 3 s / impressions | `actions[video_view]` | Primeros 3 s. Referencia: > 25–30 % |
| Hold rate | ThruPlays / reproducciones 3 s | `video_thruplay_watched_actions` | Cuerpo del video. Referencia: > 8–10 % |

## Alias de eventos (se toma el primero presente)
- **purchase:** `omni_purchase` → `purchase` → `offsite_conversion.fb_pixel_purchase` → `onsite_web_purchase`
- **lead:** `lead` → `onsite_conversion.lead_grouped` → `offsite_conversion.fb_pixel_lead` → `leadgen_grouped`
- **messaging:** `onsite_conversion.messaging_conversation_started_7d`
- Eventos personalizados: pon el `action_type` exacto en `config/account.json → conversion_event`.

## Unidad económica
- CPA máximo rentable = AOV × margen bruto · CPA objetivo ≈ 70–85 % del máximo.
- ROAS de equilibrio = 1 / margen bruto.
- MER (blended) = ingresos totales / inversión total en medios — úsalo para validar que la atribución de Meta no infla.

## Atribución
Por defecto Meta usa *7 días clic + 1 día visualización*. Compara periodos siempre con la misma ventana y
excluye el día en curso (datos incompletos). Los últimos 1–3 días pueden seguir sumando conversiones retrasadas.
