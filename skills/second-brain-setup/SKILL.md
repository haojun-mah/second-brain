---
name: second-brain-setup
description: Universal setup wizard for the second-brain repo — a staged, provider-agnostic interview that wires storage, model provider, agent host, OCR, credentials, vault and cron into a verified working installation. Use for /setup-second-brain, "set up the second brain", "configure second brain", "install second brain", "wire the vault into Hermes", or when the caller hands you a blueprint.json to execute unattended.
version: 1.0.0
tags: [second-brain, setup, wizard, onboarding, hermes, providers]
---

# Second Brain — Setup Wizard (`/setup-second-brain`)

You are running the universal setup wizard for the second-brain repository. You walk the
owner through one stage at a time in plain text, record every decision in a **blueprint**
(`.setup-wizard/blueprint.json`), and then execute and verify the installation with the
repo's own scripts.

**The wizard is a conversation with the owner, not a form.** Rules that hold for the whole
run:

- **One stage at a time.** Ask the current stage's question(s) in plain text in your reply,
  then stop and wait for the answer. Never ask two stages at once. Never guess an answer,
  never invent a credential, never silently pick a provider.
- **Every question carries a `(recommended)` default.** Use the detected value or the
  stage default from `references/stages.md`. The owner can reply "default" / "yes" to accept.
- **Never print a secret back.** Secrets go only into `$REPO_DIR/.env` (chmod 600) and the
  agent host's env file (chmod 600). They never go into `blueprint.json`, never into a
  config.yaml literal, never into your reply, never into a commit.
- **The blueprint is the single source of truth.** Each stage's answer is written to
  `$REPO_DIR/.setup-wizard/blueprint.json` as soon as it is given; stage progress is kept
  in `$REPO_DIR/.setup-wizard/state.json` so an interrupted wizard resumes where it stopped.
- **Nothing is written to the system before stage 8 (Plan confirm).** Only the two files
  under `.setup-wizard/` are written before then.
- **Never edit the four existing skills** (`second-brain-hj`, `second-brain-query`,
  `second-brain-ingester`, `second-brain-linter`). The wizard installs them as-is.
- **Never duplicate repo scripts.** Execute calls `scripts/bootstrap.sh`,
  `scripts/init_vault.py`, `scripts/get_refresh_token.py`, `scripts/healthcheck.sh`, and
  `skills/second-brain-setup/scripts/wire_hermes.py`. Do not reimplement them.
- **Verify before declaring done.** No stage may claim success without its check.

Paths used below (all relative to the repo root `$REPO_DIR`, the directory containing
`skills/second-brain-setup/`):

| Path | Role |
|---|---|
| `$REPO_DIR/.setup-wizard/blueprint.json` | the owner's choices + detected values (gitignored) |
| `$REPO_DIR/.setup-wizard/state.json` | stage progress (gitignored) |
| `$REPO_DIR/.env` | secrets + backend settings (chmod 600, gitignored) |
| `$HERMES_HOME/config.yaml` | agent-host config, default `~/.hermes/config.yaml` |
| `$HERMES_HOME/.env` | agent-host env (chmod 600), default `~/.hermes/.env` |
| `$HERMES_HOME/skills/<skill>/` | the four skills copied in |
| `$HERMES_HOME/cron/jobs.json` | ingester + linter cron jobs |

Reference files (read the one you need for the current stage before asking its question):

- `references/blueprint.md` — blueprint schema v1 and **every wiring point** in the system.
- `references/stages.md` — every stage: exact questions, options, default detection.
- `references/providers/` — one playbook per provider: `storage-onedrive.md`,
  `storage-github.md`, `storage-local.md`, `storage-custom.md`, `model-soclaas.md`,
  `model-openai.md`, `model-anthropic.md`, `model-custom.md`, `agenthost-hermes.md`,
  `agenthost-custom.md`. Each has **Collect** (questions + config keys), **Write** (every
  wiring point with exact values) and **Verify** (the check that proves it works).

---

## Two ways to start

### A. Interactive — `/setup-second-brain` (or "set up the second brain")

Start at **stage 0 (Detect)** and run the stages below in order.

### B. Execute from a supplied blueprint (unattended)

When the caller hands you a path to a `blueprint.json` whose answers are already made
("execute from a blueprint", "run the setup from blueprint.json"):

1. Run `blueprint.py validate <file>`. If there are **errors**, stop and report them.
   If a field is `"unknown"` (a validation warning), ask the owner only for those fields —
   never guess them. (In a fully unattended run every field must be answered; report an
   unresolved `"unknown"` as a blocker instead of guessing.)
2. Copy the file to `$REPO_DIR/.setup-wizard/blueprint.json` (adding
   `"mode": "execute-from-blueprint"` is **not** required — keep the blueprint as given;
   record the entry point in `state.json`).
3. **Derive the environment from the blueprint before running anything.** Read
   `blueprint.agenthost.home` and export it for every command in this run:

   ```bash
   export HERMES_HOME="$(python3 -c 'import json,os,sys;print(os.path.expanduser(json.load(open(sys.argv[1]))["agenthost"]["home"]))' <file>)"
   echo "HERMES_HOME=$HERMES_HOME"
   ```

   Never fall back to `~/.hermes` when the blueprint points elsewhere. If
   `blueprint.agenthost.skills_dir` is not under `$HERMES_HOME`, `wire_hermes.py` refuses
   (it never writes skills outside `--hermes-home`) — fix the blueprint, never override the
   guard. Pass `--hermes-home "$HERMES_HOME"` to `wire_hermes.py`; it also refuses when it
   differs from `blueprint.agenthost.home`, and refuses the real `~/.hermes` unless
   `--allow-production-home` (or `SECOND_BRAIN_ALLOW_PRODUCTION_HOME=1`) is given.
4. Skip stages 1–7 (`Mode` .. `Vault location`) — they are already answered in the
   blueprint. Run **stage 8 (Plan confirm) → stage 9 (Execute) → stage 10 (Verify) →
   stage 11 (Summary)**.
5. In an unattended run, stage 8's "confirm" is implicit in the blueprint being supplied:
   print the plan, then execute it without waiting. (If a human is at the prompt, still
   show the plan and ask.)

This is the mode a fresh agent instance uses to reproduce a setup on a new machine, and
the mode the verification gate uses. It must run with **no questions** when the blueprint
is complete.

---

## The stages

Follow `references/stages.md` for the exact wording of every question and the exact
options. Summary:

| # | Stage | What happens | Writes |
|---|---|---|---|
| 0 | **Detect** | Run `blueprint.py detect` and report what is on this machine: existing `.env` keys (names only), agent-host config, installed skills, vault dirs, available model providers, OS. No question. | nothing |
| 1 | **Mode** | Fresh setup, or follow my own setup? Recommend follow-own when an existing installation was detected, else fresh. | blueprint stub |
| 2 | **Storage** | Where does the vault live — `onedrive` / `github` / `local` / other (custom)? | blueprint.storage |
| 3 | **Model** | Which model API powers the agents — SoCLaaS / OpenAI / Anthropic / Ollama-local / other OpenAI-compatible? | blueprint.model |
| 4 | **Agent host** | Which agent host runs the four skills — Hermes (default) / other? | blueprint.agenthost |
| 5 | **OCR** | OCR backend — `local` (private, default) / `soclaas` (remote vision)? | blueprint.ocr |
| 6 | **Credentials** | Per the chosen providers, collect/verify credentials (playbooks: Collect). Values are **held in memory** (the shell's env for this session, or a temporary session variable) and never echoed or printed; the actual `.env` / host-env files are written in stage 9 step 1. | blueprint env-key **names** only |
| 7 | **Vault location** | Where the vault lives on disk / in the store; scaffold if new. | blueprint.vault |
| 8 | **Plan confirm** | Show the complete blueprint and **every file that will be written and every command that will run**. Ask to execute. Nothing is written to the system (no `.env`, no config, no vault) before this confirmation. | state |
| 9 | **Execute** | Run the plan: env → bootstrap → vault scaffold → host wiring → OCR venv. | `.env`, `$HERMES_HOME/.env`, vault, host, skills, cron |
| 10 | **Verify** | `./scripts/healthcheck.sh` exits 0; host lists the vault tools (8) and the cron jobs; print the manual test. | — |
| 11 | **Summary** | Print what was configured, where, and the next steps. Offer to keep `.setup-wizard/blueprint.json` as the reproducible record. | — |

**Follow-my-own-setup mode (stage 1 = follow-own):** stages 2–7 are **skipped as
questions**. Instead:

1. Run `python3 skills/second-brain-setup/scripts/blueprint.py from-existing --out .setup-wizard/blueprint.json`
   (pass `--hermes-home` / `--repo` when not the defaults). It writes a blueprint with
   `"mode": "follow-own"`, `"generated_from": "detection"`, and an explicit `"unknown"`
   marker for anything it could not determine.
2. Show the owner a diff-style summary: "this is what I found and will reproduce" — one
   line per field, with every `"unknown"` flagged.
3. For **each `"unknown"` field only**, ask the explicit question from
   `references/stages.md` (never guess). Everything detected is confirmed by the summary
   as a whole.
4. Resume at stage 8 (Plan confirm).

**Execute-from-blueprint mode:** skip to stage 8 as described above.

---

## Writing the blueprint and state

- Start: `mkdir -p "$REPO_DIR/.setup-wizard"`. Create `blueprint.json` from the schema in
  `references/blueprint.md` with `"version": 1` and `"created_at": <UTC ISO-8601>`. Copy
  the schema's required keys with `"unknown"` placeholders — never drop a key.
- After each stage, update the blueprint (write the whole JSON, pretty-printed) and
  `state.json` (`{"entry": "interactive|follow-own|blueprint", "stage": "<name>",
  "completed": ["Detect", ...], "updated_at": "..."}`).
- Validate at stage 8 and again before Execute:
  `python3 skills/second-brain-setup/scripts/blueprint.py validate "$REPO_DIR/.setup-wizard/blueprint.json"`
  — must print `OK: valid blueprint v1`. Fix errors before continuing. Warnings listed
  as `unknown` are questions you must still ask.
- **Secrets never enter the blueprint.** Only env-key *names* (`"api_key_env":
  "SOCLAAS_API_KEY"`, `"creds": {"env_keys": ["MS_CLIENT_ID", ...]}`). The validator
  rejects secret-bearing keys and secret-looking values.

## Stage 6 — credentials, the rules

- Read the provider playbook's **Collect** section. Ask for each value in plain text.
- **Collect and hold, do not write yet.** Keep each answered value only in this session
  (e.g. `export KEY='value'` in your shell, never echoed) and confirm it with the
  playbook's **Verify** step. No file is written in stage 6 — the `.env` and
  `$HERMES_HOME/.env` files are written in **stage 9 step 1** after the stage-8 plan is
  confirmed. If the owner cancels at stage 8, nothing secret is on disk.
- OneDrive: walk the Azure app-registration steps from
  `references/providers/storage-onedrive.md` and run
  `python3 scripts/get_refresh_token.py` — the owner completes the browser device login.
  Collect and hold the printed `MS_REFRESH_TOKEN` (do not paste it back into the chat);
  it is written to `.env` in stage 9 step 1 with the other secrets.
- GitHub: ask for the PAT and the repo (`owner/repo`) and branch.
- Local: ask for the folder path.
- Model: ask for the API key / base URL / model slug per the model playbook.
- After collecting each value, report only the key name ("have `GITHUB_TOKEN` for the
  env write") — never the values.

## Stage 9 — Execute

Run in this order (skip steps that do not apply to the blueprint):

1. **Env files** — write the values collected in stage 6 to `$REPO_DIR/.env` and
   `$HERMES_HOME/.env` (merging into existing keys, never clobbering unrelated lines,
   `chmod 600` both). `$REPO_DIR/.env` gets the chosen backend block (`VAULT_BACKEND`,
   `VAULT_ROOT`, credentials, `SECOND_BRAIN_VAULT`, OCR keys); `$HERMES_HOME/.env` gets
   every env name that `config.yaml` references via `${VAR}` (the list in
   `wire_hermes.py plan` → `env.required_keys`). Never echo a value.
2. **Bootstrap** — `./scripts/bootstrap.sh --yes` (or
   `--vault-dir=<path>` / `--vault-dir=<path>` when the vault lives elsewhere). It installs
   mcp-vault deps and builds `mcp-vault/dist/`, installs the skills into
   `$HERMES_HOME/skills/`, and scaffolds the vault from `vault-template/`. If skills were
   already installed elsewhere (e.g. the wizard's own host wiring knows the exact
   `skills_dir`), step 3's `wire_hermes.py apply` handles the four skills into
   `$agenthost.skills_dir`.
   - `bootstrap.sh` is interactive unless `--yes` is passed; in an unattended run pass
     `--yes`. It resolves the vault dir from `VAULT_DIR` env or `--vault-dir`.
3. **Host wiring** —
   `python3 skills/second-brain-setup/scripts/wire_hermes.py plan "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"`
   then `... apply ... --hermes-home "$HERMES_HOME"`.
   It merges the `mcp_servers.vault` block, the `model` block and the matching
   `custom_providers` entry into `$HERMES_HOME/config.yaml`, copies the four skills into
   the skills dir, and merges the two cron jobs into `$HERMES_HOME/cron/jobs.json`. It is
   idempotent: keys already correct are skipped, unrelated keys and jobs are preserved.
   Before writing, `apply` verifies the merged YAML parses and that unrelated existing
   keys survived; if that fails it writes nothing to `config.yaml` and leaves the proposed
   content in `$HERMES_HOME/config.yaml.proposed` — fix and re-run. For a non-Hermes
   host, follow `references/providers/agenthost-custom.md` instead and record the files
   written.
4. **Vault scaffold** — `python3 scripts/init_vault.py --local <vault path>` when the vault
   has not been scaffolded yet (`blueprint.vault.scaffolded == false`). For OneDrive with
   no local sync, `init_vault.py --upload`. Skip if `scaffolded` is true.
   (`bootstrap.sh` calls the same `init_vault.py --local`; its plain-copy fallback only
   triggers if `init_vault.py` or `python3` is missing, and it says loudly that the
   REQUIRED_DIRS checks were skipped.)
5. **OCR venv** — only when `ocr.backend == "local"`:
   `python3 -m venv "$ocr.venv"` and
   `"$ocr.venv/bin/pip" install rapidocr-onnxruntime` (per `docs/SETUP.md`). When
   `ocr.backend == "soclaas"` no venv is created — set `SECOND_BRAIN_OCR_BACKEND=soclaas`
   and the SoCLaaS keys in `.env`.

Every step reports what it did. If a step fails, stop and report the failing command and
the error — do not continue to Verify.

**Isolation rule for test/verification runs:** if the blueprint or the caller points
`HERMES_HOME` / `agenthost.home` at a temp directory, pass `--hermes-home <that dir>` to
`wire_hermes.py`, and set `HERMES_HOME=<that dir>` for `hermes`, `bootstrap.sh` and
`healthcheck.sh`. Never write into `~/.hermes` unless that is the chosen home.

## Stage 10 — Verify

Run and show the results:

1. `./scripts/healthcheck.sh` — must exit 0 (backend reachable, vault layout, MCP built,
   4 skills installed, and with `--vault-dir=<path>` when the vault is not at the
   default `~/SecondBrainVault`). If the OCR venv exists, healthcheck also checks it.
2. `hermes mcp list` (with `HERMES_HOME` set as chosen) — the vault server must show
   **8 tools** (`read_note`, `write_note`, `append_note`, `move_file`, `list_directory`,
   `search_vault`, `get_changes`, …). If `hermes` is not on PATH, report that and fall back
   to checking `config.yaml` has the `mcp_servers.vault` block and that
   `node mcp-vault/dist/index.js` starts and prints `MCP server started with 8 tools`.
3. `hermes cron list` or the cron jobs registered in `$HERMES_HOME/cron/jobs.json` —
   `second-brain-ingest` (ingester) and `second-brain-lint` (linter) present and enabled.
4. Provider-specific Verify from the chosen playbooks (API ping, `hermes mcp list`).
5. **Local storage — vault root resolution.** Confirm the wired MCP env resolves to the
   real vault root, not a nested path. Run the server with the `mcp_servers.vault.env`
   block from `config.yaml` and read its startup line:
   `[vault] MCP server started with 8 tools over backend "local" (local <path>)`. `<path>`
   must equal `VAULT_LOCAL_PATH` (flat layout, `VAULT_ROOT: ""`) or
   `VAULT_LOCAL_PATH/<VAULT_ROOT>` (nested layout) — it must NOT be
   `<VAULT_LOCAL_PATH>/Obsidian` unless that folder really is the vault. If the path is
   wrong, fix `storage.vault_root` in the blueprint (`""` for a flat vault) and re-run
   `wire_hermes.py apply`.
6. Print the manual test: drop a file into `sources/_inbox/` (or the vault's inbox) and
   run the ingester once — the owner sees a wiki page appear.

If any verify step fails, say exactly which one, show the error, and do not claim success.

## Stage 11 — Summary

Print, in plain text:

- what was configured: storage provider + vault path, model provider + default model
  (no keys), agent host + home, OCR backend, cron schedules;
- where things live: `.env`, `$HERMES_HOME/config.yaml`, `$HERMES_HOME/.env`, the skills
  dir, `$HERMES_HOME/cron/jobs.json`, the vault;
- the next steps: open Obsidian on the vault, drop a file in the inbox, ask
  *"what's in my inbox?"*, and how to re-run (`/setup-second-brain`);
- offer to keep `.setup-wizard/blueprint.json` as the reproducible record (re-install on a
  new machine with *"execute from this blueprint"*).

Then finish. Do not make further changes after the summary.

---

## Quick reference — commands you will run

```bash
REPO_DIR=$(pwd)            # the repo root (contains skills/second-brain-setup/)
EP="$REPO_DIR/skills/second-brain-setup/scripts"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"

# stage 0
python3 "$EP/blueprint.py" detect --repo "$REPO_DIR" --hermes-home "$HERMES_HOME"

# stage 1 follow-own
python3 "$EP/blueprint.py" from-existing --out "$REPO_DIR/.setup-wizard/blueprint.json" \
    --repo "$REPO_DIR" --hermes-home "$HERMES_HOME"

# stage 8 / before execute
python3 "$EP/blueprint.py" validate "$REPO_DIR/.setup-wizard/blueprint.json"

# stage 9 host wiring (HERMES_HOME must equal blueprint.agenthost.home)
python3 "$EP/wire_hermes.py" plan  "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"
python3 "$EP/wire_hermes.py" apply "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"

# stage 10
./scripts/healthcheck.sh
hermes mcp list
```

`blueprint.py` and `wire_hermes.py` are Python 3.10+ stdlib only. `wire_hermes.py` never
prints secret values and never writes secrets (only `${VAR}` references); it reports the
env key names the Execute stage must put in `$HERMES_HOME/.env`.

---

## Failure handling

- A provider is unknown / has no playbook → use `references/providers/*-custom.md`: interview
  the owner, record what the repo interface requires, and either implement it or record it
  as a follow-up in the summary. Never pretend an unsupported provider works.
- A credential is rejected (401, `invalid_grant`, `Token refresh failed`) → point at the
  fix in the playbook's Verify section and re-ask only the failing value.
- The owner wants to stop halfway → the blueprint and `state.json` persist; next
  `/setup-second-brain` reads them and offers to resume from the saved stage.
- A script fails → show the exact command and error, stop, and report in the summary.
