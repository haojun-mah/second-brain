#!/usr/bin/env python3
"""blueprint.py — read, validate, detect and generate second-brain setup blueprints.

Commands:
    blueprint.py detect [--repo DIR] [--hermes-home DIR]
        Scan the machine and print a detection report as JSON. Never prints secret
        values: only env-key names and booleans saying whether a value is set.

    blueprint.py validate <file>
        Validate a blueprint v1 JSON file. Rejects secrets in the blueprint.

    blueprint.py from-existing --out <file> [--repo DIR] [--hermes-home DIR]
        Generate a blueprint from the detected existing installation. Anything that
        cannot be determined is written as the explicit string "unknown".

Python 3.10+, standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

VERSION = 1

# ---------------------------------------------------------------------------
# .env parsing (read-only; this script never writes secrets)
# ---------------------------------------------------------------------------


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file. Returns {} when missing."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, _, value = line.partition("=")
        key = key.strip()
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


NON_SECRET_VAULT_SETTINGS = {
    "VAULT_BACKEND", "VAULT_ROOT", "VAULT_LOCAL_PATH", "VAULT_DIR",
    "GITHUB_VAULT_REPO", "GITHUB_VAULT_BRANCH", "VAULT_REPO", "VAULT_BRANCH",
}


def _record_mcp_env(entry: dict, key: str, val: str) -> None:
    entry["env_keys"].append(key)
    refs = _env_ref_names(val)
    if refs:
        entry["env_refs"].append({"key": key, "ref": refs[0]})
        return
    entry["env_literal_keys"].append(key)
    # non-secret settings are echoed so follow-own mode can read existing wiring
    if key in NON_SECRET_VAULT_SETTINGS:
        entry["env_settings"][key] = val


def _is_placeholder(value: str) -> bool:
    return bool(re.search(r"your[-_]|placeholder|changeme|xxx", value, re.I))


def _is_set(value: str | None) -> bool:
    return bool(value) and not _is_placeholder(value or "")


# ---------------------------------------------------------------------------
# Detection (never emits secret values)
# ---------------------------------------------------------------------------

# Hermes config.yaml is parsed with a tiny indentation reader (no PyYAML
# dependency). It only needs to answer: which mcp_servers exist, which env
# vars they reference, what the model block says, which custom providers exist.

HERMES_ENV_KEYS = ("MS_CLIENT_ID", "MS_TENANT_ID", "MS_REFRESH_TOKEN",
                   "GITHUB_TOKEN", "GITHUB_VAULT_REPO", "GITHUB_VAULT_BRANCH",
                   "VAULT_BACKEND", "VAULT_ROOT", "VAULT_LOCAL_PATH")


def _read_hermes_env(hermes_home: Path) -> dict[str, str]:
    return parse_env_file(hermes_home / ".env")


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    return s


def _env_ref_names(value: str) -> list[str]:
    return re.findall(r"\$\{([^}]+)\}", value or "")


def _scalar(v: str) -> str:
    v = _unquote(v)
    if v in ("true", "false"):
        return v
    return v


def parse_hermes_config(hermes_home: Path) -> dict:
    """Best-effort structural scan of $HERMES_HOME/config.yaml.

    Uses a line scanner, not a full YAML parser: enough for the model block,
    custom_providers and mcp_servers. Never returns secret values.
    """
    cfg_path = hermes_home / "config.yaml"
    out = {
        "config_path": str(cfg_path),
        "config_present": cfg_path.is_file(),
        "model": {"provider": "unknown", "base_url": "unknown",
                  "default_model": "unknown", "api_key_env": "unknown"},
        "custom_providers": [],
        "mcp_servers": {},
    }
    if not cfg_path.is_file():
        return out
    try:
        lines = cfg_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out

    section = None          # top-level key name
    current_mcp = None
    in_mcp_env = False
    current_provider = None
    in_mcp_args = False
    mcp_base = None         # indentation of mcp_servers children (2 normally, 4 in some files)
    for raw in lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        text = raw.strip()
        if indent == 0 and not text.startswith("- "):
            section = text.split(":", 1)[0].strip()
            current_mcp = None
            current_provider = None
            in_mcp_env = in_mcp_args = False
            mcp_base = None
            continue
        if section == "model" and indent >= 2:
            key, _, val = text.partition(":")
            key, val = key.strip(), _unquote(val)
            if key == "provider":
                out["model"]["provider"] = val
            elif key == "base_url":
                out["model"]["base_url"] = val
            elif key == "default":
                out["model"]["default_model"] = val
            elif key in ("api_key", "api"):
                refs = _env_ref_names(val)
                if refs:
                    out["model"]["api_key_env"] = refs[0]
                elif val:
                    out["model"]["api_key_env"] = "inline:<literal>" if not _is_placeholder(val) else "unknown"
        elif section == "custom_providers":
            if text.startswith("- "):
                current_provider = {"name": "unknown", "base_url": "unknown",
                                    "model": "unknown", "api_key_env": None}
                out["custom_providers"].append(current_provider)
                text = text[2:].strip()
            if current_provider is not None:
                key, _, val = text.partition(":")
                key, val = key.strip(), _unquote(val)
                if key in ("name", "base_url", "model"):
                    current_provider[key] = val
                elif key in ("api_key", "key_env"):
                    refs = _env_ref_names(val)
                    if key == "key_env" and val:
                        current_provider["api_key_env"] = val
                    elif refs:
                        current_provider["api_key_env"] = refs[0]
                    elif val:
                        current_provider["api_key_env"] = "inline:<literal>"
        elif section == "mcp_servers" and indent >= 1:
            if mcp_base is None:
                mcp_base = indent
            if indent == mcp_base and text.endswith(":") and not text.startswith("- "):
                current_mcp = text[:-1].strip()
                out["mcp_servers"][current_mcp] = {
                    "command": None, "args": [], "env_keys": [], "env_refs": [],
                    "env_literal_keys": [], "env_settings": {}, "timeout": None,
                    "enabled": True,
                }
                in_mcp_env = in_mcp_args = False
            elif current_mcp is not None:
                if indent == mcp_base + 2 and not text.startswith("- "):
                    key, _, val = text.partition(":")
                    key, val = key.strip(), _unquote(val)
                    in_mcp_env = key == "env"
                    in_mcp_args = key == "args"
                    if key == "command":
                        out["mcp_servers"][current_mcp]["command"] = val
                    elif key == "args" and val.strip().startswith("["):
                        inner = val.strip().strip("[]")
                        out["mcp_servers"][current_mcp]["args"] = [
                            _unquote(p.strip()) for p in inner.split(",") if p.strip()]
                    elif key == "timeout":
                        out["mcp_servers"][current_mcp]["timeout"] = val
                    elif key == "enabled":
                        out["mcp_servers"][current_mcp]["enabled"] = val.lower() != "false"
                elif indent == mcp_base + 4 and in_mcp_args:
                    if text.startswith("- "):
                        out["mcp_servers"][current_mcp]["args"].append(_unquote(text[2:]))
                    # inline flow list: args: ["a", "b"] is handled two levels up
                elif indent == mcp_base + 4 and in_mcp_env:
                    key, _, val = text.partition(":")
                    key, val = key.strip(), _unquote(val)
                    _record_mcp_env(out["mcp_servers"][current_mcp], key, val)
    return out


def _candidate_skill_dirs(repo: Path, hermes_home: Path) -> list[Path]:
    return [hermes_home / "skills", hermes_home / "skills" / "second-brain"]


def _installed_skills(repo: Path, hermes_home: Path) -> list[dict]:
    """Find the four second-brain skills installed under the hermes home."""
    wanted = [p.name for p in (repo / "skills").glob("second-brain-*") if p.is_dir()]
    found: list[dict] = []
    seen: set[str] = set()
    for d in _candidate_skill_dirs(repo, hermes_home):
        if not d.is_dir():
            continue
        for name in wanted:
            for cand in (d / name, d / "second-brain" / name):
                if (cand / "SKILL.md").is_file() and str(cand) not in seen:
                    seen.add(str(cand))
                    found.append({"name": name, "path": str(cand)})
        # also catch skills placed directly in skills/
        for skill_md in sorted(d.glob("*/SKILL.md")):
            name = skill_md.parent.name
            if name in wanted and str(skill_md.parent) not in seen:
                seen.add(str(skill_md.parent))
                found.append({"name": name, "path": str(skill_md.parent)})
    return found


def _cron_jobs(hermes_home: Path) -> list[dict]:
    jobs_path = hermes_home / "cron" / "jobs.json"
    if not jobs_path.is_file():
        return []
    try:
        data = json.loads(jobs_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    jobs = data.get("jobs", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    result = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        result.append({
            "id": job.get("id"),
            "name": job.get("name"),
            "skill": job.get("skill") or (job.get("skills") or [None])[0],
            "schedule": (job.get("schedule") or {}).get("expr") or (job.get("schedule") or {}).get("display"),
            "enabled": job.get("enabled", True),
            "state": job.get("state"),
        })
    return result


def _candidate_vault_dirs(env: dict[str, str], hermes_home: Path) -> list[str]:
    """Existing vault directories we can find without guessing wildly."""
    cands: list[Path] = []
    v = env.get("VAULT_LOCAL_PATH")
    if v:
        cands.append(Path(os.path.expanduser(v)))
    # .env / SECOND_BRAIN_VAULT
    v2 = env.get("SECOND_BRAIN_VAULT")
    if v2:
        cands.append(Path(os.path.expanduser(v2)))
    cands.append(Path.home() / "SecondBrainVault")
    # OneDrive sync folders commonly seen on Linux/macOS
    for base in (Path.home() / "OneDrive", Path.home() / "OneDrive-Personal",
                 Path.home() / "Library" / "CloudStorage"):
        try:
            if base.is_dir():
                for child in sorted(base.iterdir()):
                    if child.is_dir():
                        cands.append(child / "Obsidian")
                        cands.append(child)
        except OSError:
            pass
    out: list[str] = []
    seen: set[str] = set()
    for c in cands:
        try:
            s = str(c)
            if s in seen:
                continue
            if c.is_dir() and ((c / "AGENTS.md").is_file() or (c / "wiki").is_dir() or (c / "sources").is_dir()):
                seen.add(s)
                out.append(s)
        except OSError:
            continue
    return out


def detect(repo: Path, hermes_home: Path) -> dict:
    """Scan the machine and return a JSON-serialisable detection report."""
    env_path = repo / ".env"
    env = parse_env_file(env_path)
    hermes = parse_hermes_config(hermes_home)
    hermes_env = _read_hermes_env(hermes_home)
    installed = _installed_skills(repo, hermes_home)
    vault_dirs = _candidate_vault_dirs(env, hermes_home)

    # non-secret .env values only (presence flags for everything else)
    env_keys = sorted(k for k in env if re.match(r"^[A-Z][A-Z0-9_]*$", k))
    safe_env = {
        "VAULT_BACKEND": env.get("VAULT_BACKEND", ""),
        "VAULT_ROOT": env.get("VAULT_ROOT", ""),
        "GITHUB_VAULT_REPO": env.get("GITHUB_VAULT_REPO", ""),
        "GITHUB_VAULT_BRANCH": env.get("GITHUB_VAULT_BRANCH", ""),
        "SECOND_BRAIN_OCR_BACKEND": env.get("SECOND_BRAIN_OCR_BACKEND", ""),
        "SECOND_BRAIN_OCR_VENV": env.get("SECOND_BRAIN_OCR_VENV", ""),
        "SECOND_BRAIN_OCR_MODEL": env.get("SECOND_BRAIN_OCR_MODEL", ""),
        "SOCLAAS_BASE_URL": env.get("SOCLAAS_BASE_URL", ""),
        "VAULT_LOCAL_PATH": env.get("VAULT_LOCAL_PATH", ""),
    }

    ocr_backend = env.get("SECOND_BRAIN_OCR_BACKEND") or ""
    ocr_venv = env.get("SECOND_BRAIN_OCR_VENV") or str(Path.home() / ".second-brain" / "ocrvenv")
    ocr_venv_path = Path(os.path.expanduser(ocr_venv))
    ocr = {
        "backend": ocr_backend or ("local" if (repo / ".env").is_file() else ""),
        "venv": ocr_venv,
        "venv_exists": ocr_venv_path.is_dir(),
        "model": env.get("SECOND_BRAIN_OCR_MODEL", ""),
    }

    # model detection: prefer hermes model block, fall back to env
    model = dict(hermes["model"])
    if model["provider"] == "unknown":
        if _is_set(env.get("SOCLAAS_API_KEY")):
            model = {"provider": "soclaas",
                     "base_url": env.get("SOCLAAS_BASE_URL") or "https://soclaas-api.comp.nus.edu.sg/v1",
                     "default_model": "unknown", "api_key_env": "SOCLAAS_API_KEY"}
        elif _is_set(env.get("OPENAI_API_KEY")):
            model = {"provider": "openai", "base_url": "https://api.openai.com/v1",
                     "default_model": "unknown", "api_key_env": "OPENAI_API_KEY"}
        elif _is_set(env.get("ANTHROPIC_API_KEY")):
            model = {"provider": "anthropic", "base_url": "https://api.anthropic.com",
                     "default_model": "unknown", "api_key_env": "ANTHROPIC_API_KEY"}
    # if the model block is provider "custom", try to match a custom provider entry
    if model.get("provider") == "custom" and model.get("base_url") not in ("unknown", ""):
        for cp in hermes["custom_providers"]:
            if cp.get("base_url", "").rstrip("/") == str(model.get("base_url", "")).rstrip("/"):
                if cp.get("api_key_env") and model.get("api_key_env") in ("unknown", None):
                    model["api_key_env"] = cp["api_key_env"]
                if cp.get("name") not in (None, "", "unknown"):
                    model["name"] = cp["name"]
                break

    available_providers = []
    if _is_set(env.get("SOCLAAS_API_KEY")) or _is_set(hermes_env.get("SOCLAAS_API_KEY")):
        available_providers.append("soclaas")
    if _is_set(env.get("OPENAI_API_KEY")) or _is_set(hermes_env.get("OPENAI_API_KEY")):
        available_providers.append("openai")
    if _is_set(env.get("ANTHROPIC_API_KEY")) or _is_set(hermes_env.get("ANTHROPIC_API_KEY")):
        available_providers.append("anthropic")
    if model.get("provider") not in ("unknown", None) and model.get("provider") not in available_providers:
        available_providers.append(str(model.get("provider")))

    return {
        "version": 1,
        "repo_dir": str(repo),
        "os": sys.platform,
        "env_file": {
            "path": str(env_path),
            "present": env_path.is_file(),
            "keys": env_keys,
            "settings": safe_env,
            "present_keys": [k for k in HERMES_ENV_KEYS if _is_set(env.get(k))],
        },
        "agenthost": {
            "provider": "hermes" if (hermes["config_present"] or hermes_home.is_dir()) else "",
            "home": str(hermes_home),
            "config_present": hermes["config_present"],
            "mcp_servers": hermes["mcp_servers"],
            "model": model,
            "custom_providers": hermes["custom_providers"],
            "skills_installed": installed,
            "hermes_env_present": (hermes_home / ".env").is_file(),
            "hermes_env_keys": sorted(hermes_env.keys()),
            "cron_jobs": _cron_jobs(hermes_home),
        },
        "vault_dirs": vault_dirs,
        "ocr": ocr,
        "model": model,
        "available_model_providers": available_providers,
    }


# ---------------------------------------------------------------------------
# Blueprint schema (v1) + validation
# ---------------------------------------------------------------------------

PROVIDERS_STORAGE = ("onedrive", "github", "local", "custom", "unknown")
PROVIDERS_MODEL = ("soclaas", "openai", "anthropic", "custom", "unknown")
PROVIDERS_AGENTHOST = ("hermes", "custom", "unknown")
OCR_BACKENDS = ("local", "soclaas", "unknown")
MODES = ("fresh", "follow-own")
GENERATED_FROM = ("answers", "detection")

REQUIRED_KEYS = ("version", "mode", "generated_from", "storage", "model",
                 "agenthost", "ocr", "vault", "cron", "created_at")

# Key names that must never appear in a blueprint (secrets belong in .env).
SECRET_KEY_NAMES = {
    "api_key", "apikey", "api_secret", "secret", "token", "access_token",
    "refresh_token", "password", "client_secret", "private_key", "client_id",
    "tenant_id", "auth", "authorization", "bearer", "ms_refresh_token",
    "github_token", "soclaas_api_key",
}

SECRET_VALUE_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bgh[opsru]_[A-Za-z0-9]{10,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{10,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\bxai-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{10,}"),
    re.compile(r"https?://[^/\s:@]+:[^/\s@]+@"),  # URL with an embedded password
    re.compile(r"^[A-Za-z0-9_\-]{32,}$"),  # long opaque token, no path/url chars
]

ENV_KEY_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _find_secret_keys(obj, path="") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else k
            if isinstance(k, str) and k.lower() in SECRET_KEY_NAMES:
                # an env-key *name* is fine only when the key says so (e.g. api_key_env)
                hits.append(p)
            hits.extend(_find_secret_keys(v, p))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits.extend(_find_secret_keys(v, f"{path}[{i}]"))
    return hits


def _find_secret_values(obj, path="") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, str):
        for pat in SECRET_VALUE_PATTERNS:
            if pat.search(obj.strip()):
                hits.append(f"{path}: looks like a secret value")
                break
    elif isinstance(obj, dict):
        for k, v in obj.items():
            hits.extend(_find_secret_values(v, f"{path}.{k}" if path else k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits.extend(_find_secret_values(v, f"{path}[{i}]"))
    return hits


def _cron_field(expr: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in expr.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"empty cron field part in {expr!r}")
        step = 1
        if "/" in part:
            part, step_s = part.split("/", 1)
            try:
                step = int(step_s)
            except ValueError:
                raise ValueError(f"bad cron step in {expr!r}")
            if step <= 0:
                raise ValueError(f"bad cron step in {expr!r}")
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            a_s, b_s = part.split("-", 1)
            try:
                a, b = int(a_s), int(b_s)
            except ValueError:
                raise ValueError(f"bad cron range in {expr!r}")
            if b < a:
                raise ValueError(f"cron range is reversed in {expr!r}")
        else:
            try:
                a = int(part)
            except ValueError:
                raise ValueError(f"bad cron value in {expr!r}")
            b = hi if step != 1 else a
        if b < lo or a > hi:
            raise ValueError(f"cron field out of range in {expr!r}")
        for v in range(max(a, lo), min(b, hi) + 1, step):
            out.add(v)
    return out


def validate_cron_expr(expr) -> str | None:
    """Return an error message for an invalid 5-field cron expression, else None."""
    if not isinstance(expr, str):
        return "cron expression must be a string"
    parts = expr.split()
    if len(parts) != 5:
        return f"cron expression must have 5 fields (got {len(parts)}): {expr!r}"
    for field, lo, hi in ((parts[0], 0, 59), (parts[1], 0, 23),
                          (parts[2], 1, 31), (parts[3], 1, 12), (parts[4], 0, 7)):
        try:
            _cron_field(field, lo, hi)
        except ValueError as exc:
            return str(exc)
    return None


def validate_blueprint(data) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for a blueprint v1 object."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(data, dict):
        return ["blueprint must be a JSON object"], warnings

    for k in REQUIRED_KEYS:
        if k not in data:
            errors.append(f"missing required key: {k}")
    if data.get("version") != 1:
        errors.append(f"version must be 1 (got {data.get('version')!r})")
    for key, allowed in (("mode", MODES), ("generated_from", GENERATED_FROM)):
        if key in data and data[key] not in allowed:
            errors.append(f"{key} must be one of {list(allowed)} (got {data[key]!r})")

    storage = data.get("storage")
    if isinstance(storage, dict):
        if storage.get("provider") not in PROVIDERS_STORAGE:
            errors.append(f"storage.provider must be one of {list(PROVIDERS_STORAGE)}")
        if "vault_root" not in storage:
            errors.append("storage.vault_root is required (may be \"\" or \"unknown\")")
        creds = storage.get("creds")
        if not isinstance(creds, dict) or not isinstance(creds.get("env_keys", []), list):
            errors.append("storage.creds.env_keys must be a list of env var names")
        else:
            for k in creds.get("env_keys", []):
                if not isinstance(k, str) or not ENV_KEY_NAME_RE.match(k):
                    errors.append(f"storage.creds.env_keys contains non-env-name: {k!r}")
        # local storage layout: a non-empty vault_root nests the vault under
        # VAULT_LOCAL_PATH/<vault_root>; a flat vault (vault_root "") must not
        # accidentally carry the OneDrive-style "Obsidian" default.
        if storage.get("provider") == "local":
            vr = storage.get("vault_root")
            if isinstance(vr, str) and vr not in ("", "unknown"):
                vault_obj = data.get("vault") if isinstance(data.get("vault"), dict) else {}
                settings = storage.get("settings") if isinstance(storage.get("settings"), dict) else {}
                vpath = vault_obj.get("path")
                base = settings.get("vault_local_path")
                generic = (f"storage.vault_root={vr!r} for local storage nests the vault at "
                           f"VAULT_LOCAL_PATH/{vr.strip('/')}; set storage.vault_root to \"\" "
                           f"when the vault path IS the vault root (flat layout)")
                if (isinstance(vpath, str) and isinstance(base, str)
                        and vpath not in ("", "unknown") and base not in ("", "unknown")):
                    nvp = os.path.normpath(os.path.expanduser(vpath))
                    nb = os.path.normpath(os.path.expanduser(base))
                    nested = os.path.normpath(os.path.join(nb, vr.strip("/")))
                    if nvp == nb or nvp != nested:
                        warnings.append(generic + f" (vault.path={vpath!r}, VAULT_LOCAL_PATH={base!r})")
                else:
                    warnings.append(generic)
    elif "storage" in data:
        errors.append("storage must be an object")

    model = data.get("model")
    if isinstance(model, dict):
        if model.get("provider") not in PROVIDERS_MODEL:
            errors.append(f"model.provider must be one of {list(PROVIDERS_MODEL)}")
        for k in ("base_url", "default_model", "api_key_env"):
            if k not in model:
                errors.append(f"model.{k} is required (may be \"unknown\")")
        ak = model.get("api_key_env")
        if isinstance(ak, str) and ak not in ("unknown", "none", "") and not ENV_KEY_NAME_RE.match(ak):
            errors.append(f"model.api_key_env must be an env var NAME (or \"none\"/\"unknown\"), got {ak!r}")
        if "name" in model and not isinstance(model.get("name"), str):
            errors.append("model.name must be a string")
    elif "model" in data:
        errors.append("model must be an object")

    ah = data.get("agenthost")
    if isinstance(ah, dict):
        if ah.get("provider") not in PROVIDERS_AGENTHOST:
            errors.append(f"agenthost.provider must be one of {list(PROVIDERS_AGENTHOST)}")
        for k in ("home", "skills_dir"):
            if k not in ah:
                errors.append(f"agenthost.{k} is required")
    elif "agenthost" in data:
        errors.append("agenthost must be an object")

    ocr = data.get("ocr")
    if isinstance(ocr, dict):
        if ocr.get("backend") not in OCR_BACKENDS:
            errors.append(f"ocr.backend must be one of {list(OCR_BACKENDS)}")
        if "venv" not in ocr:
            errors.append("ocr.venv is required")
    elif "ocr" in data:
        errors.append("ocr must be an object")

    vault = data.get("vault")
    if isinstance(vault, dict):
        if "path" not in vault:
            errors.append("vault.path is required")
        if "scaffolded" not in vault:
            warnings.append("vault.scaffolded missing (assumed false at wire time)")
        elif not isinstance(vault.get("scaffolded"), bool):
            errors.append("vault.scaffolded must be true or false")
    elif "vault" in data:
        errors.append("vault must be an object")

    cron = data.get("cron")
    if isinstance(cron, dict):
        for k in ("ingester", "linter"):
            if k not in cron:
                errors.append(f"cron.{k} is required (may be \"unknown\")")
                continue
            val = cron.get(k)
            if not isinstance(val, str):
                errors.append(f"cron.{k} must be a 5-field cron string or \"unknown\"")
            elif val == "unknown":
                pass  # reported by the unknown-marker scan below
            else:
                err = validate_cron_expr(val)
                if err:
                    errors.append(f"cron.{k} is not a valid cron expression: {err}")
    elif "cron" in data:
        errors.append("cron must be an object")

    # secret checks — key names first, then value heuristics
    for hit in _find_secret_keys(data):
        if not hit.endswith(("_env", ".env_keys", ".env")) and hit.split(".")[-1].lower() in SECRET_KEY_NAMES:
            errors.append(f"secret-bearing key not allowed in blueprint: {hit} (use an env key name field such as *_env / env_keys)")
    for hit in _find_secret_values(data):
        errors.append(f"secret-looking value not allowed in blueprint: {hit}")

    # warnings for unknown markers so the wizard can convert them to questions
    def scan_unknown(obj, path=""):
        if isinstance(obj, str) and obj == "unknown":
            warnings.append(f"{path or 'value'} is unknown — the wizard must ask, never guess")
        elif obj is None and path:
            warnings.append(f"{path} is null — the wizard must ask, never guess")
        elif isinstance(obj, dict):
            for k, v in obj.items():
                scan_unknown(v, f"{path}.{k}" if path else k)
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                scan_unknown(v, f"{path}[{i}]")
    scan_unknown(data)
    return errors, warnings


# ---------------------------------------------------------------------------
# from-existing: detection -> blueprint with explicit "unknown" markers
# ---------------------------------------------------------------------------

DEFAULT_CRON = {"ingester": "*/30 * * * *", "linter": "0 3 * * 0"}
CRON_PROMPTS = {
    "ingester": ("Run the ingest cycle. Follow the polling flow in the skill: check the inbox "
                 "listing and the delta feed, short-circuit to IDLE if both are empty, otherwise "
                 "read AGENTS.md and process every unprocessed file through the full procedure. "
                 "End with a one-line summary of what was ingested, or the word IDLE."),
    "linter": ("Run the weekly lint. Read AGENTS.md first, then .meta/last_lint.json and the most "
               "recent file in wiki/questions/ for the carry-forward baseline. Run all ten checks, "
               "apply only the unambiguous auto-fixes, file questions for everything else, append "
               "the log entry, and write .meta/last_lint.json."),
}


def blueprint_from_detection(det: dict) -> dict:
    """Build a follow-own blueprint from a detection report."""
    env_cfg = det.get("env_file", {}).get("settings", {})
    vault_mcp = ((det.get("agenthost") or {}).get("mcp_servers") or {}).get("vault") or {}
    mcp_env = vault_mcp.get("env_settings") or {}
    backend = (env_cfg.get("VAULT_BACKEND") or mcp_env.get("VAULT_BACKEND") or "unknown")

    if backend == "onedrive":
        env_keys = [r["ref"] for r in vault_mcp.get("env_refs", [])
                    if r.get("ref") and r.get("key") not in ("VAULT_BACKEND", "VAULT_ROOT")]
        if not env_keys:
            env_keys = ["MS_CLIENT_ID", "MS_TENANT_ID", "MS_REFRESH_TOKEN"]
        vault_root = (env_cfg.get("VAULT_ROOT") or mcp_env.get("VAULT_ROOT") or "Obsidian")
    elif backend == "github":
        env_keys = [r["ref"] for r in vault_mcp.get("env_refs", [])
                    if r.get("ref") and r.get("key") not in
                    ("VAULT_BACKEND", "VAULT_ROOT", "GITHUB_VAULT_REPO", "GITHUB_VAULT_BRANCH")]
        if not env_keys:
            env_keys = ["GITHUB_TOKEN"]
        vault_root = (env_cfg.get("VAULT_ROOT") or mcp_env.get("VAULT_ROOT") or "")
    elif backend == "local":
        env_keys = ["VAULT_LOCAL_PATH"]
        raw_root = (env_cfg.get("VAULT_ROOT") if "VAULT_ROOT" in env_cfg
                    else mcp_env.get("VAULT_ROOT")) or ""
        vlp = env_cfg.get("VAULT_LOCAL_PATH") or mcp_env.get("VAULT_LOCAL_PATH") or ""
        vault_root = raw_root
        if vlp and raw_root:
            base = Path(os.path.expanduser(vlp))
            nested = base / raw_root.strip("/")
            nested_ok = nested.is_dir() and (
                (nested / "AGENTS.md").is_file() or (nested / "wiki").is_dir()
                or (nested / "sources").is_dir())
            flat_ok = base.is_dir() and (
                (base / "AGENTS.md").is_file() or (base / "wiki").is_dir()
                or (base / "sources").is_dir())
            if not nested_ok and (flat_ok or (base.is_dir() and not nested.is_dir())):
                vault_root = ""
    else:
        env_keys = [r["ref"] for r in vault_mcp.get("env_refs", [])
                    if r.get("ref") and r.get("key") not in ("VAULT_BACKEND", "VAULT_ROOT")]
        vault_root = (env_cfg.get("VAULT_ROOT") or mcp_env.get("VAULT_ROOT") or "unknown")

    storage = {"provider": backend if backend in PROVIDERS_STORAGE else "custom" if backend != "unknown" else "unknown",
               "vault_root": vault_root,
               "creds": {"env_keys": env_keys}}
    if backend == "github":
        storage["settings"] = {
            "repo": (env_cfg.get("GITHUB_VAULT_REPO") or mcp_env.get("GITHUB_VAULT_REPO")
                     or mcp_env.get("VAULT_REPO") or "unknown"),
            "branch": (env_cfg.get("GITHUB_VAULT_BRANCH") or mcp_env.get("GITHUB_VAULT_BRANCH")
                       or mcp_env.get("VAULT_BRANCH") or "main"),
        }
    vlp_val = env_cfg.get("VAULT_LOCAL_PATH") or mcp_env.get("VAULT_LOCAL_PATH")
    if vlp_val:
        settings = storage.get("settings")
        if not isinstance(settings, dict):
            settings = {}
            storage["settings"] = settings
        settings["vault_local_path"] = vlp_val

    model_det = det.get("model") or {}
    model = {
        "provider": model_det.get("provider") or "unknown",
        "base_url": model_det.get("base_url") or "unknown",
        "default_model": model_det.get("default_model") or "unknown",
        "api_key_env": model_det.get("api_key_env") or "unknown",
    }
    if model_det.get("name") not in (None, "", "unknown"):
        model["name"] = model_det["name"]
    # map generic hermes "custom" onto the closest named provider when clear
    if model["provider"] == "custom":
        base = str(model.get("base_url", "")).lower()
        if "soclaas" in base:
            model["provider"] = "soclaas"
            if model["api_key_env"] in ("unknown", "inline:<literal>", None):
                model["api_key_env"] = "SOCLAAS_API_KEY"
        elif "openai.com" in base:
            model["provider"] = "openai"
            if model["api_key_env"] in ("unknown", "inline:<literal>", None):
                model["api_key_env"] = "OPENAI_API_KEY"
        elif "anthropic.com" in base:
            model["provider"] = "anthropic"
            if model["api_key_env"] in ("unknown", "inline:<literal>", None):
                model["api_key_env"] = "ANTHROPIC_API_KEY"
        else:
            model["provider"] = "custom"
    if model["provider"] == "custom" and not model.get("name"):
        cps = (det.get("agenthost") or {}).get("custom_providers") or []
        base = str(model.get("base_url") or "").rstrip("/")
        for cp in cps:
            nm = cp.get("name")
            cpbase = str(cp.get("base_url") or "").rstrip("/")
            if nm not in (None, "", "unknown") and (base in ("", "unknown") or cpbase == base):
                model["name"] = nm
                break
    if model.get("api_key_env") == "inline:<literal>":
        # Hermes stores the literal key in config.yaml on this machine; the
        # blueprint records only the env-key NAME the wizard should use, and
        # the wizard moves the value to .env.
        model["api_key_env"] = {
            "soclaas": "SOCLAAS_API_KEY", "openai": "OPENAI_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
        }.get(model["provider"], "MODEL_API_KEY")

    ah_det = det.get("agenthost") or {}
    agenthost = {
        "provider": "hermes" if (ah_det.get("config_present") or ah_det.get("hermes_env_present")
                                 or ah_det.get("skills_installed") or ah_det.get("cron_jobs")) else "unknown",
        "home": ah_det.get("home") or "~/.hermes",
        "skills_dir": str(Path(ah_det.get("home") or "~/.hermes") / "skills"),
    }

    ocr_det = det.get("ocr") or {}
    ocr = {
        "backend": ocr_det.get("backend") or "unknown",
        "venv": ocr_det.get("venv") or "~/.second-brain/ocrvenv",
    }
    if ocr_det.get("model"):
        ocr["model"] = ocr_det["model"]

    vault_dirs = det.get("vault_dirs") or []
    if backend == "local" or backend == "unknown":
        vpath = (env_cfg.get("VAULT_LOCAL_PATH") or mcp_env.get("VAULT_LOCAL_PATH")
                 or (vault_dirs[0] if vault_dirs else "unknown"))
    else:
        vpath = vault_dirs[0] if vault_dirs else "unknown"
    vault = {"path": vpath, "scaffolded": bool(vault_dirs)}

    cron_det = {j.get("skill") or j.get("name"): j for j in (ah_det.get("cron_jobs") or [])}
    cron = {}
    for role, skill_name, job_name in (("ingester", "second-brain-ingester", "second-brain-ingest"),
                                       ("linter", "second-brain-linter", "second-brain-lint")):
        expr = None
        for j in (ah_det.get("cron_jobs") or []):
            if j.get("skill") == skill_name or j.get("name") in (job_name, f"second-brain-{role}"):
                expr = j.get("schedule")
                break
        cron[role] = expr or "unknown"

    return {
        "version": 1,
        "mode": "follow-own",
        "generated_from": "detection",
        "storage": storage,
        "model": model,
        "agenthost": agenthost,
        "ocr": ocr,
        "vault": vault,
        "cron": cron,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _count_unknown(obj) -> int:
    if isinstance(obj, str):
        return 1 if obj == "unknown" else 0
    if isinstance(obj, dict):
        return sum(_count_unknown(v) for v in obj.values())
    if isinstance(obj, list):
        return sum(_count_unknown(v) for v in obj)
    return 0


def _resolve_repo(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser().resolve()
    env = os.environ.get("SECOND_BRAIN_HOME")
    if env:
        p = Path(env).expanduser()
        if p.is_dir():
            return p.resolve()
    # script lives at <repo>/skills/second-brain-setup/scripts/blueprint.py
    return Path(__file__).resolve().parents[3]


def _resolve_hermes_home(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser()
    return Path(os.environ.get("HERMES_HOME") or "~/.hermes").expanduser()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="second-brain setup blueprint tool")
    sub = parser.add_subparsers(dest="command", required=True)

    p_detect = sub.add_parser("detect", help="scan the machine and print detection JSON")
    p_detect.add_argument("--repo", help="second-brain repo dir (default: inferred)")
    p_detect.add_argument("--hermes-home", help="hermes home dir (default: $HERMES_HOME or ~/.hermes)")

    p_val = sub.add_parser("validate", help="validate a blueprint v1 JSON file")
    p_val.add_argument("file")

    p_from = sub.add_parser("from-existing", help="generate a blueprint from the detected install")
    p_from.add_argument("--out", required=True, help="output blueprint path")
    p_from.add_argument("--repo", help="second-brain repo dir (default: inferred)")
    p_from.add_argument("--hermes-home", help="hermes home dir (default: $HERMES_HOME or ~/.hermes)")

    args = parser.parse_args(argv)

    if args.command == "detect":
        det = detect(_resolve_repo(args.repo), _resolve_hermes_home(args.hermes_home))
        print(json.dumps(det, indent=2, sort_keys=True))
        return 0

    if args.command == "validate":
        path = Path(args.file)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            print(f"ERROR: file not found: {path}", file=sys.stderr)
            return 1
        except json.JSONDecodeError as exc:
            print(f"ERROR: invalid JSON: {exc}", file=sys.stderr)
            return 1
        errors, warnings = validate_blueprint(data)
        for w in warnings:
            print(f"warning: {w}")
        if errors:
            for e in errors:
                print(f"error: {e}", file=sys.stderr)
            print(f"INVALID: {len(errors)} error(s)", file=sys.stderr)
            return 1
        print(f"OK: valid blueprint v1 ({path})")
        return 0

    if args.command == "from-existing":
        det = detect(_resolve_repo(args.repo), _resolve_hermes_home(args.hermes_home))
        bp = blueprint_from_detection(det)
        errors, _warnings = validate_blueprint(bp)
        if errors:
            for e in errors:
                print(f"internal error: {e}", file=sys.stderr)
            return 1
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(bp, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(out, 0o600)
        except OSError:
            pass
        print(f"wrote {out} (explicit \"unknown\" markers: {_count_unknown(bp)})")
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
