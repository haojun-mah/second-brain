# Agent-host playbook — Hermes (default)

Provider key: `hermes` · Playbook for `references/providers/agenthost-hermes.md`.

Hermes is the default agent host: its home is `~/.hermes` (or `$HERMES_HOME` when set),
`config.yaml` is its config, `skills/` its skills dir, `cron/jobs.json` its scheduler.
The full wiring lives in `docs/SETUP.md` (steps 3-7) and `references/blueprint.md`.

## Collect

Ask in plain text:

1. **Hermes home** — "Where is your Hermes home? (recommended: `$HERMES_HOME` if set,
   else `~/.hermes`; keep a temp dir here for an isolated test run)" → `agenthost.home`.
2. **Skills dir** — "Where should the four skills be copied? (recommended:
   `<home>/skills`)" → `agenthost.skills_dir`.
3. **Cron schedules** — "Ingester schedule? (recommended: `*/30 * * * *` — every 30
   minutes)" and "Linter schedule? (recommended: `0 3 * * 0` — weekly, Sunday 03:00)" →
   `cron.ingester`, `cron.linter`. If detection found existing jobs, show their schedules
   and recommend keeping them.

No secrets in this stage.

## Write

All Hermes wiring is done by `wire_hermes.py` (idempotent, merges into existing files)
plus `bootstrap.sh` for the build/skills:

### 1. `$HERMES_HOME/config.yaml`

- `mcp_servers.vault` — `command: node`, `args: [<repo>/mcp-vault/dist/index.js]`,
  `env:` the storage backend's keys (secret values as `"${VAR}"` templates), `timeout: 60`.
- `model` — `default`, `provider` (`custom` for SoCLaaS/OpenAI-compatible/custom,
  `openai`/`anthropic` for the built-in endpoints), `base_url`,
  `api_key: "${<API_KEY_ENV>}"`.
- `custom_providers[]` — named entry `{name, base_url, api_key: "${...}", model}` for
  SoCLaaS / custom endpoints.
- Unrelated top-level keys, other `mcp_servers` entries, other `custom_providers`
  entries and unknown keys inside `model` (including nested ones such as `headers:`) are
  preserved. Keys already correct are skipped. Before writing, `apply` verifies the merged
  YAML parses and that nothing unrelated was lost; on failure it writes nothing to
  `config.yaml` and leaves the proposed content in `config.yaml.proposed`.
- `apply` refuses a `--hermes-home` that does not match `blueprint.agenthost.home`, a
  `skills_dir` outside `--hermes-home`, and the real `~/.hermes` unless
  `--allow-production-home` is passed.

```bash
python3 skills/second-brain-setup/scripts/wire_hermes.py plan  "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"
python3 skills/second-brain-setup/scripts/wire_hermes.py apply "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"
```

### 2. `$HERMES_HOME/.env` (chmod 600)

Every env var name referenced by `${...}` in `config.yaml`: the storage credential
names (`MS_CLIENT_ID`, `MS_TENANT_ID`, `MS_REFRESH_TOKEN` / `GITHUB_TOKEN` /
`VAULT_LOCAL_PATH`) and the model API key name (`SOCLAAS_API_KEY` / `OPENAI_API_KEY` /
`ANTHROPIC_API_KEY` / custom). The Execute stage writes the values here; `wire_hermes.py`
lists the required key names in its JSON output under `env.required_keys` and never
writes or prints values. Hermes sources this file at startup.

### 3. Skills — `$agenthost.skills_dir`

`wire_hermes.py apply` copies the four skills (`second-brain-hj`, `second-brain-query`,
`second-brain-ingester`, `second-brain-linter`) into the skills dir (default
`<hermes home>/skills`), skipping any that already match byte-for-byte and never
overwriting a different existing directory. `bootstrap.sh` also installs `skills/*` into
`$SKILLS_DIR` (its own `--yes` path) — both target the same place by default.

### 4. Cron — `$HERMES_HOME/cron/jobs.json`

`wire_hermes.py apply` merges two jobs, keyed by skill/name (never clobbers unrelated
jobs; an existing matching job is updated in place only if its schedule/skill/enabled
state differs, otherwise skipped):

- `second-brain-ingest` — `skills: ["second-brain-ingester"]`, `schedule: {kind: "cron",
  expr: <cron.ingester>, display: <expr>}`, `enabled: true`, `deliver: "local"`, the
  ingester prompt (polling flow; short-circuit to IDLE when both inbox and delta are
  empty; otherwise read `AGENTS.md` and process every unprocessed file; end with a
  one-line summary or IDLE).
- `second-brain-lint` — `skills: ["second-brain-linter"]`, `schedule: {kind: "cron",
  expr: <cron.linter>, display: <expr>}`, `enabled: true`, the weekly lint prompt (read
  `AGENTS.md`, `.meta/last_lint.json`, the most recent `wiki/questions/` file for the
  carry-forward baseline; run all ten checks; apply only unambiguous auto-fixes; file
  questions for the rest; append the log entry; write `.meta/last_lint.json`).

The file keeps its `{"jobs": [...], "updated_at": ...}` shape.

### 5. Blueprint fields

`agenthost.provider = "hermes"`, `agenthost.home`, `agenthost.skills_dir`,
`cron.ingester`, `cron.linter`.

## Verify

With `HERMES_HOME` set to the chosen home:

1. `hermes mcp list` → the `vault` server listed and shows **8 tools**
   (`read_note`, `write_note`, `append_note`, `move_file`, `list_directory`,
   `search_vault`, `get_changes`, ...). Without `hermes` on PATH, verify the
   `mcp_servers.vault` block is present in `config.yaml` and
   `node mcp-vault/dist/index.js` prints `MCP server started with 8 tools`.
2. `hermes skills list` → the four `second-brain-*` skills appear (or confirm the four
   dirs exist under the skills dir with their `SKILL.md`).
3. `hermes cron list` (or inspect `$HERMES_HOME/cron/jobs.json`) → `second-brain-ingest`
   and `second-brain-lint` present, enabled, with the blueprint's cron expressions.
4. `./scripts/healthcheck.sh` → exit 0.
5. Manual test: drop a file in `sources/_inbox/` and run `second-brain-ingester` once.
