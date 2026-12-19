#!/usr/bin/env python3
"""Tests for the second-brain setup wizard scripts (blueprint.py, wire_hermes.py).

Run with: python3 tests/test_setup_wizard.py
Python 3.10+; standard library only. Never touches ~/.hermes or any real config.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "skills" / "second-brain-setup" / "scripts"
BLUEPRINT_PY = SCRIPTS / "blueprint.py"
WIRE_PY = SCRIPTS / "wire_hermes.py"
FAKE_SK = "sk" + "-test-token-0123456789abcdef"
FAKE_GH = "ghp" + "_testtoken0123456789abcdef"
FAKE_RT = "rt" + "-test-token-xyz"
FAKE_CLIENT = "cid" + "-test-client"
FAKE_TENANT = "tid" + "-test-tenant"
EXAMPLE = REPO / "skills" / "second-brain-setup" / "references" / "blueprint.example.json"

sys.path.insert(0, str(SCRIPTS))
import blueprint as bp_mod  # noqa: E402
import wire_hermes as wire_mod  # noqa: E402


def run(script: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = dict(os.environ)
    if env:
        full_env.update(env)
    return subprocess.run([sys.executable, str(script), *args],
                          capture_output=True, text=True, env=full_env)


def make_blueprint(tmp: Path, **overrides) -> dict:
    bp = json.loads(EXAMPLE.read_text())
    bp["agenthost"]["home"] = str(tmp / "hermes")
    bp["agenthost"]["skills_dir"] = str(tmp / "hermes" / "skills")
    bp["vault"]["path"] = str(tmp / "vault")
    bp["ocr"]["venv"] = str(tmp / "ocrvenv")
    bp["storage"]["settings"]["vault_local_path"] = str(tmp / "vault")
    for key, value in overrides.items():
        bp[key] = value
    return bp


class BlueprintValidateTests(unittest.TestCase):
    def test_example_is_valid(self):
        r = run(BLUEPRINT_PY, "validate", str(EXAMPLE))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("OK: valid blueprint v1", r.stdout)

    def test_missing_key_is_an_error(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            del bp["storage"]
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(BLUEPRINT_PY, "validate", str(p))
            self.assertEqual(r.returncode, 1)
            self.assertIn("missing required key: storage", r.stderr)

    def test_secret_key_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            bp["model"]["api_key"] = FAKE_SK
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(BLUEPRINT_PY, "validate", str(p))
            self.assertEqual(r.returncode, 1)
            self.assertIn("secret-bearing key not allowed", r.stderr)

    def test_secret_looking_value_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            bp["storage"]["settings"]["vault_local_path"] = FAKE_GH
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(BLUEPRINT_PY, "validate", str(p))
            self.assertEqual(r.returncode, 1)
            self.assertIn("secret-looking value not allowed", r.stderr)

    def test_unknown_marker_is_a_warning_not_an_error(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            bp["cron"]["linter"] = "unknown"
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(BLUEPRINT_PY, "validate", str(p))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("unknown", r.stdout)

    def test_local_storage_warns_when_vault_root_does_not_match_flat_layout(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            bp["storage"]["vault_root"] = "SecondBrainVault"
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(BLUEPRINT_PY, "validate", str(p))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("vault_root='SecondBrainVault'", r.stdout)
            self.assertIn('set storage.vault_root to ""', r.stdout)
            # wire_hermes plan surfaces the same warning and still fails loudly if used
            r2 = run(WIRE_PY, "plan", str(p), "--hermes-home", str(tmp / "hermes"),
                     "--repo", str(REPO))
            self.assertEqual(r2.returncode, 0, r2.stderr)
            plan = json.loads(r2.stdout)
            self.assertTrue(any("SecondBrainVault" in w for w in plan["warnings"]))

    def test_inline_api_key_and_bad_cron_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            bp["model"]["api_key_env"] = "inline:" + FAKE_SK
            bp["cron"]["ingester"] = "every 30 min"
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(BLUEPRINT_PY, "validate", str(p))
            self.assertEqual(r.returncode, 1)
            self.assertIn("model.api_key_env must be an env var NAME", r.stderr)
            self.assertIn("cron.ingester is not a valid cron expression", r.stderr)

    def test_github_from_existing_preserves_repo_and_branch(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            home = tmp / "hermes"
            home.mkdir()
            (home / "config.yaml").write_text(
                "model:\n  default: m1\n  provider: openai\n  base_url: https://api.openai.com/v1\n"
                "  api_key: \"${OPENAI_API_KEY}\"\n"
                "mcp_servers:\n  vault:\n    command: node\n    args: [\"/x/index.js\"]\n"
                "    env:\n      VAULT_BACKEND: github\n      VAULT_ROOT: \"\"\n"
                "      GITHUB_TOKEN: \"${GITHUB_TOKEN}\"\n"
                "      GITHUB_VAULT_REPO: me/vault\n      GITHUB_VAULT_BRANCH: dev\n")
            (home / ".env").write_text("GITHUB_TOKEN=" + FAKE_GH + "\n")
            env = {"HERMES_HOME": str(home)}
            r = run(BLUEPRINT_PY, "detect", "--hermes-home", str(home), "--repo", str(tmp), env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            det = json.loads(r.stdout)
            bp = bp_mod.blueprint_from_detection(det)
            self.assertEqual(bp["storage"]["settings"].get("repo"), "me/vault")
            self.assertEqual(bp["storage"]["settings"].get("branch"), "dev")
            self.assertEqual(bp["model"]["api_key_env"], "OPENAI_API_KEY")
            self.assertNotIn(FAKE_GH, json.dumps(bp))

    def test_bad_enum_is_an_error(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            bp["storage"]["provider"] = "dropbox"
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(BLUEPRINT_PY, "validate", str(p))
            self.assertEqual(r.returncode, 1)
            self.assertIn("storage.provider must be one of", r.stderr)


class BlueprintDetectTests(unittest.TestCase):
    def test_detect_runs_clean_without_hermes_home(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            home = tmp / "no-such-hermes-home"
            r = run(BLUEPRINT_PY, "detect", "--hermes-home", str(home), "--repo", str(tmp),
                    env={"HERMES_HOME": str(home)})
            self.assertEqual(r.returncode, 0, r.stderr)
            det = json.loads(r.stdout)
            self.assertEqual(det["version"], 1)
            self.assertFalse(det["agenthost"]["config_present"])
            self.assertIn("env_file", det)
            self.assertIn("available_model_providers", det)
            self.assertIn("vault_dirs", det)
            # never prints secrets: only key names and non-secret settings
            self.assertNotIn("sk-", r.stdout)

    def test_detect_and_from_existing_never_leak_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            home = tmp / "hermes"
            (home / "skills" / "second-brain-query").mkdir(parents=True)
            (home / "skills" / "second-brain-query" / "SKILL.md").write_text("x")
            (home / "config.yaml").write_text(
                "model:\n"
                "  default: qwen3.8:27b\n"
                "  provider: custom\n"
                "  base_url: https://soclaas-api.comp.nus.edu.sg/v1\n"
                f"  api_key: {FAKE_SK}\n"
                "mcp_servers:\n"
                "  vault:\n"
                "    command: node\n"
                "    args: [\"/repo/mcp-vault/dist/index.js\"]\n"
                "    env:\n"
                "      VAULT_BACKEND: onedrive\n"
                "      VAULT_ROOT: Obsidian\n"
                "      MS_CLIENT_ID: \"${MS_CLIENT_ID}\"\n"
                "      MS_TENANT_ID: \"${MS_TENANT_ID}\"\n"
                "      MS_REFRESH_TOKEN: \"${MS_REFRESH_TOKEN}\"\n")
            (home / ".env").write_text(
                f"MS_CLIENT_ID={FAKE_CLIENT}\n"
                f"MS_TENANT_ID={FAKE_TENANT}\n"
                f"MS_REFRESH_TOKEN={FAKE_RT}\n"
                f"SOCLAAS_API_KEY={FAKE_SK}\n")
            (home / "cron").mkdir()
            (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [
                {"id": "4881375784fe", "name": "Second Brain Ingester",
                 "skill": "second-brain-ingester",
                 "schedule": {"kind": "cron", "expr": "7,37 * * * *"}, "enabled": True,
                 "prompt": "x"}]}))

            env = {"HERMES_HOME": str(home)}
            r = run(BLUEPRINT_PY, "detect", "--hermes-home", str(home), "--repo", str(tmp), env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            det = json.loads(r.stdout)
            self.assertEqual(det["agenthost"]["mcp_servers"]["vault"]["env_settings"]["VAULT_BACKEND"],
                             "onedrive")
            self.assertEqual(det["agenthost"]["cron_jobs"][0]["schedule"], "7,37 * * * *")
            self.assertIn("soclaas", det["available_model_providers"])
            for blob in (r.stdout, r.stderr):
                self.assertNotIn(FAKE_SK, blob)
                self.assertNotIn(FAKE_RT, blob)
                self.assertNotIn(FAKE_CLIENT, blob)

            out = tmp / "bp.json"
            r2 = run(BLUEPRINT_PY, "from-existing", "--out", str(out),
                     "--hermes-home", str(home), "--repo", str(tmp), env=env)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            bp = json.loads(out.read_text())
            self.assertEqual(bp["mode"], "follow-own")
            self.assertEqual(bp["generated_from"], "detection")
            self.assertEqual(bp["storage"]["provider"], "onedrive")
            self.assertEqual(bp["storage"]["creds"]["env_keys"],
                             ["MS_CLIENT_ID", "MS_TENANT_ID", "MS_REFRESH_TOKEN"])
            self.assertEqual(bp["model"]["provider"], "soclaas")
            self.assertEqual(bp["model"]["default_model"], "qwen3.8:27b")
            self.assertEqual(bp["cron"]["ingester"], "7,37 * * * *")
            self.assertEqual(bp["cron"]["linter"], "unknown")
            text = out.read_text()
            for secret in (FAKE_SK, FAKE_RT, FAKE_CLIENT, FAKE_TENANT):
                self.assertNotIn(secret, text)
            r3 = run(BLUEPRINT_PY, "validate", str(out))
            self.assertEqual(r3.returncode, 0, r3.stderr)


class WireHermesTests(unittest.TestCase):
    def test_plan_prints_blocks_without_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(WIRE_PY, "plan", str(p), "--hermes-home", str(tmp / "hermes"),
                    "--repo", str(REPO))
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(r.stdout)
            block = plan["config"]["mcp_servers_block"]
            self.assertIn("mcp_servers:", block)
            self.assertIn("vault:", block)
            self.assertIn('VAULT_BACKEND: "local"', block)
            self.assertIn("model:", plan["config"]["model_block"])
            self.assertIn('provider: "custom"', plan["config"]["model_block"])
            self.assertIn('api_key: "${SOCLAAS_API_KEY}"', plan["config"]["model_block"])
            self.assertIn("SOCLAAS_API_KEY", plan["env"]["required_keys"])
            self.assertEqual([j["action"] for j in plan["cron"]["jobs"]], ["create", "create"])

    def test_apply_is_idempotent_and_preserves_unrelated_config(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            home = tmp / "hermes"
            home.mkdir()
            bp = make_blueprint(tmp)
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            (home / "config.yaml").write_text(
                "# kept comment\n"
                "terminal:\n  backend: local\n"
                "model:\n  default: old\n  provider: openai\n  extra_keepme: 1\n"
                "mcp_servers:\n  onedrive:\n    command: node\n"
                "custom_providers:\n  - name: other\n    base_url: \"https://other/v1\"\n")
            (home / "cron").mkdir()
            (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [
                {"id": "abc", "name": "unrelated", "skill": "other",
                 "schedule": {"kind": "cron", "expr": "0 1 * * *"}, "enabled": True,
                 "prompt": "x"}], "updated_at": "old"}))

            args = (str(p), "--hermes-home", str(home), "--repo", str(REPO))
            r1 = run(WIRE_PY, "apply", *args)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            a1 = json.loads(r1.stdout)
            self.assertEqual(a1["config"]["action"], "written")
            self.assertEqual([c["action"] for c in a1["cron"]], ["created", "created"])
            self.assertEqual([s["action"] for s in a1["skills"]], ["copied"] * 4)

            cfg1 = (home / "config.yaml").read_text()
            self.assertIn("# kept comment", cfg1)
            self.assertIn("extra_keepme: 1", cfg1)
            self.assertIn("onedrive:", cfg1)
            self.assertIn("name: other", cfg1)
            self.assertEqual(cfg1.count('name: "soclaas"'), 1)
            self.assertIn('VAULT_BACKEND: "local"', cfg1)
            self.assertNotIn(FAKE_SK, cfg1)

            jobs1 = (home / "cron" / "jobs.json").read_text()
            jobs = json.loads(jobs1)["jobs"]
            self.assertEqual([j["name"] for j in jobs],
                             ["unrelated", "second-brain-ingest", "second-brain-lint"])
            self.assertEqual([j["skill"] for j in jobs[1:]],
                             ["second-brain-ingester", "second-brain-linter"])
            self.assertEqual(jobs[1]["schedule"]["expr"], "*/30 * * * *")
            self.assertEqual(jobs[2]["schedule"]["expr"], "0 3 * * 0")

            r2 = run(WIRE_PY, "apply", *args)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            a2 = json.loads(r2.stdout)
            self.assertEqual(a2["config"]["action"], "skip-correct")
            self.assertEqual([c["action"] for c in a2["cron"]], ["skip-correct"] * 2)
            self.assertEqual([s["action"] for s in a2["skills"]], ["skip-correct"] * 4)
            self.assertEqual(cfg1, (home / "config.yaml").read_text())
            self.assertEqual(json.loads(jobs1)["jobs"], json.loads((home / "cron" / "jobs.json").read_text())["jobs"])

    def test_apply_truly_idempotent_even_against_existing_config(self):
        # Applying into a home that already has the exact desired config does not rewrite.
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            home = tmp / "hermes"
            bp = make_blueprint(tmp)
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            args = (str(p), "--hermes-home", str(home), "--repo", str(REPO))
            run(WIRE_PY, "apply", *args)
            r = run(WIRE_PY, "apply", *args)
            self.assertEqual(r.returncode, 0, r.stderr)
            a = json.loads(r.stdout)
            self.assertEqual(a["config"]["action"], "skip-correct")
            self.assertEqual([c["action"] for c in a["cron"]], ["skip-correct"] * 2)
            self.assertEqual([s["action"] for s in a["skills"]], ["skip-correct"] * 4)

    def test_github_blueprint_renders_github_env(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            bp["storage"] = {"provider": "github", "vault_root": "",
                             "creds": {"env_keys": ["GITHUB_TOKEN"]},
                             "settings": {"repo": "me/vault", "branch": "dev"}}
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(WIRE_PY, "plan", str(p), "--hermes-home", str(tmp / "hermes"),
                    "--repo", str(REPO))
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(r.stdout)
            block = plan["config"]["mcp_servers_block"]
            self.assertIn('VAULT_BACKEND: "github"', block)
            self.assertIn('GITHUB_TOKEN: "${GITHUB_TOKEN}"', block)
            self.assertIn('GITHUB_VAULT_REPO: "me/vault"', block)
            self.assertIn('GITHUB_VAULT_BRANCH: "dev"', block)
            self.assertEqual(plan["env"]["required_keys"], ["GITHUB_TOKEN", "SOCLAAS_API_KEY"])

    def test_onedrive_blueprint_renders_onedrive_env(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            bp["storage"] = {"provider": "onedrive", "vault_root": "Obsidian",
                             "creds": {"env_keys": ["MS_CLIENT_ID", "MS_TENANT_ID",
                                                    "MS_REFRESH_TOKEN"]}}
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(WIRE_PY, "plan", str(p), "--hermes-home", str(tmp / "hermes"),
                    "--repo", str(REPO))
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(r.stdout)
            block = plan["config"]["mcp_servers_block"]
            self.assertIn('VAULT_BACKEND: "onedrive"', block)
            self.assertIn('VAULT_ROOT: "Obsidian"', block)
            self.assertIn('MS_REFRESH_TOKEN: "${MS_REFRESH_TOKEN}"', block)

    def test_local_branch_emits_vault_root_matching_blueprint(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            bp["storage"]["vault_root"] = "Obsidian"
            bp["vault"]["path"] = str(tmp / "vault" / "Obsidian")
            entry = wire_mod.desired_vault_entry(bp, REPO)
            self.assertEqual(entry["env"]["VAULT_BACKEND"], "local")
            self.assertEqual(entry["env"]["VAULT_ROOT"], "Obsidian")
            self.assertEqual(entry["env"]["VAULT_LOCAL_PATH"], str(tmp / "vault"))

    def test_empty_local_vault_root_wires_empty_vault_root(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            self.assertEqual(bp["storage"]["vault_root"], "")
            entry = wire_mod.desired_vault_entry(bp, REPO)
            self.assertIn("VAULT_ROOT", entry["env"])
            self.assertEqual(entry["env"]["VAULT_ROOT"], "")
            # unknown also normalises to empty, never to the Obsidian default
            bp["storage"]["vault_root"] = "unknown"
            self.assertEqual(wire_mod.desired_vault_entry(bp, REPO)["env"]["VAULT_ROOT"], "")

    def test_flat_local_blueprint_resolves_to_vault_path_not_nested_obsidian(self):
        # Regression for the gate finding: config.ts must not default local VAULT_ROOT
        # to "Obsidian" and wire_hermes must write an explicit VAULT_ROOT so the server
        # root equals the real vault path (no /Obsidian suffix).
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            vault = tmp / "w4-vault"
            home = tmp / "hermes"
            bp = make_blueprint(tmp)
            bp["storage"]["vault_root"] = ""
            bp["storage"]["settings"]["vault_local_path"] = str(vault)
            bp["vault"]["path"] = str(vault)
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(WIRE_PY, "apply", str(p), "--hermes-home", str(home), "--repo", str(REPO))
            self.assertEqual(r.returncode, 0, r.stderr)
            cfg = (home / "config.yaml").read_text()
            self.assertIn('VAULT_ROOT: ""', cfg)
            # emulate mcp-vault config.ts + backends/local.ts resolution
            env_vars = {}
            in_env = False
            for line in cfg.splitlines():
                if line.strip() == "env:":
                    in_env = True
                    continue
                if in_env:
                    if not line.startswith("      "):
                        break
                    k, _, v = line.strip().partition(":")
                    env_vars[k] = v.strip().strip('"')
            self.assertEqual(env_vars["VAULT_BACKEND"], "local")
            # config.ts: kind === 'onedrive' ? env || 'Obsidian' : env('VAULT_ROOT')
            vr = env_vars.get("VAULT_ROOT") or ""
            base = env_vars["VAULT_LOCAL_PATH"]
            resolved = os.path.join(base, vr.strip("/")) if vr else base
            self.assertEqual(resolved, str(vault))
            self.assertFalse(resolved.endswith("/Obsidian"))
            # and the TS default for non-onedrive is empty string, not "Obsidian"
            ts = (REPO / "mcp-vault" / "src" / "config.ts").read_text()
            self.assertIn("kind === 'onedrive' ? env('VAULT_ROOT') || 'Obsidian' : env('VAULT_ROOT')", ts)

    def test_openai_and_anthropic_emit_api_key_env_reference(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            bp["model"] = {"provider": "openai", "base_url": "https://api.openai.com/v1",
                           "default_model": "gpt-4o", "api_key_env": "OPENAI_API_KEY"}
            m = wire_mod.desired_model(bp)
            self.assertEqual(m["provider"], "openai")
            self.assertEqual(m["api_key"], "${OPENAI_API_KEY}")
            bp["model"] = {"provider": "anthropic", "base_url": "https://api.anthropic.com",
                           "default_model": "claude-sonnet-4", "api_key_env": "ANTHROPIC_API_KEY"}
            m = wire_mod.desired_model(bp)
            self.assertEqual(m["provider"], "anthropic")
            self.assertEqual(m["api_key"], "${ANTHROPIC_API_KEY}")
            # keyless endpoint emits no api_key key
            bp["model"]["api_key_env"] = "none"
            self.assertNotIn("api_key", wire_mod.desired_model(bp))

    def test_merge_preserves_nested_extras_and_custom_provider_extras(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            cur = ("terminal:\n  backend: x\n"
                   "mcp_servers: {}\n"
                   "model:\n  default: old\n  provider: openai\n  extra_keepme: 1\n"
                   "custom_providers:\n"
                   "  - base_url: \"https://x/v1\"\n"
                   "    context_length: 32768\n"
                   "    name: \"soclaas\"\n"
                   "    extra: 1\n")
            entry = wire_mod.desired_vault_entry(bp, REPO)
            model = wire_mod.desired_model(bp)
            custom = wire_mod.desired_custom_provider(bp, REPO)
            new_text = cur
            new_text = wire_mod.merge_mcp_servers(new_text, entry)
            new_text = wire_mod.merge_model(new_text, model)
            new_text = wire_mod.merge_custom_providers(new_text, custom)
            self.assertEqual(wire_mod.verify_yaml(new_text), None)
            self.assertIn("extra_keepme: 1", new_text)
            self.assertIn("context_length: 32768", new_text)
            self.assertIn("extra: 1", new_text)
            self.assertIn('name: "soclaas"', new_text)
            self.assertIn('api_key: "${SOCLAAS_API_KEY}"', new_text)
            self.assertEqual(new_text.count('name: "soclaas"'), 1)
            self.assertNotIn("sk-", new_text)
            # idempotent: a second merge must not change anything
            again = wire_mod.merge_mcp_servers(new_text, entry)
            again = wire_mod.merge_model(again, model)
            again = wire_mod.merge_custom_providers(again, custom)
            self.assertEqual(again, new_text)

    def test_merge_zero_indent_and_four_space_indent_and_inline_flow(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            entry = wire_mod.desired_vault_entry(bp, REPO)
            custom = wire_mod.desired_custom_provider(bp, REPO)
            z = wire_mod.merge_custom_providers(
                "custom_providers:\n- name: other\n  base_url: \"https://o/v1\"\n", custom)
            self.assertEqual(wire_mod.verify_yaml(z), None)
            self.assertIn("name: other", z)
            self.assertEqual(z.count('name: "soclaas"'), 1)
            four = wire_mod.merge_mcp_servers("mcp_servers:\n    vault:\n        command: node\n", entry)
            self.assertEqual(wire_mod.verify_yaml(four), None)
            self.assertIn('VAULT_BACKEND: "local"', four)
            with self.assertRaises(wire_mod.WireError):
                wire_mod.merge_mcp_servers("mcp_servers: {vault: {command: node}}\n", entry)

    def test_paused_cron_job_is_reenabled_and_rescheduled(self):
        spec = None
        bp = {"cron": {"ingester": "*/30 * * * *", "linter": "0 3 * * 0"}}
        specs = wire_mod.desired_cron_jobs(bp)
        spec = specs[0]
        job = {"id": "j1", "name": "second-brain-ingest", "skill": "second-brain-ingester",
               "schedule": {"kind": "cron", "expr": "*/30 * * * *"}, "enabled": False,
               "state": "paused", "paused_at": "2026-01-01", "paused_reason": "x",
               "prompt": "p", "next_run_at": None}
        self.assertFalse(wire_mod._job_is_correct(job, spec))
        upd = wire_mod._update_job(job, spec)
        self.assertTrue(upd["enabled"])
        self.assertEqual(upd["state"], "scheduled")
        self.assertIsNone(upd["paused_at"])
        self.assertIsNone(upd["paused_reason"])
        self.assertIsNotNone(upd["next_run_at"])
        self.assertTrue(wire_mod._job_is_correct(upd, spec))

    def test_refuses_real_hermes_home_and_mismatched_home_and_escaping_skills_dir(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            # mismatch: --hermes-home different from blueprint agenthost.home
            r = run(WIRE_PY, "plan", str(p), "--hermes-home", str(tmp / "other"),
                    "--repo", str(REPO))
            self.assertEqual(r.returncode, 1)
            self.assertIn("does not match blueprint agenthost.home", r.stderr)
            # escaping skills_dir refused
            bp2 = make_blueprint(tmp)
            bp2["agenthost"]["skills_dir"] = str(tmp / "outside" / "skills")
            p2 = tmp / "bp2.json"
            p2.write_text(json.dumps(bp2))
            r2 = run(WIRE_PY, "apply", str(p2), "--hermes-home", str(tmp / "hermes"),
                     "--repo", str(REPO))
            self.assertEqual(r2.returncode, 1)
            self.assertIn("outside --hermes-home", r2.stderr)
            self.assertFalse((tmp / "outside").exists())
            # real ~/.hermes refused without opt-in (use plan + matching blueprint home)
            real_home = Path("~/.hermes").expanduser().resolve()
            bp3 = make_blueprint(tmp)
            bp3["agenthost"]["home"] = str(real_home)
            bp3["agenthost"]["skills_dir"] = str(real_home / "skills")
            p3 = tmp / "bp3.json"
            p3.write_text(json.dumps(bp3))
            env = {k: v for k, v in os.environ.items() if k != "SECOND_BRAIN_ALLOW_PRODUCTION_HOME"}
            r3 = subprocess.run([sys.executable, str(WIRE_PY), "plan", str(p3),
                                 "--hermes-home", str(real_home), "--repo", str(REPO)],
                                capture_output=True, text=True, env=env)
            self.assertEqual(r3.returncode, 1)
            self.assertIn("refusing to plan into the real ~/.hermes", r3.stderr)

    def test_invalid_blueprint_is_rejected_by_wire(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bp = make_blueprint(tmp)
            bp["model"]["api_key"] = FAKE_SK
            p = tmp / "bp.json"
            p.write_text(json.dumps(bp))
            r = run(WIRE_PY, "plan", str(p), "--hermes-home", str(tmp / "hermes"),
                    "--repo", str(REPO))
            self.assertEqual(r.returncode, 1)
            self.assertIn("error:", r.stderr)


class SetupFlagConsistencyTests(unittest.TestCase):
    def test_no_dest_flag_and_init_vault_uses_local(self):
        skill = (REPO / "skills" / "second-brain-setup" / "SKILL.md").read_text()
        stages = (REPO / "skills" / "second-brain-setup" / "references" / "stages.md").read_text()
        for doc in (skill, stages):
            self.assertNotIn("--dest", doc)
        self.assertIn("init_vault.py --local", skill)
        boot = (REPO / "scripts" / "bootstrap.sh").read_text()
        self.assertNotIn("--dest", boot)
        self.assertIn('init_vault.py" --local "$VAULT_DIR"', boot)
        self.assertIn("REQUIRED_DIRS checks were NOT run", boot)
        init = (REPO / "scripts" / "init_vault.py").read_text()
        self.assertIn("--local", init)
        # init_vault.py really accepts --local (help exits 0)
        r = subprocess.run([sys.executable, str(REPO / "scripts" / "init_vault.py"), "--help"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--local", r.stdout)
        self.assertNotIn("--dest", r.stdout)


class CronTests(unittest.TestCase):
    def test_cron_next_stdlib(self):
        nxt = wire_mod.cron_next("*/30 * * * *")
        self.assertIsNotNone(nxt)
        self.assertTrue(nxt.endswith("+00:00") or "+" in nxt or "-" in nxt)
        self.assertIsNotNone(wire_mod.cron_next("7,37 * * * *"))
        self.assertIsNotNone(wire_mod.cron_next("23 19 * * 6"))
        self.assertIsNone(wire_mod.cron_next("not a cron"))


class PromptTemplateTests(unittest.TestCase):
    """The /setup-second-brain slash command is a tracked Pi prompt template."""

    TEMPLATE = REPO / "prompts" / "setup-second-brain.md"

    def test_template_exists_with_frontmatter_and_body(self):
        self.assertTrue(self.TEMPLATE.is_file(), "prompts/setup-second-brain.md missing")
        text = self.TEMPLATE.read_text()
        self.assertTrue(text.startswith("---\n"), "template needs YAML frontmatter")
        head = text.split("---", 2)[1]
        self.assertIn("description:", head)
        self.assertIn("argument-hint:", head)
        self.assertIn("$ARGUMENTS", text)
        self.assertIn("skills/second-brain-setup/SKILL.md", text)
        self.assertIn("entry point B", text)

    def test_bootstrap_installs_the_template_and_mentions_reload(self):
        boot = (REPO / "scripts" / "bootstrap.sh").read_text()
        self.assertIn("PI_CODING_AGENT_DIR:-$HOME/.pi/agent", boot)
        self.assertIn('PROMPT_SRC="$REPO_DIR/prompts/setup-second-brain.md"', boot)
        self.assertIn('PROMPT_DST="$PI_PROMPTS_DIR/setup-second-brain.md"', boot)
        self.assertIn("/setup-second-brain", boot)
        self.assertIn("/reload", boot)
        # the install block must not be able to clobber a user file silently
        self.assertIn(".bak", boot)

    def test_healthcheck_and_docs_reference_the_command(self):
        hc = (REPO / "scripts" / "healthcheck.sh").read_text()
        self.assertIn("prompts/setup-second-brain.md", hc)
        self.assertIn("/setup-second-brain", hc)
        readme = (REPO / "README.md").read_text()
        self.assertIn("prompts/setup-second-brain.md", readme)
        self.assertIn("/reload", readme)
        setup = (REPO / "docs" / "SETUP.md").read_text()
        self.assertIn("prompts/setup-second-brain.md", setup)

    def _run_install_block(self, home: Path, agent_dir: Path) -> subprocess.CompletedProcess:
        boot = (REPO / "scripts" / "bootstrap.sh").read_text()
        start = boot.index("# ── 5b. install the /setup-second-brain prompt template")
        end = boot.index("# ── 6. build the dashboard")
        block = boot[start:end]
        script = (
            "set -uo pipefail\n"
            f"REPO_DIR={str(REPO)!r}\n"
            "FAILED=0\n"
            "ok() { echo OK \"$1\"; }\n"
            "warn() { echo WARN \"$1\"; }\n"
            "fail() { echo FAIL \"$1\"; FAILED=1; }\n"
            "info() { echo INFO \"$1\"; }\n"
            + block
            + "\nexit $FAILED\n"
        )
        return subprocess.run(
            ["bash", "-c", script],
            capture_output=True, text=True,
            env={**os.environ, "HOME": str(home), "PI_CODING_AGENT_DIR": str(agent_dir)},
        )

    def test_install_block_copies_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            agent = home / ".pi" / "agent"
            r1 = self._run_install_block(home, agent)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            dst = agent / "prompts" / "setup-second-brain.md"
            self.assertTrue(dst.is_file(), r1.stdout)
            self.assertEqual(dst.read_text(), self.TEMPLATE.read_text())
            r2 = self._run_install_block(home, agent)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertIn("already installed", r2.stdout)
            self.assertFalse((agent / "prompts" / "setup-second-brain.md.bak").exists())

    def test_install_block_preserves_a_differing_user_file_as_bak(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            agent = home / ".pi" / "agent"
            dst = agent / "prompts" / "setup-second-brain.md"
            dst.parent.mkdir(parents=True)
            dst.write_text("my own version\n")
            r = self._run_install_block(home, agent)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("differs", r.stdout)
            self.assertEqual((agent / "prompts" / "setup-second-brain.md.bak").read_text(),
                             "my own version\n")
            self.assertEqual(dst.read_text(), self.TEMPLATE.read_text())

    def test_installed_template_is_what_pi_registers(self):
        """The installed copy is byte-identical to the repo copy."""
        installed = Path(os.environ.get("PI_CODING_AGENT_DIR", Path.home() / ".pi" / "agent")) \
            / "prompts" / "setup-second-brain.md"
        if not installed.is_file():
            self.skipTest("template not installed in this environment")
        self.assertEqual(installed.read_text(), self.TEMPLATE.read_text())


if __name__ == "__main__":
    unittest.main()
