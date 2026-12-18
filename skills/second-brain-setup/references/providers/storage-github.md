# Storage playbook — GitHub

Provider key: `github` · `.env`: `VAULT_BACKEND=github` · Playbook for
`references/providers/storage-github.md`. Full walk-through:
[docs/SETUP.md](../../../../docs/SETUP.md) (Track B).

## Collect

Ask in plain text, one at a time:

1. **Vault repo** — "Which GitHub repository holds (or will hold) the vault?
   Format `owner/repo` (a private repo is fine and recommended)."
2. **Token** — "A personal access token with write access to that repo (fine-grained,
   Contents: read and write, scoped to this repo — or a classic token with `repo`
   scope)." Never echo it back. Instructions: GitHub → Settings → Developer settings →
   Personal access tokens.
3. **Branch** — "Which branch? (recommended: `main`)" → `GITHUB_VAULT_BRANCH`.
4. **Vault root inside the repo** — "Is the vault the repo root (recommended, leave
   `VAULT_ROOT` empty) or a subfolder like `Obsidian`?" → `storage.vault_root` = `""`
   for repo root.
5. Optional: an existing local clone path for browsing Obsidian → `vault.path`; otherwise
   the vault lives only in GitHub (`vault.path = "unknown"` is acceptable for store-only
   GitHub runs; `init_vault.py --local` needs a local clone).

Exact config keys: `GITHUB_TOKEN`, `GITHUB_VAULT_REPO`, `GITHUB_VAULT_BRANCH`,
`VAULT_ROOT` (empty = repo root).

## Write

### 1. `$REPO_DIR/.env` (chmod 600) — merge

```bash
VAULT_BACKEND=github
VAULT_ROOT=
GITHUB_TOKEN=<the PAT>
GITHUB_VAULT_REPO=<owner/repo>
GITHUB_VAULT_BRANCH=main
```

If a local clone exists: `SECOND_BRAIN_VAULT=<abs path to clone>`.

### 2. `$HERMES_HOME/.env` (chmod 600)

```bash
GITHUB_TOKEN=<the PAT>
```

### 3. `$HERMES_HOME/config.yaml` → `mcp_servers.vault` (written by `wire_hermes.py apply`)

```yaml
mcp_servers:
  vault:
    command: node
    args:
      - <abs path to repo>/mcp-vault/dist/index.js
    env:
      VAULT_BACKEND: "github"
      VAULT_ROOT: ""
      GITHUB_TOKEN: "${GITHUB_TOKEN}"
      GITHUB_VAULT_REPO: "<owner/repo>"
      GITHUB_VAULT_BRANCH: "main"
    timeout: 60
```

The repo/branch are literal values (not secrets); the token is the `${GITHUB_TOKEN}`
reference.

### 4. Vault scaffold

- With a local clone: `python3 scripts/init_vault.py --local "<clone path>"` (or
  `./scripts/bootstrap.sh --yes --vault-dir="<clone path>"`), then commit and push the
  scaffold (the owner pushes, or the existing git credentials do).
- Without a local clone: clone the repo, scaffold with `init_vault.py --local`, commit and
  push — or tell the owner to add the vault files from `vault-template/` to the repo.

### 5. Blueprint fields

`storage.provider = "github"`, `storage.vault_root = ""`,
`storage.creds.env_keys = ["GITHUB_TOKEN"]`,
`storage.settings = {"repo": "owner/repo", "branch": "main"}`,
`vault.path` = clone path or `"unknown"`, `vault.scaffolded`.

### 6. Apply

`python3 skills/second-brain-setup/scripts/wire_hermes.py apply "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"`

## Verify

1. `./scripts/healthcheck.sh` (add `--vault-dir="<clone>"` when scaffolding locally) →
   exit 0 (backend reachable: lists the repo tree with the PAT).
2. `hermes mcp list` → the `vault` server shows **8 tools**; or `node
   mcp-vault/dist/index.js` prints `[github] MCP server started with 8 tools`.
3. Common failures: `401 Bad credentials` → PAT wrong/expired; `404` on the repo → wrong
   `owner/repo` or token lacks access to the private repo; `403` on write → token is
   read-only (needs Contents: read and write).
