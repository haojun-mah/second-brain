---
description: Second Brain setup wizard — staged installation of storage, model provider, agent host, OCR, vault and cron
argument-hint: "[blueprint.json]"
---
Run the Second Brain setup wizard.

1. Locate the second-brain repo — the directory that contains
   `skills/second-brain-setup/SKILL.md`. Check, in order: the current working
   directory, its git repository root, `~/secondbrain-public`, `~/second-brain`,
   `~/code/second-brain`, and the directory of the argument path when one was given.
   If none of them has the wizard, ask the owner where the repo is cloned before
   doing anything else.
2. Read `<repo>/skills/second-brain-setup/SKILL.md` and follow it as the wizard
   protocol. Every path it references is relative to that repo root.
3. Choose the entry point:
   - The argument is a path to an existing `.json` file: **entry point B** — execute
     from that blueprint (validate it, copy it to `.setup-wizard/blueprint.json`, run
     stages 8–11).
   - No argument (or a directory path): **entry point A** — interactive, starting at
     stage 0 Detect.

Argument (optional blueprint path): $ARGUMENTS
