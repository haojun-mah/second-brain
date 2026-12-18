# Model playbook — any other model provider (custom)

Provider key: `custom` · Playbook for `references/providers/model-custom.md`.

Use for an LLM gateway or API that is not OpenAI-compatible in the simple way, a
self-hosted gateway with a custom header/name, or any provider the owner names that has no
playbook. (An OpenAI-compatible endpoint — EvoLLM, OpenRouter, vLLM, LM Studio, a
different SoCLaaS instance — is already covered by `model-openai.md` or
`model-soclaas.md`; prefer those.)

## Collect — interview the owner

1. **What is the endpoint?** Name it (for the custom provider `name`), its base URL, and
   whether it speaks the OpenAI chat-completions protocol (`/chat/completions` with a
   bearer token) or something else.
2. **Auth** — what header / scheme, and the env var **name** for the key
   (`model.api_key_env`, e.g. `MY_GATEWAY_API_KEY`). Never accept the value into the
   blueprint or the chat log.
3. **Model slug** — which model id to send → `model.default_model`.
4. **Extra settings** — context length, rate-limit delay, extra body fields, if the owner
   knows them (optional, non-secret).

Exact config keys: the key env name, `model.base_url`, `model.default_model`, and a
named `custom_providers` entry `{name, base_url, api_key: "${<ENV>}", model}`.

## Write

### 1. `$REPO_DIR/.env` (chmod 600) and `$HERMES_HOME/.env` (chmod 600)

```bash
<API_KEY_ENV>=<the key>
```

(Use the owner's chosen env name; write it to both files.)

### 2. `$HERMES_HOME/config.yaml` — written by `wire_hermes.py apply`

```yaml
model:
  default: "<model slug>"
  provider: "custom"
  base_url: "<base_url>"
  api_key: "${<API_KEY_ENV>}"
```

```yaml
custom_providers:
  - name: "<provider name>"
    base_url: "<base_url>"
    api_key: "${<API_KEY_ENV>}"
    model: "<model slug>"
```

For an OpenAI-compatible gateway that is what Hermes needs (the custom provider name is
taken from `model.name` in the blueprint when present, else `custom` — the name is how
a later run matches the entry, so keep it stable). If the endpoint is **not** OpenAI
compatible, state clearly that Hermes cannot speak its native protocol; the choices are a
compatible gateway in front of it, or record it as a follow-up — never claim it works.

Optional non-secret Hermes fields the owner may want on the `custom_providers` entry
(`context_length`, `rate_limit_delay`, `extra_body`, `api_mode`, `models`) can be added
by hand after `wire_hermes.py apply` — later runs update only `base_url`, `api_key` and
`model` in place and preserve every other field on the entry.

### 3. Blueprint fields

`model.provider = "custom"`, optional `model.name = "<provider name>"`,
`model.base_url`, `model.default_model`, `model.api_key_env = "<API_KEY_ENV>"`.

### 4. Apply

`python3 skills/second-brain-setup/scripts/wire_hermes.py apply "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"`

### 5. Write a playbook (optional)

If the provider will be reused, save a short playbook at
`skills/second-brain-setup/references/providers/model-<key>.md` (Collect / Write / Verify)
so the next run recognises it.

## Verify

1. **API ping** (key never printed):

   ```bash
   set -a; . ./.env; set +a
   KEY_ENV="MY_GATEWAY_API_KEY"        # the blueprint's model.api_key_env name
   BASE_URL="https://gateway.example/v1"  # the blueprint's model.base_url
   curl -sS -o /tmp/models.json -w '%{http_code}\n' \
     -H "Authorization: Bearer ${!KEY_ENV}" "${BASE_URL}/models"
   head -c 400 /tmp/models.json
   ```

   Or a 1-token `/chat/completions` request with the chosen model — HTTP 200 proves base
   URL + key + slug work. If the gateway has a different health endpoint, use that.
2. `hermes --version` works and `config.yaml` has the `model` block + named custom
   provider with `api_key: "${...}"` templates; ask Hermes one trivial prompt, or confirm
   `hermes mcp list` shows the vault server.
3. Failures: `401`/`403` → key wrong or missing from `$HERMES_HOME/.env`; `404` → base
   URL wrong or protocol not OpenAI-compatible; model-not-found → slug wrong.
