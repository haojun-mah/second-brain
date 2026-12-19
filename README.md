# Second Brain

![License](https://img.shields.io/github/license/haojun-mah/second-brain?style=flat) ![Last commit](https://img.shields.io/github/last-commit/haojun-mah/second-brain?style=flat)

**A self-hosted knowledge vault that AI agents keep up to date for you.**

You drop a file into a folder. An agent reads it, pulls out the meaning, writes a cited wiki
page, and links that page into a graph you can browse. The vault itself is plain Markdown in
your own OneDrive, a GitHub repo, or a local folder, so no app holds your notes hostage.
This is for people who collect sources faster than they can file them, and who want the
filing done by something that runs on a schedule.

## Quick start

**One-command setup (wizard).** Install the slash command once — `./scripts/bootstrap.sh`
does it for you — then start your agent in this repo and run

```
/setup-second-brain
```

Bootstrap copies `prompts/setup-second-brain.md` to `~/.pi/agent/prompts/`, which is what
makes the command appear in the `/` menu. If you cloned before adding that step, copy the
file yourself and run `/reload` in a running Pi session (or start a new session).

The wizard asks one stage at a time (storage, model provider, agent host, OCR,
credentials, vault location), shows a plan, then wires everything and verifies it with
`healthcheck.sh`. It works with any SoCLaaS-compatible endpoint, OpenAI/Anthropic/Ollama,
OneDrive, GitHub, or a local vault. You can also hand it a saved
`.setup-wizard/blueprint.json` to reproduce a setup unattended. Prefer doing it by hand?
The steps below are the manual path, and [docs/SETUP.md](docs/SETUP.md) walks through it.

Manual path:

```bash
git clone https://github.com/haojun-mah/second-brain.git && cd second-brain
cp .env.example .env && $EDITOR .env          # pick a backend and fill in its credentials
./scripts/bootstrap.sh                        # deps, MCP build, skills, /setup-second-brain, vault scaffold
./scripts/healthcheck.sh                      # backend reachable, vault layout, MCP build
```

`healthcheck.sh` exits 0 when the backend answers, the vault has the expected folders, and the
MCP server is built. Then start your agent and ask *"what's in my inbox?"*.

Needs Node 18 or newer. The Python helper scripts want 3.10 or newer, though bootstrap only
warns if yours is older. The fiddly part is credentials: the
**[setup guide](docs/SETUP.md)** walks through each backend, and
**[CREDENTIALS.md](docs/CREDENTIALS.md)** covers where each token comes from.

## How it works

```mermaid
flowchart LR
    subgraph You
        A[Drop a note<br/>PDF · URL · screenshot<br/>voice memo · typed text]
    end

    subgraph OneDrive["Your OneDrive"]
        B[sources/_inbox/]
        C[sources/&lt;type&gt;/]
        D[wiki/<br/>concepts · people · projects<br/>questions · syntheses · articles]
        E[.meta/<br/>processed · delta token · lint state]
    end

    subgraph Agents["Hermes Agents"]
        F[Ingester<br/>every 30 min]
        G[Linter<br/>weekly]
        Q[Query<br/>on demand]
        O[Orchestrator]
    end

    H[Web dashboard<br/>read-only view + graph]

    A --> B
    B --> F
    F -->|reads, classifies, verifies| C
    F -->|writes pages + citations| D
    F -->|bookkeeping| E
    G -->|audits + conservative repair| D
    E -.-> G
    O --> Q
    Q -->|reads only| D
    D --> H
```

The diagram shows the default OneDrive arrangement. With the `github` or `local` backend the
storage box changes and every arrow around it stays the same. The dashboard reads `wiki/` and
the images under `sources/assets/`, never `.meta/`, which is agent bookkeeping. For the data
flow in detail, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

| Component | What it is | Where it runs |
|---|---|---|
| **Vault** | A folder of Markdown, opened in Obsidian | OneDrive, a GitHub repo, or a local folder |
| **`mcp-vault`** | TypeScript MCP server exposing 8 vault tools over stdio | Your machine |
| **4 Hermes skills** | Orchestrator, query, ingester, linter | `~/.hermes/skills/` |
| **Web dashboard** | Static site built from the vault, behind a password gate | Your machine or a VPS |
| **Cron jobs** | Run the ingester and the linter on a schedule | Hermes cron |

The agents never touch storage directly. Every read and write goes through the MCP server,
which talks to one backend. Change that one `VAULT_BACKEND` value and the agents above it are
the same agents.

## Why this exists

Note apps store what you wrote. They do not think about it. This system does the thinking part:

- **Ingestion is automatic.** A file lands in `sources/_inbox/` and within half an hour it has
  been classified, summarised, cited, and linked into the graph.
- **Every claim is traceable.** Wiki pages carry a `sources:` array in their frontmatter, and a
  page without a citation is a lint error. You can walk a sentence back to the file it came
  from.
- **Your writing survives.** The ten rules below bind the agents: code is reproduced character
  for character in its original language, screenshots are never dropped, and nothing is deleted
  because superseded pages are marked stale instead.
- **It audits itself.** The linter runs weekly, finds orphan pages, broken links, schema
  violations and missing citations, fixes the ones with an obvious answer, and files the rest as
  questions for you.
- **It is just Markdown.** Open the vault in Obsidian, grep it, back it up with rsync, or read
  it with `cat`. The agents sit on top; they do not wrap your data in a database.

## Pick your backend

The vault is the content. The store underneath it is swappable: set `VAULT_BACKEND` and go.

| Backend | Store | Best for | Credentials |
|---|---|---|---|
| **`onedrive`** (default) | OneDrive via Microsoft Graph | Obsidian on phone and desktop, editing in Office apps | `MS_CLIENT_ID`, `MS_TENANT_ID`, `MS_REFRESH_TOKEN` |
| **`github`** | A GitHub repo | Versioned history of every note, PR review, no Azure account | `GITHUB_TOKEN`, `GITHUB_VAULT_REPO`, optional `GITHUB_VAULT_BRANCH` (default `main`) |
| **`local`** | A folder on this machine | Trying it out, offline use, CI | `VAULT_LOCAL_PATH` |

All three expose the same eight tools to the same four agents, and all three honour the same
`AGENTS.md` contract. Directory layout, frontmatter schema and the ten rules belong to the
vault, not the store. Switching backends is an `.env` change plus a file move, with no agent
instruction edits.

Change detection differs per store: Graph delta links for OneDrive, the branch commit SHA for
GitHub, a modification-time cursor for local. The
[architecture doc](docs/ARCHITECTURE.md#the-storage-layer--pluggable-backends) has the backend
diagram and the token handling for each one.

## The agents

Four skills, each with one job.

**Orchestrator** (`second-brain-hj`) is the front door. It answers simple messages itself,
delegates the rest, and owns the flows that do not fit a specialist: re-categorising a source,
splitting an overgrown page, recovering a page that vanished from the index.

**Query** (`second-brain-query`) answers questions about your notes with citations. It is
read-only on `wiki/`; its only write path is `sources/_inbox/`, which is the capture route. It
searches the wiki first and falls back to raw sources when the wiki is thin.

**Ingester** (`second-brain-ingester`) is the workhorse. Every 30 minutes it polls
`sources/_inbox/`, classifies each file, OCRs screenshots, fetches and summarises URLs, writes
wiki pages, updates the index, appends to the log, moves the source into its permanent bucket,
and records the run in `.meta/processed.json`.

**Linter** (`second-brain-linter`) audits weekly and runs ten checks: orphan pages, broken
wikilinks, missing or malformed frontmatter, uncited content, stale pages, overlong pages,
potential contradictions, potential duplicates, under-connected pages, and image embeds that
went missing. It fixes only what is unambiguous and files the rest as questions in
`wiki/questions/`.

The eight vault tools are `read_note`, `write_note`, `append_note`, `list_directory`,
`move_file`, `delete_note`, `search_vault` and `get_changes`. Skills call them as
`mcp_vault_<tool>`. `write_note` takes an optional ETag so a concurrent edit fails loudly
instead of being overwritten.

**OCR runs locally by default.** With `SECOND_BRAIN_OCR_BACKEND=local`, RapidOCR reads the
image on your own CPU and makes no network call. The opt-in remote backend
(`SECOND_BRAIN_OCR_BACKEND=soclaas`) sends the image to SoCLaaS with your own token, so the
no-network guarantee covers the local backend only. Venv setup for both is in
[the OCR notes](docs/SETUP.md#optional-ocr-support).

## The vault contract

One file holds the system together: `AGENTS.md` at the vault root. Every agent reads it at the
start of every session. It defines the directory layout, the frontmatter schema, the naming
conventions, and the ten rules.

The rules exist because an agent will rewrite your prose to make it tidier if you let it.
These forbid that:

| # | Rule |
|---|---|
| 1 | You only ever drop files into `sources/`. You never hand-edit `wiki/` or `.meta/`. |
| 2 | Agents only write to `wiki/` and `.meta/`. They never modify source file contents. |
| 3 | Every wiki claim cites at least one source file in its frontmatter. |
| 4 | Agents never delete wiki pages. They mark them `stale: true` instead. |
| 5 | Every change to `wiki/` is recorded in the append-only `wiki/log.md`. |
| 6 | No hallucinating source content. An unreadable source stops the run and is reported. |
| 7 | `processed.json` only records fully completed work, so a crash retries the file. |
| 8 | Screenshot embeds are never dropped from the final page. |
| 9 | Code is immutable, including its fence language. Never reformat, never translate. |
| 10 | Preserve the writer's voice. Never delete a point. Be additive. |

Full text in [`vault-template/AGENTS.md`](vault-template/AGENTS.md).

## Web dashboard

An optional read-only window into the vault: note browser, search over titles, tags and
descriptions, a force-directed graph, a 3D galaxy view, and spaced-repetition review (SM-2)
for a flashcard deck you supply as `cards.json`. Sync is incremental: files whose ETag has not
changed are skipped, so a rebuild transfers only what moved.

```bash
cd webpage && npm install
npm run sync          # pull the vault into sync/cache
npm run build         # bundle dist/
python3 sync/make_auth.py 'your-password'   # writes auth.json
python3 server/serve.py                     # http://127.0.0.1:8741
```

The gate is one password, checked when you post to `/login`, plus a session cookie derived
from that password and the secret in `auth.json`. With no `auth.json` the site serves open, so
create one. There is no rate limiting, no account system and no hardening for the open
internet, so keep it on localhost or put it behind a reverse proxy. Sync reads OneDrive only
today, and hides `wiki/log.md` and `wiki/questions/` so agent chatter stays out of the view.
See [webpage/README.md](webpage/README.md) for the cron line and the layout.

## Design decisions worth knowing

**Why OneDrive at all, when a local folder is simpler?** The vault has to be reachable from
wherever the agent runs, and it has to survive the laptop that holds it. OneDrive gives both,
plus a native Obsidian client on every platform. The MCP layer means the rest of the system
never learns which store is underneath.

**Why is the ingester's order so rigid?** Half of its steps are gates against silent data loss.
The paper-trail copy is written and byte-checked before any wiki work starts. Image embeds are
verified after the page is written, not assumed present. `processed.json` is written last, so a
crashed run retries the file rather than dropping it. Each rule came from a real bug.

**Why every thirty minutes instead of real time?** Batching keeps token spend sane, and a
backlog costs one model call per file rather than one per file drop.

## What this is not

- Not a note-taking app. There is no editor. You write in Obsidian or any editor you like.
- Not a hosted service. The only outbound calls are to your storage backend and the model
  endpoint you configure, plus SoCLaaS if you turn on the remote OCR backend.
- Not multi-user. The dashboard gate is one password for one person.
- Not a semantic search engine. Dashboard search matches titles, tags and descriptions, and
  an agent does the fuzzy part by reading pages.

## Repository layout

```
second-brain/
├── README.md                  ← you are here
├── LICENSE                    ← MIT
├── CONTRIBUTING.md
├── .env.example               ← every env var, documented
│
├── docs/
│   ├── SETUP.md               ← step-by-step install (start here)
│   ├── ARCHITECTURE.md        ← agents, data flow, discipline rules
│   └── CREDENTIALS.md         ← how to get each credential, plus security notes
│
├── mcp-vault/                 ← TypeScript MCP server (one storage backend → eight tools)
│   ├── src/
│   │   ├── tools/             ← files · search · delta
│   │   └── backends/          ← onedrive · github · local
│   └── package.json
│
├── skills/                    ← the four Hermes skills + the setup wizard
│   ├── second-brain-hj/       ← orchestrator
│   ├── second-brain-query/
│   ├── second-brain-ingester/
│   ├── second-brain-linter/
│   └── second-brain-setup/    ← /setup-second-brain wizard (playbooks + blueprint/wiring scripts)
│
├── vault-template/            ← empty vault scaffold plus the AGENTS.md contract
│   ├── AGENTS.md
│   ├── sources/…
│   ├── wiki/…
│   └── .meta/
│
├── webpage/                   ← optional read-only dashboard
│   ├── sync/                  ← pull the vault, build the static site, mint auth.json
│   ├── server/                ← password-gated static server
│   └── public/                ← graph, review UI, styles
│
├── prompts/                   ← Pi prompt templates (installed by bootstrap)
│   └── setup-second-brain.md  ← becomes the /setup-second-brain slash command
│
├── scripts/
│   ├── bootstrap.sh           ← one-command first-run setup
│   ├── healthcheck.sh         ← verify backend, layout, build
│   ├── init_vault.py          ← scaffold a vault, locally or into OneDrive
│   ├── get_refresh_token.py   ← device-code flow to capture MS_REFRESH_TOKEN
│   └── vault_ocr.py           ← OCR an image from the vault
│                                (local RapidOCR by default, SoCLaaS opt-in)
│
└── tests/
    ├── test_setup_wizard.py
    └── test_vault_ocr_backend.py
```

## Prerequisites

| Requirement | Why | Notes |
|---|---|---|
| **Node.js 18 or newer** | Runs the MCP server and the dashboard build | `node --version`; bootstrap fails below 18 |
| **Python 3.10 or newer** | Helper scripts, OCR, the dashboard server | Recommended; bootstrap warns if older |
| **Git** | Cloning, and the `github` backend | Bootstrap fails without it |
| **Hermes Agent** | Hosts the agents, skills and cron jobs | [Install guide](https://hermesagent.com/docs) |
| **A model for Hermes** | The agents need a model to reason with | Configured in your Hermes install, not in this repo |
| **Obsidian** (recommended) | Opens the vault and renders wikilinks and image embeds | The vault is plain Markdown, so any editor works |
| **OneDrive and a free Azure app registration** | Only for the `onedrive` backend | About ten minutes, once |

The `github` and `local` backends need no Azure account. See
[docs/SETUP.md](docs/SETUP.md) for the per-backend checklist.

## Contributing

Bug reports, new skills, and fixes to the ingester's classification logic are welcome. See
[CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT. See [LICENSE](LICENSE).
