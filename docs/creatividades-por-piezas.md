# Creatividades por piezas — gancho × desarrollo × CTA

Módulo `scripts/meta_ads/modular.py` · panel «Creatividades por piezas» del dashboard · CLI `metaads modular` ·
herramienta Jarvis `meta_ads_creative_matrix` · plantilla `templates/matriz-modular.json`.

## Idea (marcos públicos de Alex Hormozi sobre volumen creativo, aplicados)
Un anuncio de vídeo son tres piezas: **gancho** (0-5 s), **desarrollo** (demostración, romper una creencia,
enseñar) y **CTA**. Se graban muchos ganchos (30-50) y pocos desarrollos (3-5) y CTAs (2-3): 50 × 3 × 3 = 450
anuncios posibles. El nombre de cada anuncio lleva sus piezas (`VID_H17_M2_C1_V1`), así se sabe **qué pieza**
gana, no solo qué anuncio. Lo que gana pasa a ser el **control** y los retadores intentan batirlo.

## Flujo
1. **Matriz** — `metaads modular build matriz.json`: tus ganchos («hooks», los primeros) + los que salen de la
   ficha del producto u oferta (sin inventar reseñas, cifras ni escasez), filtrados por políticas y ≤ 80 caracteres;
   desarrollos y CTAs (los tuyos mandan). Incluye el plan de grabación (una sesión, archivos H01.mp4, M1.mp4, C1.mp4).
2. **Plan por fases** — `metaads modular plan matriz.json --cpm <real> --ctr <real> --target-cpa <CPA>`:

   | Fase | Qué se prueba | Métrica | Muestra mínima por pieza |
   |---|---|---|---|
   | 1 Ganchos | todos los ganchos × M1 × C1 | % que ve 3 s (hook rate) | 1.000 impresiones (objetivo 2.000) |
   | 2 Desarrollos | 5 mejores ganchos × todos los desarrollos | CTR de enlace | 150 clics por desarrollo |
   | 3 CTA | 2 mejores combinaciones × todos los CTAs | conversión tras el clic / CPA | 15 compras por CTA |

   Presupuesto = muestra × coste (CPM, CTR y CPA reales; si no los das, se usan supuestos marcados como tales).
   Compara con lo que costaría probar la parrilla completa.
3. **Specs** — `metaads modular specs matriz.json --phase 1 --out specs/` (fase 2: `--hooks H03,H17…`; fase 3:
   `--hooks … --bodies M2`). Campaña de TEST, conjuntos de ≤ 8 anuncios con el mismo presupuesto, todo **EN PAUSA**.
   Monta los vídeos (gancho + desarrollo + CTA), súbelos (`video_file_url`), valida y crea con «OK, crea en pausa».
4. **Análisis** — el informe (`metaads report …`) añade el panel automáticamente si hay anuncios con código, o
   `metaads modular analyze insights.json`. Por pieza: tasa, mínimo probable (límite inferior de Wilson), veredicto
   y siguiente paso.

## Estadística
- **GANADOR / PERDEDOR** = significativamente mejor / peor que la **pieza mediana** (≥ 4 variantes) o que el resto
  agrupado (2-3 variantes), con corrección de Holm por comparaciones múltiples (95 %).
- Se compara con la mediana y no con «el resto» porque los ganadores acumulan mucha más muestra en fases
  posteriores: con «el resto» cualquier gancho normal parecería perdedor.
- Los «mejores» se ordenan por el **límite inferior** del intervalo: un gancho con pocas impresiones y suerte no
  sube al podio.
- Validado en tests: detecta los ganadores y perdedores plantados, ≤ 2 falsos positivos en 400 ganchos iguales.

## Control y retadores (fase 4: «batir al control»)
El **control** es el anuncio completo con ≥ 10 compras y menor CPA (el informe lo propone). Después:

```bash
python3 scripts/metaads.py modular challengers matriz.json --control H03_M2_C1_V1 --hooks H05,H07 --out specs/
python3 scripts/metaads.py modular analyze insights.json --control H03_M2_C1_V1     # o automático con …_CTRL
```

- Cada retador **cambia una sola cosa**: el mismo gancho regrabado (V2: otro fondo, plano o persona), otros ganchos
  top con el desarrollo y CTA del control, ganchos nuevos del ángulo ganador y el control con otros CTAs.
- El **control va dentro de cada conjunto** (`AD_…_CTRL1`): compite en la misma subasta, comparación justa.
- Presupuesto ≈ 15 conversiones por anuncio × CPA objetivo, con **tope de gasto** (`spend_cap`) de la campaña.
- Veredicto por retador (conversiones por impresión, z de dos proporciones con Holm, y CPA): **BATE AL CONTROL** /
  **PEOR QUE EL CONTROL** / No concluyente / Datos insuficientes. Quien lo bate se **propone** como nuevo control
  (lo aprueba una persona) y el ciclo empieza otra vez contra él.

## Biblioteca de ganadores
```bash
python3 scripts/metaads.py modular analyze insights.json --matrix matriz.json --save   # guarda las piezas GANADORAS
python3 scripts/metaads.py modular build matriz.json --library                          # la siguiente tanda empieza por ellas
```
Se guarda en la memoria de la cuenta (por cliente con `--client`): pieza, texto, ángulo y tasa. Los ganchos de la
biblioteca entran primero en la matriz siguiente (origen «biblioteca»), así cada tanda parte de lo que ya funcionó.

## Antes de gastar y límite de pérdida
- `python3 scripts/metaads.py preflight specs/X.json` (o `create … --preflight`): spec auditado, economía positiva,
  píxel vivo (disparo < 48 h) con el evento de optimización recibido en 7 días, URLs https que responden 200 en
  < 3 s y UTMs. **BLOQUEADO = no se crea nada.** Sin token, el píxel queda como comprobación manual.
- Cada campaña de test lleva `spend_cap` = presupuesto total de la fase: Meta deja de gastar al llegar ahí, aunque
  nadie mire.

## Límites honestos
- Meta no reparte las impresiones por igual dentro de un conjunto: los anuncios sin muestra se marcan «Datos
  insuficientes»; muévelos a otro conjunto, no los des por perdedores.
- El hook rate necesita datos de vídeo (`video_view`); sin ellos el gancho se juzga por CTR.
- Las cifras de presupuesto son estimaciones hasta usar el CPM, CTR y CPA reales de la cuenta.
- Nada de esto **garantiza** ventas: garantiza el método (pruebas medibles, pérdida acotada, decisiones con
  significancia y aprendizaje acumulado). El resultado depende del producto, la oferta y las piezas grabadas.
