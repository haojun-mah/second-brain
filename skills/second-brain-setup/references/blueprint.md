# Blueprint schema v1 and wiring points

The blueprint is the wizard's single source of truth: a JSON file at
`$REPO_DIR/.setup-wizard/blueprint.json` (gitignored) that records every decision.
"Follow my own setup" **generates** a blueprint from the existing installation; a fresh run
**builds** one from the owner's answers; executing a setup **reads** one. Same shape both
ways — that is what makes reproduction exact.

Secrets are **never** stored in the blueprint — only env-key *names*. Values live in
`$REPO_DIR/.env` and `$HERMES_HOME/.env` only. `blueprint.py validate` rejects any
secret-bearing key (`api_key`, `token`, `secret`, `password`, ...) and any secret-looking
value (`sk-...`, `ghp_...`, `github_pat_...`, a `Bearer ...` string, a 32+ char opaque
token), unless the key is an env-name field (`api_key_env`, `env_keys`).

## Schema

```jsonc
{
  "version": 1,
  "mode": "fresh | follow-own",
  "generated_from": "answers | detection",
  "storage": {
    "provider": "onedrive | github | local | custom | unknown",
    "vault_root": "Obsidian",                 // folder inside the store; "" for repo/folder root; "unknown" if not yet known
                                              // local backend: "" = flat vault (VAULT_LOCAL_PATH IS the vault root);
                                              // non-empty = nested vault at VAULT_LOCAL_PATH/<vault_root>
    "creds": { "env_keys": ["MS_CLIENT_ID", "MS_TENANT_ID", "MS_REFRESH_TOKEN"] },
    "settings": {                              // provider-specific, non-secret only (optional)
      "repo": "owner/second-brain-vault",      // github
      "branch": "main",                        // github
      "vault_local_path": "/abs/path/vault"    // local
    }
  },
  "model": {
    "provider": "soclaas | openai | anthropic | custom | unknown",
    "base_url": "https://soclaas-api.comp.nus.edu.sg/v1",
    "default_model": "deepseek-v4.1-flash",
    "api_key_env": "SOCLAAS_API_KEY"           // env var NAME, never the value
  },
  "agenthost": {
    "provider": "hermes | custom | unknown",
    "home": "~/.hermes",
    "skills_dir": "~/.hermes/skills"
  },
  "ocr": {
    "backend": "local | soclaas | unknown",
    "venv": "~/.second-brain/ocrvenv",         // used only for backend "local"
    "model": "qwen3-vl:32b"                    // optional, soclaas only
  },
  "vault": {
    "path": "~/SecondBrainVault",              // local path (for onedrive/github: local checkout if any, else "unknown")
    "scaffolded": true
  },
  "cron": {
    "ingester": "*/30 * * * *",                // 5-field cron; "unknown" to ask
    "linter": "0 3 * * 0"
  },
  "created_at": "2026-12-18T00:00:00Z"         // UTC ISO-8601
}
```

Notes:

- `mode` records how the run was entered (`fresh` = interview, `follow-own` = generated
  from detection). The third entry point, *execute from a supplied blueprint*, uses the
  blueprint as given and is recorded in `state.json`, not in `mode`.
- `"unknown"` is an **explicit marker** meaning "the wizard must ask — never guess". The
  validator treats it as a warning, not an error, and every `unknown` must be turned into
  an explicit question before Execute.
- For `storage.provider == "local"`, `storage.vault_root` describes the layout: `""`
  means flat (`VAULT_LOCAL_PATH` itself is the vault root; wired as `VAULT_ROOT: ""`), a
  non-empty name means the vault is nested at `VAULT_LOCAL_PATH/<vault_root>`. The
  validator **warns** when a non-empty `vault_root` is inconsistent with `vault.path` /
  `storage.settings.vault_local_path` being the same directory (the flat layout); fix the
  blueprint rather than carrying the OneDrive-style `"Obsidian"` default.
- Optional `settings` objects are allowed on `storage` (github repo/branch, local path) and
  are validated only for being plain non-secret values.
- `generated_from` is `answers` for an interactive fresh run, `detection` for
  `blueprint.py from-existing`.
- `cron` accepts any valid 5-field expression; the defaults above are the repo's
  recommended schedule (ingester every 30 min, linter weekly).

`blueprint.py validate <file>` prints `OK: valid blueprint v1 (<file>)` on success (with
warnings for `unknown` markers on stdout) or `error: ...` lines and exit code 1. Errors:
missing required key, wrong `version`, an out-of-domain enum, a non-env-name in
`api_key_env` (e.g. `inline:...`) or `creds.env_keys`, a non-boolean `vault.scaffolded`,
an invalid 5-field `cron` expression, any secret-bearing key or secret-looking value.

## Every wiring point in the system

These are all the places a second-brain installation lives. Each provider playbook's
**Write** section states the exact value for its rows; the wizard's Execute stage applies
them. Nothing else is touched, and the four existing skills are never edited.

| # | Wiring point | Location | Written by | What goes there |
|---|---|---|---|---|
| 1 | Repo env | `$REPO_DIR/.env` (chmod 600) | Stage 6 / 9; bootstrap reads it | `VAULT_BACKEND`, `VAULT_ROOT`, the backend's credential block, `SECOND_BRAIN_VAULT`, `SECOND_BRAIN_OCR_BACKEND`, `SECOND_BRAIN_OCR_VENV`, `SECOND_BRAIN_OCR_MODEL`, `SOCLAAS_API_KEY`/`SOCLAAS_BASE_URL` when OCR or model is SoCLaaS |
| 2 | Agent-host env | `$HERMES_HOME/.env` (chmod 600) | Stage 6 / 9 | Every env var name the host `config.yaml` references via `${VAR}`: the storage credential names, the model API key env name (`SOCLAAS_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / custom). Hermes sources this at startup. |
| 3 | MCP server registration | `$HERMES_HOME/config.yaml` → `mcp_servers.vault` | `wire_hermes.py apply` | `command: node`, `args: [<abs path>/mcp-vault/dist/index.js]`, `env:` the backend keys with `${VAR}` secret references, `timeout: 60`. `env` always carries `VAULT_BACKEND` and an explicit `VAULT_ROOT` (`""` for a flat local vault, the folder name for a nested/OneDrive/GitHub-root layout; local writes `VAULT_LOCAL_PATH` too). Merge into `mcp_servers:`; preserve other servers (e.g. `onedrive`). |
| 4 | Model provider block | `$HERMES_HOME/config.yaml` → `model` | `wire_hermes.py apply` | `default` (model slug), `provider` (`custom` with `base_url` for OpenAI-compatible/SoCLaaS, or `openai`/`anthropic`), `base_url`, `api_key: "${API_KEY_ENV}"`. Preserves unknown extra keys already in the block. |
| 5 | Custom provider entry | `$HERMES_HOME/config.yaml` → `custom_providers[]` | `wire_hermes.py apply` | For SoCLaaS / custom endpoints: a list entry `{name, base_url, api_key: "${VAR}", model}`. Matched by `name`; replaced in place if present, never duplicated. |
| 6 | Skills dir | `$HERMES_HOME/skills/<name>/` (or `agenthost.skills_dir`) | `bootstrap.sh` and/or `wire_hermes.py apply` | Four skill directories copied verbatim: `second-brain-hj`, `second-brain-query`, `second-brain-ingester`, `second-brain-linter`. `wire_hermes.py` skips a skill whose destination already matches byte-for-byte, and never overwrites a different existing directory. |
| 7 | Scheduler — ingester | `$HERMES_HOME/cron/jobs.json` → job with `skill: second-brain-ingester` | `wire_hermes.py apply` | `name: second-brain-ingest`, `skills: ["second-brain-ingester"]`, `schedule: {kind: "cron", expr: <blueprint.cron.ingester>, display: ...}`, `enabled: true`, `deliver: "local"`, the ingester prompt (polling flow, IDLE short-circuit, summary). Merge, never clobber unrelated jobs. |
| 8 | Scheduler — linter | `$HERMES_HOME/cron/jobs.json` → job with `skill: second-brain-linter` | `wire_hermes.py apply` | `name: second-brain-lint`, `skills: ["second-brain-linter"]`, `schedule: {kind: "cron", expr: <blueprint.cron.linter>, ...}`, `enabled: true`, the weekly lint prompt (read AGENTS.md, `.meta/last_lint.json`, all ten checks, auto-fixes only when unambiguous). |
| 9 | Vault scaffold | the vault folder — `VAULT_LOCAL_PATH` (local) / local checkout or upload (onedrive, github) | `bootstrap.sh` / `scripts/init_vault.py --local <path>` / `init_vault.py --upload` | `AGENTS.md` at the root, `sources/` (incl. `_inbox/`, `written/`, `assets/`, ...), `wiki/` (incl. `index.md`, `log.md`, `concepts/`, `questions/`, ...), `.meta/` bookkeeping, from `vault-template/`. Skipped when the vault is non-empty or `vault.scaffolded` is true. |
| 10 | MCP server build | `$REPO_DIR/mcp-vault/dist/index.js` | `bootstrap.sh` (`npm install && npm run build`) | The compiled bridge Hermes spawns as a child process; `mcp_servers.vault.args[0]` must point at it. |
| 11 | OCR virtualenv | `$ocr.venv` (default `$HOME/.second-brain/ocrvenv`) | Stage 9, only when `ocr.backend == "local"` | `python3 -m venv <venv>` + `<venv>/bin/pip install rapidocr-onnxruntime`. Not created for `soclaas` OCR. |
| 12 | Runtime state | `$REPO_DIR/.setup-wizard/blueprint.json`, `state.json` (gitignored) | Wizard | Blueprint + stage progress. Nothing else is part of the wizard's state. |

### What the wizard must never touch

- `$REPO_DIR/.env` values it did not collect (merge keys, keep unrelated lines, keep
  `chmod 600`) — never commit it (it is in `.gitignore`).
- `~/.hermes` (or any agent-host home) when the blueprint points `HERMES_HOME` /
  `agenthost.home` elsewhere — pass `--hermes-home` and set `HERMES_HOME` for every
  command in an isolated run.
- Unrelated `mcp_servers` entries, unrelated `custom_providers` entries, unrelated
  `config.yaml` top-level keys or extra keys inside `model`, and unrelated cron jobs.
- The four existing skills' files (`second-brain-hj`, `second-brain-query`,
  `second-brain-ingester`, `second-brain-linter`).

## Blueprint JSON validation example

A minimal valid fresh blueprint (local storage, SoCLaaS model, Hermes host, local OCR):

```json
{
  "version": 1,
  "mode": "fresh",
  "generated_from": "answers",
  "storage": {"provider": "local", "vault_root": "", "creds": {"env_keys": ["VAULT_LOCAL_PATH"]}},
  "model": {"provider": "soclaas", "base_url": "https://soclaas-api.comp.nus.edu.sg/v1", "default_model": "qwen3.8:27b", "api_key_env": "SOCLAAS_API_KEY"},
  "agenthost": {"provider": "hermes", "home": "~/.hermes", "skills_dir": "~/.hermes/skills"},
  "ocr": {"backend": "local", "venv": "~/.second-brain/ocrvenv"},
  "vault": {"path": "/tmp/second-brain-vault", "scaffolded": false},
  "cron": {"ingester": "*/30 * * * *", "linter": "0 3 * * 0"},
  "created_at": "2026-12-18T00:00:00Z"
}
```
