# Stages — exact questions, options, and defaults

One stage at a time. Ask in plain text in your reply, list the options with a
**(recommended)** marker on the default, then wait for the owner's answer. "default" or
"yes" accepts the recommended option. Never guess, never skip a question whose answer is
`"unknown"`.

The default for every question comes from **stage 0's detection** (`blueprint.py detect`):
its JSON has `env_file.settings`, `agenthost.config_present`, `agenthost.mcp_servers`,
`agenthost.model`, `agenthost.custom_providers`, `agenthost.skills_installed`,
`agenthost.cron_jobs`, `agenthost.hermes_env_keys`, `vault_dirs`,
`available_model_providers`, `ocr`. How each default is derived is stated below.

---

## Stage 0 — Detect (no question)

Run:

```bash
python3 skills/second-brain-setup/scripts/blueprint.py detect \
    --repo "$REPO_DIR" --hermes-home "${HERMES_HOME:-$HOME/.hermes}"
```

The command prints a JSON report. Report to the owner, in a few plain lines:

- whether `.env` exists and **which key names** are set (never values);
- whether a Hermes config exists (`~/.hermes/config.yaml`), what `mcp_servers` names it
  has, the detected model provider/base_url/default model, the env-key **names** the
  config references;
- which of the four skills are already installed;
- existing vault directories found;
- available model providers (based on which API key names are present anywhere);
- the OS.

If nothing is detected (no `.env`, no hermes home, no vault), say "nothing existing was
detected — this is a fresh setup". No blueprint is written at this stage. Record
`stage: "Detect"` in `state.json`.

---

## Stage 1 — Mode

**Question:**

> Do you want a **fresh setup** or to **follow your own setup**?
>
> - **Follow my own setup (recommended)** — reconstruct the installation already on this
>   machine from a blueprint generated from detection, and re-wire it as-is.
> - **Fresh setup** — walk through storage, model, agent host, OCR and credentials one by
>   one.

**Options:** `follow-own` / `fresh`.

**Default detection:** `follow-own` when stage 0 detected an existing installation — any
of: `.env` present, `agenthost.config_present`, `agenthost.skills_installed` non-empty,
`agenthost.cron_jobs` non-empty, `agenthost.hermes_env_present`, or a vault dir found.
Otherwise `fresh`.

**Writes:** create `.setup-wizard/blueprint.json` (stub with every required key, schema in
`references/blueprint.md`), `mode` = the answer, `generated_from` = `"answers"` (fresh) or
`"detection"` (follow-own).

If **follow-own**: run `blueprint.py from-existing --out .setup-wizard/blueprint.json`
(which overwrites the stub with the detected values and `"unknown"` markers), show the
owner a diff-style summary of every field ("this is what I found and will reproduce"),
and for **each `"unknown"` field only** ask the corresponding question from the stage that
owns it (Stages 2–7 below). Then go straight to **Stage 8**.

---

## Stage 2 — Storage provider

**Question:**

> Where should the vault live?
>
> - **OneDrive (recommended)** — synced across devices with Obsidian mobile; needs a
>   Microsoft Graph app registration and a refresh token (`MS_CLIENT_ID`,
>   `MS_TENANT_ID`, `MS_REFRESH_TOKEN`).
> - **GitHub** — a git repo; every write is a commit; needs a personal access token
>   (`GITHUB_TOKEN`, `GITHUB_VAULT_REPO`, `GITHUB_VAULT_BRANCH`).
> - **Local folder** — a directory on this machine; no credentials (`VAULT_LOCAL_PATH`).
>   Recommended when you are just trying it out.
> - **Other (custom)** — a store with no playbook yet; I will interview you for its
>   connector details.

**Options:** `onedrive` / `github` / `local` / `custom`.

**Default detection:** an existing vault was detected in `.env`'s `VAULT_BACKEND` (or in
the `mcp_servers.vault` env `VAULT_BACKEND` of `~/.hermes/config.yaml`) → recommend
**reusing it** (that provider). Otherwise recommend `onedrive`; say in the same breath that
`local` is the choice for just trying it out. If `vault_dirs` found an existing vault on
disk, note it ("found a vault at `<path>` — I recommend reusing it").

**Writes:** `storage.provider`, `storage.vault_root` (from the playbook's Collect answers
or `"unknown"` for now), `storage.creds.env_keys` (the key names from the playbook).
Then read and follow `references/providers/storage-<choice>.md` into stage 6.

---

## Stage 3 — Model provider

**Question:**

> Which model API should power the agents?
>
> - **SoCLaaS (recommended on this machine)** — an OpenAI-compatible endpoint; needs its
>   base URL, a model slug, and an API key. Works for any SoCLaaS instance.
> - **OpenAI** — `api.openai.com`, or any OpenAI-compatible endpoint (incl. a local
>   Ollama / llama.cpp server — you give me the base URL).
> - **Anthropic** — Claude models.
> - **Other / custom OpenAI-compatible gateway** — any other endpoint.

(Omit the "(recommended on this machine)" marker when the detected default is something
else.)

**Options:** `soclaas` / `openai` / `anthropic` / `custom` (the Ollama-local choice is the
`openai` playbook with a local base URL, e.g. `http://localhost:11434/v1`).

**Default detection:** from `detect`'s `agenthost.model.provider` / `model.provider` when
it is not `unknown` — recommend that provider and show its detected base URL and default
model. Otherwise, if `available_model_providers` contains a provider (an API-key name was
found in `.env` or `~/.hermes/.env`), recommend it. Otherwise recommend **SoCLaaS** on
this machine (`https://soclaas-api.comp.nus.edu.sg/v1`).

**Writes:** `model.provider`, `model.base_url`, `model.default_model`,
`model.api_key_env` (the env var NAME — from the playbook). Then follow
`references/providers/model-<choice>.md`.

---

## Stage 4 — Agent host

**Question:**

> Which agent host should run the four second-brain skills?
>
> - **Hermes (recommended)** — the default host: `~/.hermes/config.yaml` gets the MCP
>   server, model and custom-provider blocks, the skills are copied into
>   `~/.hermes/skills/`, and the two cron jobs go into `~/.hermes/cron/jobs.json`.
> - **Other (custom)** — I will ask where its config, skills dir and scheduler live and
>   wire those.

**Options:** `hermes` / `custom`.

**Default detection:** `hermes` when `~/.hermes/config.yaml` exists or `~/.hermes` exists,
or on any machine without another detected host (it is the default). If
`agenthost.provider` in the detection is a custom host, recommend that.

**Writes:** `agenthost.provider`, `agenthost.home` (default `~/.hermes`, or
`$HERMES_HOME` when set), `agenthost.skills_dir` (default `<home>/skills`). Then follow
`references/providers/agenthost-<choice>.md`.

---

## Stage 5 — OCR backend

**Question:**

> How should screenshots and images be read (OCR)?
>
> - **Local (recommended)** — RapidOCR runs on this machine in a dedicated virtualenv
>   (`~/.second-brain/ocrvenv`); images never leave the machine. Nothing is installed
>   unless you pick this.
> - **SoCLaaS remote** — a vision model over the SoCLaaS API (`SOCLAAS_API_KEY`,
>   `SOCLAAS_BASE_URL`, `SECOND_BRAIN_OCR_MODEL=...`). The image bytes are sent to that
>   service.
>
> You can also skip OCR — it is optional and the ingester degrades gracefully.

**Options:** `local` (default) / `soclaas` / skip (record `local` with `venv` left blank
and note "OCR not installed" in the summary; the default variable in `.env` is `local`
either way).

**Default detection:** `detect`'s `ocr.backend` when set (`SECOND_BRAIN_OCR_BACKEND` in
`.env`); else `local`. Show `ocr.venv_exists` if the venv already exists.

**Writes:** `ocr.backend`, `ocr.venv` (default `~/.second-brain/ocrvenv`; for `soclaas`
still keep the path, it is unused), optional `ocr.model` (`qwen3-vl:32b` default for
soclaas).

---

## Stage 6 — Credentials

Per chosen provider — follow the **Collect** section of each selected playbook
(`references/providers/storage-<x>.md`, `model-<x>.md`, `agenthost-<x>.md`). Ask for one
provider's values at a time, in plain text. Rules:

- **Collect and hold — do not write files yet.** Keep each value in this session only
  (e.g. `export KEY='value'`, never echoed) until the stage-8 plan is confirmed; the
  `.env` / `$HERMES_HOME/.env` writes happen in stage 9 step 1. Never echo a value back;
  report only the key name.
- The blueprint records only the env-key **names** (`storage.creds.env_keys`,
  `model.api_key_env`, `ocr` keys in `.env`).
- OneDrive: walk the Azure app-registration steps (`storage-onedrive.md`), then run
  `python3 scripts/get_refresh_token.py` for the device-code login and collect
  and hold the printed `MS_REFRESH_TOKEN` (written to `.env` in stage 9 step 1).
- GitHub: the PAT, repo (`owner/repo`), branch (`main`).
- Local: the vault folder path (also `storage.settings.vault_local_path`).
- Model: API key + base URL + model slug per the model playbook (model slug is not a
  secret — it goes in the blueprint as `model.default_model`).
- Verify each credential with the playbook's **Verify** step before moving on; on a
  failure, show the fix and re-ask only the failing value.

**Writes:** `storage.settings` for github/local and the credential **names** in the
blueprint; the secret values are held in memory and written to `$REPO_DIR/.env` /
`$HERMES_HOME/.env` in stage 9 step 1 (chmod 600, merge keys, keep unrelated lines).
Then **Stage 7**.

---

## Stage 7 — Vault location

**Question:**

> Where should the vault live?
>
> - **<detected vault path> (recommended)** — reuse the vault already at this path.
> - **`$HOME/SecondBrainVault`** — the default new local vault (OneDrive: `Obsidian/` in
>   your OneDrive folder).
> - or tell me another path.

**Options:** reuse detected vault / `$HOME/SecondBrainVault` / other path.

**Default detection:** `detect`'s `vault_dirs[0]` when non-empty (existing vault); else,
for `local` storage `$HOME/SecondBrainVault`, for `onedrive` the OneDrive `Obsidian/`
folder when a OneDrive folder is present, for `github` the local clone path if any
(else that stays `"unknown"` only for the local-checkout field; the GitHub repo itself
is in `storage.settings.repo`). For `onedrive`/`github` the `vault.path` records the local
checkout if one exists, otherwise leave it `"unknown"` and say the vault lives in the
store (it is not needed for the store-only flow; `init_vault.py --upload` scaffolds it
through Graph).

**Writes:** `vault.path`, `vault.scaffolded` (`true` if the detected vault already has
`AGENTS.md` / `wiki/` / `sources/`, else `false`).

In **follow-own** mode this stage was already answered from detection unless
`vault.path` was `"unknown"`.

---

## Stage 8 — Plan confirm

Validate first:

```bash
python3 skills/second-brain-setup/scripts/blueprint.py validate \
    "$REPO_DIR/.setup-wizard/blueprint.json"
```

Then print the complete plan in plain text and ask:

> Here is the plan. Execute it?
>
> - **Execute (recommended)**

The plan must list:

1. **Choices** — every blueprint field (storage + vault root, model provider + base URL +
   default model + the env-key *name* for its key, agent host + home, OCR backend + venv,
   vault path + scaffolded or not, both cron schedules). Never a secret value.
2. **Files that will be written** — from `wire_hermes.py plan` and the Execute steps:
   `$REPO_DIR/.env` (keys), `$HERMES_HOME/.env` (keys), `$HERMES_HOME/config.yaml`
   (`mcp_servers.vault`, `model`, `custom_providers` entry), the four skill directories,
   `$HERMES_HOME/cron/jobs.json` (the two jobs), the vault scaffold, the OCR venv.
   Running `wire_hermes.py plan <blueprint> --hermes-home <home>` shows the exact blocks and
   which actions are `create`/`update`/`skip-correct`.
3. **Commands that will run** — `bootstrap.sh`, `init_vault.py`, `wire_hermes.py apply`,
   the OCR venv commands, `healthcheck.sh`.

**Options:** `execute` (default) / `cancel`. Nothing runs before the owner confirms
(except in *execute-from-a-supplied-blueprint* mode, where the blueprint itself is the
confirmation and the plan is printed then executed without waiting).

**Writes:** `state.json` stage `Plan confirm`.

---

## Stage 9 — Execute

Run the plan in the order given in `SKILL.md` ("Stage 9 — Execute"):

1. env files (write the stage-6 values to `$REPO_DIR/.env` and `$HERMES_HOME/.env`,
chmod 600) → 2. `bootstrap.sh --yes [--vault-dir=<path>]` → 3.
`wire_hermes.py apply <blueprint> --hermes-home <home>` (or the custom host playbook) →
4. vault scaffold (`init_vault.py --local <path>` when `vault.scaffolded == false`; for
OneDrive without a local sync, `init_vault.py --upload`) → 5. OCR venv when
`ocr.backend == "local"` (`python3 -m venv <venv>`; `<venv>/bin/pip install
rapidocr-onnxruntime`).

Each step's output is shown as it completes. A failure stops the stage: report the exact
command and error, do not proceed to Verify.

**Writes:** everything listed in stage 8. Then **Stage 10**.

---

## Stage 10 — Verify

No question. Run and show:

1. `./scripts/healthcheck.sh` (add `--vault-dir=<path>` if the vault is not the default
   `~/SecondBrainVault`; set `HERMES_HOME` for an isolated home) — must exit 0.
2. `hermes mcp list` — shows the `vault` server with **8 tools**. (Without `hermes` on
   PATH: confirm the `mcp_servers.vault` block in `config.yaml` and that
   `node mcp-vault/dist/index.js` starts and prints `MCP server started with 8 tools`.)
3. `hermes cron list` (or inspect `$HERMES_HOME/cron/jobs.json`) — `second-brain-ingest`
   and `second-brain-lint` present and enabled with the blueprint's schedules.
4. The chosen provider playbooks' **Verify** checks.
5. For `local` storage, verify the wired env resolves to the real vault root: run the
   server with `config.yaml`'s `mcp_servers.vault.env` and check its startup line shows
   `local <VAULT_LOCAL_PATH>` (flat, `VAULT_ROOT: ""`) or `local <VAULT_LOCAL_PATH>/<VAULT_ROOT>`
   (nested) — not a nested `<path>/Obsidian` you did not ask for.
6. Print the manual test: drop a file in `sources/_inbox/` and run the ingester once.

If any check fails, say which, show the error, and do not claim success.

---

## Stage 11 — Summary

No question. Print what was configured (no secrets), where each piece lives (`.env`,
`$HERMES_HOME/config.yaml`, `$HERMES_HOME/.env`, skills dir, `$HERMES_HOME/cron/jobs.json`,
vault path), the next steps (open Obsidian on the vault, drop a file in the inbox, ask
*"what's in my inbox?"*, re-run with `/setup-second-brain`), and offer to keep
`.setup-wizard/blueprint.json` as the reproducible record (re-run on a new machine with
*"execute from this blueprint"*). Finish.
