# Storage playbook — custom store (interview → playbook)

Provider key: `custom` (the `storage.provider` recorded in the blueprint stays the
owner's chosen key). Playbook for `references/providers/storage-custom.md`.

Use this when the owner's vault lives somewhere with no playbook (Dropbox, iCloud,
Syncthing folder, S3, a self-hosted WebDAV, ...).

## Collect — interview the owner

Ask in plain text, one at a time:

1. **What store is it?** Name and where it lives (a synced local folder? a remote API? a
   mounted path?).
2. **Is it reachable as a local folder on this machine?** If yes → the `local` backend
   works today: treat it as `local` with `VAULT_LOCAL_PATH` pointing at that folder
   (see `storage-local.md`) and record the real store name in the summary. Do not build a
   new backend for a folder a sync client already exposes.
3. **If it is only reachable through an API**: which operations does it need? The repo's
   vault interface is `VaultBackend` in `mcp-vault/src/backends/types.ts`:
   `kind`, `location`, `read`, `readFile`, `write`, `listDirectory`, `search`,
   `moveFile`, `getChanges` (and whatever else `types.ts` declares today). What are the
   base URL, auth scheme, and the env var **names** for its credentials?
4. **Wiring**: `VAULT_BACKEND=<key>` in `.env`; the credential env names go into
   `storage.creds.env_keys` and `$HERMES_HOME/.env`; `mcp_servers.vault.env` gets
   `VAULT_BACKEND: "<key>"` plus `"<VAR>": "${<VAR>}"` entries; any non-secret settings
   (root folder, base URL) go into `storage.vault_root` / `storage.settings` and the
   `config.yaml` env block as literals.

## Write

1. **Check the backend exists.** Look for `mcp-vault/src/backends/` implementing the
   interface and a registered case in `mcp-vault/src/backends/index.ts`. If it does not
   exist, state exactly what is required (implement `VaultBackend` in a new backend file,
   add its fields to `VaultConfig` + validation in `mcp-vault/src/config.ts`, add the
   `case` to the factory switch in `backends/index.ts`, rebuild `mcp-vault`) and either
   implement it in this run or record it as an explicit follow-up in the summary — never
   pretend the setup works.
2. **`.env`** — `VAULT_BACKEND=<key>`, the credential values (`,<VAR>=<value>`,
   chmod 600), and any literal settings keys the backend reads.
3. **`$HERMES_HOME/.env`** — the credential names the config references via `${VAR}`.
4. **`$HERMES_HOME/config.yaml` → `mcp_servers.vault`** — `wire_hermes.py` writes the env
   block from `storage.provider`, `storage.settings` and `storage.creds.env_keys`
   (`VAULT_BACKEND`, `VAULT_ROOT`, each env key as `"${NAME}"`). Verify the rendered
   block by running `wire_hermes.py plan` and reading it before applying.
5. **Write a new playbook** at
   `skills/second-brain-setup/references/providers/storage-<key>.md` (Collect / Write /
   Verify, same shape as this file) so the next run recognises this provider. Adding a
   provider = adding one playbook file.
6. **Vault scaffold** — `python3 scripts/init_vault.py --local "<local path>"` for a synced
   folder; for a pure API store use the backend's upload path if one exists, otherwise
   state that scaffolding must be done through the store's UI.
7. **Blueprint** — `storage.provider = "<key>"`, `storage.vault_root`,
   `storage.creds.env_keys`, `storage.settings` (non-secret only), `vault.path`,
   `vault.scaffolded`.
8. **Apply** — `wire_hermes.py apply <blueprint> --hermes-home "$HERMES_HOME"`.

## Verify

1. `./scripts/healthcheck.sh` → backend reachable, vault layout present, MCP built. (The
   healthcheck's backend check only knows the three built-in backends; for a new backend
   add it there or rely on step 2 and say so in the summary.)
2. `hermes mcp list` → the `vault` server shows **8 tools**; or `node
   mcp-vault/dist/index.js` starts and lists the tools for this backend.
3. A real read/write through the vault: list `sources/_inbox/` and write a scratch note
   via the MCP tool, then confirm the store shows it (and clean it up).
4. State anything left unimplemented as a clear follow-up in the summary.
