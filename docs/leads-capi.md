# Leads → CRM → Meta (calidad de leads y Conversions API)

El CPL engaña: un anuncio con leads a 3 € que nunca compran es peor que uno a 9 € que cierra ventas.
Este circuito mide y optimiza por **coste por lead CUALIFICADO** y enseña a Meta qué leads compran.

## 1. Descargar leads (solo lectura)
```bash
python3 scripts/metaads.py leads forms --page <page_id>                 # ids de formularios
python3 scripts/metaads.py leads fetch --form <form_id> --days 30       # → data/leads/<fecha>_leads.json
```
Permisos del token: `leads_retrieval` + acceso a la página. Meta conserva los leads 90 días: descárgalos a diario
(o usa webhooks, abajo). El archivo contiene **datos personales**: queda fuera de git y con permisos 600.

## 2. Unir con el CRM
Exporta del CRM una fila por lead con `lead_id` (o email/teléfono), `estado` y opcionalmente `valor` y `fecha`.
Estados reconocidos: nuevo, contactado, cualificado/MQL/SQL, cita/agendado, venta/cliente/ganado, basura/spam.
```bash
python3 scripts/metaads.py leads fetch --leads data/leads/<f>.json --statuses crm.csv --spend data/raw/<insights>.json
```
Imprime por anuncio: leads, % basura, cualificados, ventas, CPL y **€ por lead cualificado**, y guarda
`data/leads/<fecha>_crm_por_anuncio.json` (sin datos personales) para usar como `--crm` en `report` y `autopilot`:
el autopiloto deja de premiar anuncios que traen basura barata.

## 3. Enviar la calidad a Meta (Conversions API)
```bash
python3 scripts/metaads.py leads capi --leads <f>.json --statuses crm.csv                 # dry-run
python3 scripts/metaads.py leads capi --leads <f>.json --statuses crm.csv --test-code TEST123 --execute
python3 scripts/metaads.py leads capi --leads <f>.json --statuses crm.csv --execute       # real (pide confirmación)
```
- Eventos: `qualified → QualifiedLead`, `appointment → Schedule`, `sale → Purchase` (con valor). Cámbialos con
  `capi_event_names` en la cuenta para que coincidan con Events Manager.
- Formato *conversion leads*: `action_source=system_generated`, `user_data.lead_id` + email/teléfono en SHA-256,
  `custom_data.lead_event_source`. `event_id` determinista → reenviar no duplica.
- Se omiten eventos de más de 7 días, leads sin identificador y etapas que no se envían (nuevo, basura).
- No genera gasto, pero es una escritura: dry-run por defecto, el hook pide confirmación y en Jarvis pasa por
  `approval_callback`. Con suficientes eventos, configura la optimización del ad set hacia el evento de calidad.

## 4. Webhooks en tiempo real (plataforma)
`MetaAdsTools.handle_leadgen_webhook(body, X-Hub-Signature-256, app_secret)` verifica la firma HMAC (sin firma
válida → 403), extrae los `leadgen_id` y descarga cada lead. Para el GET de suscripción usa
`meta_ads.leads.verify_subscription(params, verify_token)`. El endpoint debe ser público y https (lo expone la
plataforma, no la app local). Los leads con PII van al CRM, nunca al modelo (`leads.public_view` enmascara).
