# Model playbook — OpenAI / OpenAI-compatible endpoints

Provider key: `openai` · Playbook for `references/providers/model-openai.md`.

Covers `api.openai.com` **and any OpenAI-compatible endpoint** — a local Ollama /
llama.cpp / vLLM server, LM Studio, OpenRouter, etc. (the owner gives a base URL).

## Collect

Ask in plain text, one at a time:

1. **Endpoint kind** — "OpenAI cloud (recommended if you have an OpenAI key) or an
   OpenAI-compatible endpoint (e.g. Ollama at `http://localhost:11434/v1`, a local
   llama.cpp server, a gateway)?"
2. **Base URL** — default `https://api.openai.com/v1`; for Ollama-local recommend
   `http://localhost:11434/v1` → `model.base_url`.
3. **API key** — default env key name `OPENAI_API_KEY`. For a keyless local server say
   "leave the key name as `OPENAI_API_KEY` and I will write a placeholder `local` value
   only if the endpoint requires one, or `model.api_key_env = "none"`". Never print the
   key back. If `OPENAI_API_KEY` is already detected, offer to reuse it (recommended).
4. **Model slug** — "Which model should be the default? (recommended: the detected
   `default_model`, else `gpt-4o-mini` for OpenAI cloud; for Ollama, list the models with
   `ollama list` and recommend the smallest chat model you find — never invent a slug)."
   → `model.default_model`.

Exact config keys: `OPENAI_API_KEY` (or the chosen name), `model.base_url`,
`model.default_model`, `model.api_key_env`.

## Write

### 1. `$REPO_DIR/.env` (chmod 600) — merge

```bash
OPENAI_API_KEY=<the key>
```

### 2. `$HERMES_HOME/.env` (chmod 600)

```bash
OPENAI_API_KEY=<the key>
```

### 3. `$HERMES_HOME/config.yaml` — written by `wire_hermes.py apply`

For the default OpenAI endpoint with the default key name:

```yaml
model:
  default: "<model slug>"
  provider: "openai"
  base_url: "https://api.openai.com/v1"
  api_key: "${OPENAI_API_KEY}"
```

For any non-OpenAI base URL (Ollama-local, llama.cpp, a gateway) or a custom key name,
`wire_hermes.py` emits `provider: "custom"` + the base URL + `api_key: "${<env name>}"`
on the `model` block (Hermes's OpenAI-compatible alias), which is exactly what an
OpenAI-compatible endpoint needs. If `model.api_key_env` is `"none"` (keyless local
server), omit `api_key`.

Nothing else in `config.yaml` is touched; unknown keys in `model` are preserved.

### 4. Blueprint fields

`model.provider = "openai"`, `model.base_url`, `model.default_model`,
`model.api_key_env` (an env NAME, e.g. `OPENAI_API_KEY`, or `"none"` for keyless local).

### 5. Apply

`python3 skills/second-brain-setup/scripts/wire_hermes.py apply "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"`

## Verify

1. **API ping** (expand the env var without printing it):

   ```bash
   set -a; . ./.env; set +a
   BASE_URL="${BASE_URL:-https://api.openai.com/v1}"
   curl -sS -o /tmp/models.json -w '%{http_code}\n' \
     -H "Authorization: Bearer ${OPENAI_API_KEY}" "${BASE_URL}/models"
   python3 -c "import json;print([m['id'] for m in json.load(open('/tmp/models.json'))['data']][:10])"
   ```

   (`BASE_URL` is the blueprint's `model.base_url`; export it or substitute it literally.)

   For a keyless local server, omit the Authorization header. The list should include the
   chosen `default_model`. Or send a 1-token `/chat/completions` request with the model —
   HTTP 200 proves base URL + key + slug work.
2. `hermes --version` works (host starts) and `config.yaml`'s `model` block has the
   `api_key: "${...}"` template; ask Hermes one trivial prompt, or confirm
   `hermes mcp list` shows the vault server.
3. Failures: `401` → key wrong/missing from `$HERMES_HOME/.env`; `404` on
   `/chat/completions` → base URL should end in `/v1`; for Ollama
   `connection refused` → `ollama serve` not running; model-not-found → slug wrong.
