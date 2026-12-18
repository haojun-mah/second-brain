# Agent-host playbook — other agent hosts (custom)

Provider key: `custom` · Playbook for `references/providers/agenthost-custom.md`.

Use when the four skills are run by an agent host other than Hermes (Claude Code, Codex,
Cursor, a custom scheduler, ...). The wizard wires the equivalent of the Hermes points in
that host's shape.

## Collect — interview the owner

Ask in plain text, one at a time:

1. **Host name and config file** — "Which agent host is it, and where is its config file?"
   → `agenthost.provider = "custom"`, record the host name in the blueprint's
   `agenthost.name` if useful, `agenthost.home` = the host's config dir.
2. **Skills dir** — "Where does the host load skills from? (I will copy the four
   `second-brain-*` skill directories there as-is.)" → `agenthost.skills_dir`.
3. **MCP server registration** — "How does the host register an MCP server? (config file
   + key shape, e.g. `mcpServers` in `~/.claude.json`, or a TOML block)" — the server
   command is the same: `node <repo>/mcp-vault/dist/index.js` with the backend env keys
   (secret values as env references if the host supports env expansion; otherwise the host's
   secret store).
4. **Model** — where the host stores its model provider/base URL/key env name; the model
   playbook still says what provider, base URL and slug to use.
5. **Scheduler** — "How does the host run scheduled prompts? (cron file, systemd timers,
   built-in scheduler)" — the two jobs are the ingester (default `*/30 * * * *`) and the
   linter (default `0 3 * * 0`), with the same prompts and the skills
   `second-brain-ingester` / `second-brain-linter`.
6. **Env file** — where the host reads env variables from (e.g. `~/.host/.env`).

## Write

Apply the same wiring as `agenthost-hermes.md` in the host's shape — nothing hardcoded to
Hermes:

1. **Host config file** — merge the vault MCP registration: command `node`, args
   `[<repo>/mcp-vault/dist/index.js]`, env: the storage keys from the blueprint
   (`VAULT_BACKEND`, `VAULT_ROOT` / `VAULT_LOCAL_PATH` / repo+branch) with secrets as env
   references, timeout 60. Preserve unrelated entries.
2. **Model block** — provider/base URL/default model/API-key env name per the chosen model
   playbook.
3. **Env file** (chmod 600) — the env var names the host config references
   (`storage.creds.env_keys`, `model.api_key_env`); Execute writes the values there and to
   `$REPO_DIR/.env`.
4. **Skills** — copy the four skill dirs into `agenthost.skills_dir` (byte-identical copies;
   skip what already matches; never edit the skills).
5. **Scheduler** — register two jobs: `second-brain-ingest` → skill
   `second-brain-ingester` at `cron.ingester`; `second-brain-lint` → skill
   `second-brain-linter` at `cron.linter`; with the same prompts as the Hermes playbook
   (see `references/blueprint.md` row 7–8). Merge into the host's existing jobs; never
   clobber unrelated jobs.
6. **Vault + MCP build** — repo scripts unchanged: `./scripts/bootstrap.sh --yes`
   (builds `mcp-vault/dist/`, scaffolds the vault) and `scripts/init_vault.py` for an
   explicit vault dir.
7. **Blueprint fields** — `agenthost.provider = "custom"`, `agenthost.home`,
   `agenthost.skills_dir`, `cron.ingester`, `cron.linter`.

`wire_hermes.py` is Hermes-only; for a custom host the wizard performs these edits
directly and records each file written in the summary. (If the host reads Hermes-shaped
`config.yaml` / `cron/jobs.json`, `wire_hermes.py plan/apply --hermes-home <dir>` still
works against its config dir.)

## Verify

1. **MCP tools** — the host lists the vault MCP server with **8 tools**; if the host has
   no list command, start `node mcp-vault/dist/index.js` and confirm it prints
   `MCP server started with 8 tools`, and check the host's MCP config was parsed (a YAML
   parse error usually means indentation).
2. **Skills** — the host's skill list shows the four `second-brain-*` skills (or the four
   dirs exist in the skills dir with `SKILL.md`).
3. **Scheduler** — the host lists `second-brain-ingest` and `second-brain-lint` enabled with
   the blueprint's schedules.
4. **Vault** — `./scripts/healthcheck.sh` exits 0 (set `SKILLS_DIR` to the host's skills
   dir and `--vault-dir` if the vault is not the default so the healthcheck checks the
   same places the host uses).
5. **Manual test** — drop a file in `sources/_inbox/` and run the ingester skill once
   through the host; a wiki page appears.
