# Storage playbook — local folder

Provider key: `local` · `.env`: `VAULT_BACKEND=local` · Playbook for
`references/providers/storage-local.md`. Full walk-through:
[docs/SETUP.md](../../../../docs/SETUP.md) (Track C).

## Collect

Ask one question in plain text:

1. **Vault folder** — "Which folder on this machine should hold the vault?
   (recommended: `$HOME/SecondBrainVault` if no existing vault was detected; else reuse the
   detected vault path)." Accept an absolute path (expand `~`).

No credentials. Exact config keys: `VAULT_LOCAL_PATH`, optional `VAULT_ROOT` (leave
empty; or the subfolder inside `VAULT_LOCAL_PATH` if the vault is nested).

## Write

### 1. `$REPO_DIR/.env` (chmod 600) — merge

```bash
VAULT_BACKEND=local
VAULT_ROOT=
VAULT_LOCAL_PATH=<abs path to the vault>
SECOND_BRAIN_VAULT=<same abs path>
```

### 2. `$HERMES_HOME/.env` (chmod 600)

No secret needed — the block in `config.yaml` carries the path literally. (Optionally
mirror `VAULT_LOCAL_PATH` there so tools that read the host env see it.)

### 3. `$HERMES_HOME/config.yaml` → `mcp_servers.vault` (written by `wire_hermes.py apply`)

```yaml
mcp_servers:
  vault:
    command: node
    args:
      - <abs path to repo>/mcp-vault/dist/index.js
    env:
      VAULT_BACKEND: "local"
      VAULT_LOCAL_PATH: "<abs path to the vault>"
    timeout: 60
```

First render the existing `SECOND_BRAIN_VAULT`/`VAULT_LOCAL_PATH` convention; if the owner
keeps `VAULT_ROOT` non-empty for a nested vault, include
`VAULT_ROOT: "<subfolder>"` as well.

### 4. Vault scaffold

`python3 scripts/init_vault.py --dest "<vault path>"` — or let
`./scripts/bootstrap.sh --yes --vault-dir="<vault path>"` do it (it leaves a non-empty
vault untouched). New vault → `vault.scaffolded = true` after scaffolding; an existing
vault → already `true`.

### 5. Blueprint fields

`storage.provider = "local"`, `storage.vault_root = ""`,
`storage.creds.env_keys = ["VAULT_LOCAL_PATH"]`,
`storage.settings = {"vault_local_path": "<abs path>"}`, `vault.path = "<abs path>"`,
`vault.scaffolded`.

### 6. Apply

`python3 skills/second-brain-setup/scripts/wire_hermes.py apply "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"`

## Verify

1. `./scripts/healthcheck.sh --vault-dir="<vault path>"` → exit 0. For `local` the
   backend check confirms `VAULT_LOCAL_PATH` exists and is a directory, and the vault
   layout has `AGENTS.md`, `sources/`, `wiki/`, `.meta/`.
2. `hermes mcp list` → the `vault` server shows **8 tools**; or `node
   mcp-vault/dist/index.js` prints `[local] MCP server started with 8 tools`.
3. Manual test: drop a file into `<vault path>/sources/_inbox/` and run the ingester once
   (from Hermes or a manual agent run) — a wiki page appears under `wiki/`.
