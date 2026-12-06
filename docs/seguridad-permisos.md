# Blindaje recomendado de `.claude/settings.json` (lo aplica una persona)

Recomendación de la revisión de seguridad. **Claude no puede aplicarlo**: editar la configuración que lo supervisa
está bloqueado a propósito. Cópialo tú en `.claude/settings.json` (o en `.claude/settings.local.json`, que no va a git).

Qué añade:
1. **deny de Edit/Write** sobre el hook, los settings, `config/account.json`, `config/clients/*.json` y `.env*`:
   Claude no puede desactivar sus propios guardarraíles ni cambiar topes o el autopiloto con su editor de archivos
   (el hook ya cubre esto en la terminal).
2. **deny de lectura** de `data/leads/**` (datos personales de leads) y de `cat .env*`.
3. **ask** para `metaads leads` y `metaads approvals` (envío a Conversions API y decisiones de aprobación).
4. **matcher `mcp__.*|Bash`**: el hook ve todos los servidores MCP y decide él cuáles son de Meta/Facebook/Instagram
   (cubre servidores de Meta con otros nombres).

```json
{
  "$schema": "https://json.schemastore.org/claude-code-settings.json",
  "enabledMcpjsonServers": ["meta-ads"],
  "permissions": {
    "allow": [
      "Bash(python3 scripts/command_center.py:*)",
      "Bash(python3 scripts/validate_campaign_spec.py:*)",
      "Bash(python3 scripts/fetch_insights.py:*)",
      "Bash(python3 -m unittest:*)",
      "Bash(python3 scripts/metaads.py doctor:*)",
      "Bash(python3 scripts/metaads.py demo:*)",
      "Bash(python3 scripts/metaads.py report:*)",
      "Bash(python3 scripts/metaads.py fetch:*)",
      "Bash(python3 scripts/metaads.py validate:*)",
      "Bash(python3 scripts/metaads.py plan:*)",
      "Bash(python3 scripts/metaads.py offer:*)",
      "Bash(python3 scripts/metaads.py clients:*)"
    ],
    "ask": [
      "Bash(python3 scripts/create_from_spec.py:*)",
      "Bash(python3 scripts/metaads.py create:*)",
      "Bash(python3 scripts/metaads.py autopilot:*)",
      "Bash(python3 scripts/metaads.py leads:*)",
      "Bash(python3 scripts/metaads.py approvals:*)"
    ],
    "deny": [
      "Read(./.env)", "Read(./.env.*)", "Bash(cat .env*)",
      "Read(./data/leads/**)", "Read(./data/clients/*/leads/**)",
      "Edit(./.claude/hooks/**)", "Write(./.claude/hooks/**)",
      "Edit(./.claude/settings.json)", "Write(./.claude/settings.json)",
      "Edit(./.claude/settings.local.json)", "Write(./.claude/settings.local.json)",
      "Edit(./config/account.json)", "Write(./config/account.json)",
      "Edit(./config/clients/*.json)", "Write(./config/clients/*.json)",
      "Edit(./.env*)", "Write(./.env*)"
    ]
  },
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "mcp__.*|Bash",
        "hooks": [
          {"type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR/.claude/hooks/guard_meta_spend.py\"", "timeout": 10}
        ]
      }
    ]
  }
}
```
Después de aplicarlo, si quieres que Claude cambie la configuración de una cuenta, lo hará proponiéndote el
cambio y tú lo guardas (o desde la app web con la frase `CAMBIAR AUTOPILOTO`).
