# Storage playbook — OneDrive (Microsoft Graph)

Provider key: `onedrive` · `.env`: `VAULT_BACKEND=onedrive` · Playbook for
`references/providers/storage-onedrive.md`. Full Azure walk-through lives in
[docs/SETUP.md](../../../../docs/SETUP.md) (Track A) and
[docs/CREDENTIALS.md](../../../../docs/CREDENTIALS.md).

## Collect

Ask in plain text, one at a time:

1. **Do you already have an Azure app registration?** If yes, ask for its Application
   (client) ID and Directory (tenant) ID. If no, walk the steps:
   - Azure Portal → **Microsoft Entra ID** → **App registrations** → **New registration**;
     name it `second-brain`; supported account types *Accounts in any organizational
     directory and personal Microsoft accounts*; **Register**.
   - **Authentication** → **Add a platform** → **Mobile and desktop applications** →
     tick *Allow public client flows* (needed for device code) → **Configure**.
   - **API permissions** → **Add a permission** → **Microsoft Graph** → **Delegated
     permissions** → `Files.ReadWrite`, `offline_access`, `User.Read` → **Add
     permissions**.
   - Copy the **Application (client) ID** from Overview.
   - Tenant: ask "personal account use `common`? (recommended)" → `common` / `consumers`
     / `organizations` / a specific tenant ID.
2. **Refresh token**: the wizard runs the device-code helper itself:
   `python3 scripts/get_refresh_token.py` (reads `MS_CLIENT_ID` / `MS_TENANT_ID` from
   `.env` or the environment). Tell the owner to open the printed
   `https://microsoft.com/devicelogin` URL, enter the code, sign in, accept the consent
   screen. Collect and hold the printed `MS_REFRESH_TOKEN=...` for the stage-9 env write;
   never echo it back.
3. **Vault folder**: "What folder at the root of your OneDrive holds the vault?
   (recommended: `Obsidian`)" → `storage.vault_root`.

Exact config keys: `MS_CLIENT_ID`, `MS_TENANT_ID`, `MS_REFRESH_TOKEN`, `VAULT_ROOT`.

## Write

### 1. `$REPO_DIR/.env` (chmod 600) — merge, never clobber unrelated lines

```bash
VAULT_BACKEND=onedrive
VAULT_ROOT=Obsidian
MS_CLIENT_ID=<application client id>
MS_TENANT_ID=common
MS_REFRESH_TOKEN=<from get_refresh_token.py>
```

If the vault is also reachable locally (a synced OneDrive folder on this machine), set
`SECOND_BRAIN_VAULT=<abs path to the vault folder>` so helper scripts that need real
bytes can find it.

### 2. `$HERMES_HOME/.env` (chmod 600) — the env names config.yaml references

```bash
MS_CLIENT_ID=<same value>
MS_TENANT_ID=<same value>
MS_REFRESH_TOKEN=<same value>
```

(Values are duplicated from `.env` because Hermes expands `${VAR}` from its own
environment — see docs/SETUP.md "About the env block".)

### 3. `$HERMES_HOME/config.yaml` → `mcp_servers.vault` (written by `wire_hermes.py apply`)

```yaml
mcp_servers:
  vault:
    command: node
    args:
      - <abs path to repo>/mcp-vault/dist/index.js
    env:
      VAULT_BACKEND: "onedrive"
      VAULT_ROOT: "Obsidian"
      MS_CLIENT_ID: "${MS_CLIENT_ID}"
      MS_TENANT_ID: "${MS_TENANT_ID}"
      MS_REFRESH_TOKEN: "${MS_REFRESH_TOKEN}"
    timeout: 60
```

`wire_hermes.py` generates exactly this block from the blueprint and merges it into any
existing `mcp_servers:` (preserving other servers such as `onedrive`).

### 4. Vault scaffold

- Local OneDrive folder: `python3 scripts/init_vault.py --local "<local vault path>"` (or
  `./scripts/bootstrap.sh --yes --vault-dir="<local vault path>"`).
- No local sync (store only): `python3 scripts/init_vault.py --upload` (walks
  `vault-template/` and creates every folder/file through Graph; Graph can't create empty
  folders so it writes a `.gitkeep` into each).

### 5. Blueprint fields

`storage.provider = "onedrive"`, `storage.vault_root = "Obsidian"`,
`storage.creds.env_keys = ["MS_CLIENT_ID", "MS_TENANT_ID", "MS_REFRESH_TOKEN"]`,
`vault.path` = local folder or `"unknown"` for store-only, `vault.scaffolded` = whether
it already has `AGENTS.md`/`wiki/`/`sources/`.

### 6. Apply

`python3 skills/second-brain-setup/scripts/wire_hermes.py apply "$REPO_DIR/.setup-wizard/blueprint.json" --hermes-home "$HERMES_HOME"`

## Verify

1. `./scripts/healthcheck.sh --vault-dir="<local vault path>"` (or `./scripts/healthcheck.sh`
   for store-only — the backend check exchanges the refresh token for an access token,
   resolves the vault root folder and lists its top-level directories) → exit 0.
2. `hermes mcp list` (with `HERMES_HOME` set) → the `vault` server shows **8 tools**.
3. If `hermes` is not on PATH: `node mcp-vault/dist/index.js` prints
   `[onedrive] MCP server started with 8 tools: ...` then waits — Ctrl+C.
4. Failure table (docs/SETUP.md): `AADSTS7000218` → public client flows not enabled;
   `AADSTS65001` → consent not granted; `invalid_grant` / `Token refresh failed (400)` →
   refresh token expired/revoked, re-run `scripts/get_refresh_token.py`.
