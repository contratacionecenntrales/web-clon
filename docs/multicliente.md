# Agencia multicliente

Cada cliente = un archivo `config/clients/<nombre>.json` (formato de `config/account.example.json`; plantilla en
`config/clients/ejemplo.example.json`). Añade `--client <nombre>` a cualquier comando:

```bash
python3 scripts/metaads.py clients                                  # lista clientes, cuenta, autopiloto y errores
python3 scripts/metaads.py --client acme fetch --account act_123 --last 7 --compare --daily
python3 scripts/metaads.py --client acme autopilot                  # simulación con el estado de ACME
python3 scripts/metaads.py --client acme serve                      # app web con la cuenta de ACME
```
Todo queda aislado por cliente: cuenta y topes (`config/clients/<n>.json`), memoria del autopiloto y aprobaciones
(`data/clients/<n>/state`), datos crudos (`…/raw`), leads con PII (`…/leads`) e informes (`reports/<n>/`).
Los archivos de clientes y sus datos no se suben a git.

Cron diario de ejemplo (una línea por cliente, horas distintas):
```
17 7 * * *  cd /ruta/repo && python3 scripts/metaads.py --client acme autopilot --execute >> logs/acme.log 2>&1
43 7 * * *  cd /ruta/repo && python3 scripts/metaads.py --client beta autopilot --execute >> logs/beta.log 2>&1
```
En Jarvis: una instancia de `MetaAdsTools` por cliente con su `account` y su `state_dir`/`reports_dir`.
