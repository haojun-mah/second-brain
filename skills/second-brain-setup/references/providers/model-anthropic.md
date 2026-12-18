# Model playbook — Anthropic

Provider key: `anthropic` · Playbook for `references/providers/model-anthropic.md`.

## Collect

Ask in plain text, one at a time:

1. **API key** — "Your Anthropic API key. It is written to `.env` and `$HERMES_HOME/.env`
   as `ANTHROPIC_API_KEY` and never printed back." If `ANTHROPIC_API_KEY` is already
   detected, offer to reuse it (recommended). Env name stays `ANTHROPIC_API_KEY` unless
   the owner names another → `model.api_key_env`.
2. **Model slug** — "Which Claude model should be the default? (recommended: the detected
   `default_model`, else a current Claude model slug you have confirmed from Anthropic's
   docs / the account's list; never invent a slug)." → `model.default_model`.
3. **Base URL** — default `https://api.anthropic.com` (only ask if they use a proxy).

Exact config keys: `ANTHROPIC_API_KEY`, `model.base_url`, `model.default_model`,
`model.api_key_env`.

## Write

### 1. `$REPO_DIR/.env` (chmod 600) — merge

```bash
ANTHROPIC_API_KEY=<the key>
```

### 2. `$HERMES_HOME/.env` (chmod 600)

```bash
ANTHROPIC_API_KEY=<the key>
```

### 3. `$HERMES_HOME/config.yaml` — written by `wire_hermes.py apply`

```yaml
model:
  default: "<model slug>"
  provider: "anthropic"
  base_url: "https://api.anthropic.com"
  api_key: "${ANTHROPIC_API_KEY}"
```

(With a custom proxy base URL or a non-default key env name, `wire_hermes.py` emits
`provider: "custom"` + that base URL / key template instead.)

Unknown keys inside an existing `model` block are preserved; nothing else in
`config.yaml` is touched.

### 4. Blueprint fields

`model.provider = "anthropic"`, `model.base_url = "https://api.anthropic.com"`,
`model.default_model`, `model.api_key_env = "ANTHROPIC_API_KEY"`.

### 5. Apply

`python3 skills/second-brain-setup/scripts/wire_hermes.py apply "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"`

## Verify

1. **API ping** (key never printed):

   ```bash
   set -a; . ./.env; set +a
   curl -sS -o /tmp/models.json -w '%{http_code}\n' \
     -H "x-api-key: ${ANTHROPIC_API_KEY}" \
     -H "anthropic-version: 2023-06-01" \
     "${ANTHROPIC_BASE_URL:-https://api.anthropic.com}/v1/models"
   head -c 400 /tmp/models.json
   ```

   The returned list should include the chosen `default_model`.
2. `hermes --version` works and `config.yaml`'s `model` block holds
   `api_key: "${ANTHROPIC_API_KEY}"` (a template, not a literal); ask Hermes one trivial
   prompt, or confirm `hermes mcp list` shows the vault server.
3. Failures: `401`/`authentication_error` → key wrong or not in `$HERMES_HOME/.env`;
   `404` → wrong model slug; `429` → rate limit / credits.
