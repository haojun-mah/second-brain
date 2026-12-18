# Model playbook — SoCLaaS (OpenAI-compatible endpoint)

Provider key: `soclaas` · Playbook for `references/providers/model-soclaas.md`.

SoCLaaS is **provider-agnostic**: it is just an OpenAI-compatible API with a base URL, a
model slug, and an API key. Any SoCLaaS instance works — the instance is only
`base_url` + `API key` + `model` (e.g. `https://soclaas-api.comp.nus.edu.sg/v1` with
`qwen3.8:27b` or `deepseek-v4.1-flash`). Never hardcode a model slug you have not been
given or detected.

## Collect

Ask in plain text, one at a time (show the detected/recommended value when present):

1. **Base URL** — "What is the SoCLaaS API root (ending in `/v1`, without
   `/chat/completions`)? (recommended: `https://soclaas-api.comp.nus.edu.sg/v1`, or the
   detected `base_url`)" → `model.base_url`.
2. **Model slug** — "Which model slug should the agents use by default? (recommended: the
   detected `default_model`, else list what the endpoint offers, e.g. `qwen3.8:27b` /
   `deepseek-v4.1-flash`)." → `model.default_model`.
3. **API key** — "The SoCLaaS API key for that instance. It is written to `.env` and
   `$HERMES_HOME/.env` as `SOCLAAS_API_KEY` and never printed back." If an existing key is
   detected (key name `SOCLAAS_API_KEY` present in `.env` or `~/.hermes/.env`), offer:
   "use the existing `SOCLAAS_API_KEY`? (recommended)".
4. **Env var name** — default `SOCLAAS_API_KEY`; keep it unless the owner names another.
   → `model.api_key_env` = the NAME only.

Exact config keys: `SOCLAAS_BASE_URL` (optional, in `.env` for OCR), `SOCLAAS_API_KEY`,
`model.base_url`, `model.default_model`, `model.api_key_env`.

## Write

### 1. `$REPO_DIR/.env` (chmod 600) — merge

```bash
SOCLAAS_API_KEY=<the key>
SOCLAAS_BASE_URL=<base_url>
```

(Also needed by the `soclaas` OCR backend if chosen. Leave the rest of `.env` alone.)

### 2. `$HERMES_HOME/.env` (chmod 600)

```bash
SOCLAAS_API_KEY=<the key>
```

Hermes expands `${SOCLAAS_API_KEY}` from its own environment; it sources this file at
startup.

### 3. `$HERMES_HOME/config.yaml` — written by `wire_hermes.py apply`

```yaml
model:
  default: "<model slug>"
  provider: "custom"
  base_url: "<base_url>"
  api_key: "${SOCLAAS_API_KEY}"
```

```yaml
custom_providers:
  - name: "soclaas"
    base_url: "<base_url>"
    api_key: "${SOCLAAS_API_KEY}"
    model: "<model slug>"
```

The `model` block uses `provider: custom` + `base_url` (Hermes's direct-alias path for an
OpenAI-compatible endpoint). The `custom_providers` entry (matched by `name: soclaas`,
replaced in place if present) lets the owner pick the same endpoint as a named custom
provider. Unknown extra keys already in `model` are preserved; unrelated
`custom_providers` entries and other top-level config are untouched. No literal key ever
appears in `config.yaml` — only the `${VAR}` template.

### 4. Blueprint fields

`model.provider = "soclaas"`, `model.base_url`, `model.default_model`,
`model.api_key_env = "SOCLAAS_API_KEY"`.

### 5. Apply

`python3 skills/second-brain-setup/scripts/wire_hermes.py apply "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"`

## Verify

1. **API ping** (stdlib, no secret printed — expand the env var from `.env`):

   ```bash
   set -a; . ./.env; set +a
   curl -sS -o /tmp/models.json -w '%{http_code}\n' \
     -H "Authorization: Bearer ${!SOCLAAS_API_KEY_ENV}" \
     "${SOCLAAS_BASE_URL}/models"
   head -c 400 /tmp/models.json
   ```

   (Substitute the blueprint's `model.api_key_env` name for `SOCLAAS_API_KEY` if the owner
   chose another name.) The `/models` list should contain the chosen `default_model` slug.
   If the endpoint has no `/models`, send a 1-token `/chat/completions` request with the
   chosen model instead — HTTP 200 proves the base URL + key + slug work.
2. `hermes` model check: `hermes --version` works and `config.yaml` has the `model` block
   with `api_key: "${...}"` (not a literal). Ask Hermes one trivial prompt, or check
   `hermes mcp list` still shows the vault server (host starts cleanly).
3. Failure handling: `401`/`403` → key wrong or missing from `$HERMES_HOME/.env`;
   `404` on `/chat/completions` → base URL should end in `/v1`; model-not-found → slug
   wrong, re-check `/models`.
