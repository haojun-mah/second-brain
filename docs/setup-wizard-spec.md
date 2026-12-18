# Universal Setup Wizard — Spec (draft for owner review)

Issue: https://github.com/haojun-mah/second-brain/issues/4
Status: DRAFT — awaiting owner approval before implementation.

---

## 1. Goal

A staged, provider-agnostic setup wizard for the second brain, run **by the agent, with
the owner**, in one session: `/setup-second-brain`. The wizard asks what the owner wants
at every stage, offers a recommended default at every question (Cursor-style), and then
wires the chosen **model provider**, **agentic provider**, and **storage provider** into
the second-brain blueprint end to end, finishing with a verified working setup.

Two modes:

- **Fresh setup** — stage-by-stage questions, defaults pre-filled from what the wizard
  detects on the machine.
- **Follow my own setup** — the owner's existing configuration (`.env`, agent-host
  config, vault location, cron jobs) is parsed into a **blueprint** and reproduced as-is.
  Used for re-installing on a new machine, migrating, or re-wiring after a break.

A third entry point is derived from the blueprint being data: **execute from a supplied
blueprint** (`blueprint.json` handed to the wizard). The stages still run and are still
verified, but the questions are already answered — this is what lets a fresh agent
instance run the whole setup unattended, and it is the mode the verification gate uses.

## 2. Design principles

1. **Stages, not a form.** Like `setup-pstack`: the wizard runs one stage at a time in
   the chat, asks in plain text, shows options with a **(recommended)** marker, and waits
   for the owner's answer. The owner can accept the default at every stage and be done
   fast.
2. **Provider-agnostic by structure, not by hardcoding.** Each known provider is a
   **playbook file** in the skill. Adding a provider = adding one playbook file. Unknown
   providers fall into a `custom` playbook that interviews the owner and writes a new
   playbook as part of the run.
3. **The blueprint is data.** The wizard's decisions are recorded in a blueprint file
   (JSON). Execution reads the blueprint; "follow my own setup" *generates* the blueprint
   from existing config. Same shape both ways — that is what makes reproduction exact.
4. **Reuse the repo's scripts.** `bootstrap.sh`, `healthcheck.sh`, `init_vault.py`,
   `get_refresh_token.py` stay the execution backbone. The wizard orchestrates them; it
   does not duplicate them.
5. **Secrets discipline unchanged.** Secrets go in `.env` (chmod 600) and the agent
   host's env (`~/.hermes/.env`), never into committed config. The wizard follows
   docs/CREDENTIALS.md and never prints secrets back.
6. **Verify before declaring done.** No stage of the wizard may claim success without its
   check. The wizard ends with `./scripts/healthcheck.sh` passing and a manual test the
   owner can run.

## 3. Invocation and file layout

Invoked as **`/setup-second-brain`** (skill name `second-brain-setup`, description
advertises the command). Lives in the repo as a fifth skill:

```
skills/second-brain-setup/
├── SKILL.md                     # the wizard protocol: stages, questions, defaults, gates
├── references/
│   ├── blueprint.md             # blueprint schema + every wiring point in the system
│   ├── stages.md                # the exact stage list, questions, options, defaults
│   └── providers/
│       ├── storage-onedrive.md  # per-provider playbooks (see §5)
│       ├── storage-github.md
│       ├── storage-local.md
│       ├── storage-custom.md    # interview → new playbook file
│       ├── model-soclaas.md
│       ├── model-openai.md      # OpenAI-compatible endpoints (incl. local llama/ollama)
│       ├── model-anthropic.md
│       ├── model-custom.md
│       ├── agenthost-hermes.md  # default agent host
│       └── agenthost-custom.md  # other hosts: skills dir, MCP registration, scheduler
└── scripts/
    ├── blueprint.py             # read/write/validate blueprint JSON; detect existing setup
    └── wire_hermes.py           # idempotent config.yaml + cron registration (Hermes host)
```

Runtime state (gitignored): `$REPO_DIR/.setup-wizard/`

```
.setup-wizard/
├── blueprint.json    # the owner's choices + detected values (the single source of truth)
└── state.json        # stage progress, so an interrupted wizard resumes where it stopped
```

## 4. The stages

Each stage: **ask → confirm → write blueprint → (only at execute stage) act**. Nothing is
written to the system before the plan is confirmed, except the blueprint/state files.

| # | Stage | Ask | Default (recommended) |
|---|---|---|---|
| 0 | **Detect** | (no question — report) Scan: existing `.env`, agent-host config (`~/.hermes/config.yaml`), installed skills, existing vault, available model providers, machine OS. | — |
| 1 | **Mode** | Fresh setup, or **follow my own setup**? If a prior installation was detected, recommend following it. | follow-own when detected, else fresh |
| 2 | **Storage provider** | Where does the vault live? `onedrive` / `github` / `local` / other (custom). If existing vault found: recommend reusing it. | onedrive (mobile+Obsidian), `local` when just trying |
| 3 | **Model provider** | Which model API powers the agents? SoCLaaS / OpenAI / Anthropic / Ollama-local / other OpenAI-compatible. Detect what the machine already has configured and recommend that. | detected provider, else SoCLaaS on this machine |
| 4 | **Agentic provider** | Which agent host runs the four skills? Hermes (default) / other (custom interview). | hermes |
| 5 | **OCR backend** | `local` (private, default) / `soclaas` (remote vision model). | local |
| 6 | **Credentials** | Per chosen provider: collect/verify credentials. OneDrive walks the Azure app-registration steps and runs `scripts/get_refresh_token.py`; GitHub asks for the PAT; local asks for the path. Every secret written to `.env` (chmod 600) and host env. | — |
| 7 | **Vault location** | Where the vault lives on disk / in the store; scaffold with `vault-template/` if new. | existing vault, else `$HOME/SecondBrainVault` (or OneDrive `Obsidian/`) |
| 8 | **Plan confirm** | Show the complete blueprint (every choice, every file that will be written, every command that will run) and ask to execute. Nothing runs before this. | execute |
| 9 | **Execute** | Run the plan: `.env` write → `bootstrap.sh` (deps, MCP build, skills install) → vault scaffold (`init_vault.py`) → agent-host wiring (MCP `mcp_servers` block, model block, cron jobs for ingester+linter) → OCR venv if local OCR chosen. | — |
| 10 | **Verify** | `./scripts/healthcheck.sh` must pass; `hermes mcp list` shows 8 vault tools; cron jobs listed; print the manual test (drop a file in `sources/_inbox/`, run the ingester once). | — |
| 11 | **Summary** | Print what was configured, where, and the next steps. Offer: register the follow-my-own-setup blueprint as the reproducible record. | — |

In **follow-my-own-setup** mode, stages 2–7 are skipped as questions: the blueprint is
generated from detection, shown to the owner as a diff-style summary ("this is what I
found and will reproduce"), and the flow resumes at stage 8. Anything the detection could
not determine becomes an explicit question — never a guess.

## 5. Provider playbooks

A playbook is a short markdown file that tells the agent exactly:

1. **Collect** — the questions and the exact config keys this provider needs
   (e.g. OneDrive: `MS_CLIENT_ID`, `MS_TENANT_ID`, `MS_REFRESH_TOKEN`).
2. **Write** — every wiring point: `.env` block, `mcp_servers` env block, model block,
   cron prompts, skill paths.
3. **Verify** — the check that proves this provider works (healthcheck section, API ping,
   `hermes mcp list`).

Known wiring points (the full list lives in `references/blueprint.md`):

- `$REPO_DIR/.env` — `VAULT_BACKEND`, backend credential block, OCR keys
- agent-host config — MCP server registration (command/args/env), model provider
  (provider/base_url/api_key/default model), custom providers
- agent-host skills dir — the four skills copied in
- agent-host scheduler — ingester cron (every 30 min) + linter cron (weekly)
- vault — scaffolded from `vault-template/`, `AGENTS.md` contract at root
- `$HOME/.second-brain/ocrvenv` — only when local OCR chosen

**Custom providers:** if the owner names a provider with no playbook (e.g. a Dropbox
vault or a self-hosted LLM gateway), the `custom` playbook interviews them for the
connector details, implements/reuses a backend where the repo interface allows, and
writes a new playbook file so the next run knows it. If a truly new storage backend is
needed, the wizard states exactly what `mcp-vault/src/backends/` requires (the
`VaultBackend` interface, register in `backends/index.ts`) and either implements it in the
run or records it as a follow-up — it never silently pretends.

## 6. Blueprint schema (v1)

```jsonc
{
  "version": 1,
  "mode": "fresh | follow-own",
  "generated_from": "answers | detection",
  "storage": { "provider": "onedrive", "vault_root": "Obsidian", "creds": { "env_keys": ["MS_CLIENT_ID", "..."] } },
  "model":   { "provider": "soclaas", "base_url": "…", "default_model": "deepseek-v4.1-flash", "api_key_env": "SOCLAAS_API_KEY" },
  "agenthost": { "provider": "hermes", "home": "~/.hermes", "skills_dir": "~/.hermes/skills" },
  "ocr":  { "backend": "local", "venv": "~/.second-brain/ocrvenv" },
  "vault": { "path": "~/SecondBrainVault", "scaffolded": true },
  "cron": { "ingester": "*/30 * * * *", "linter": "0 3 * * 0" },
  "created_at": "…"
}
```

Secrets are **never** stored in the blueprint — only env-key *names*. Values live in
`.env` / host env only.

## 7. Non-goals

- No new runtime dependency: the wizard is a skill + two small Python scripts.
- No headless/CI mode in v1 (the owner is in the loop by design).
- No migration of vault *content* between backends in v1 (record as follow-up; the
  blueprint notes the old backend).
- The wizard never edits the four existing skills' behaviour; it installs them as-is.

## 8. Acceptance (maps to the approved criteria sheet)

1. `wizard-skill-exists` — `skills/second-brain-setup/` present, invocable as
   `/setup-second-brain`.
2. `provider-agnostic` — model/agentic/storage choice via playbooks; nothing hardcoded to
   SoCLaaS/Hermes/OneDrive beyond defaults.
3. `blueprint-mode` — follow-own mode reproduces a detected installation from its
   blueprint.
4. `end-to-end-run` — a wizard-driven run produces `.env`, built MCP, installed skills,
   wired host config, scaffolded vault, registered crons.
5. `healthcheck-passes` — after a wizard-driven `local`-backend run, `healthcheck.sh`
   exits 0.
6. `docs-updated` — README + SETUP.md point to the wizard as the one-command path.

## 9. Verification gate (owner-amended, 2026-12-18)

The pass verification gate is **agent-run**: spin up a **new agent instance** in its own
fresh worktree, hand it this skill, and have it set up the second brain end to end from a
supplied blueprint whose **model provider is a different SoCLaaS instance** (a different
SoCLaaS model than the coordinator's, e.g. `qwen3.8:27b` instead of
`deepseek-v4.1-flash`). The run must be fully isolated so it cannot touch production:

- storage provider `local`, vault in a temp dir;
- agent host Hermes with `HERMES_HOME` pointed at a fresh temp home (never
  `~/.hermes`);
- model provider SoCLaaS with the different instance wired into the isolated host
  config.

**As long as the setup is okay — wizard completes, `healthcheck.sh` exits 0 in the
isolated environment, the MCP wiring registers 8 vault tools — the verification gate
passes.** That outcome is the evidence recorded in the self-improve loop.
