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
            self.assertIn('GITHUB_TOKEN' if False else 'VAULT_BACKEND: "local"', cfg1)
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


class CronTests(unittest.TestCase):
    def test_cron_next_stdlib(self):
        nxt = wire_mod.cron_next("*/30 * * * *")
        self.assertIsNotNone(nxt)
        self.assertTrue(nxt.endswith("+00:00") or "+" in nxt or "-" in nxt)
        self.assertIsNotNone(wire_mod.cron_next("7,37 * * * *"))
        self.assertIsNotNone(wire_mod.cron_next("23 19 * * 6"))
        self.assertIsNone(wire_mod.cron_next("not a cron"))


if __name__ == "__main__":
    unittest.main()
