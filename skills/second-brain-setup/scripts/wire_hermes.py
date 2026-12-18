#!/usr/bin/env python3
"""wire_hermes.py — idempotently wire the second-brain wizard blueprint into a Hermes home.

Commands:
    wire_hermes.py plan <blueprint> --hermes-home <dir>
        Print, as JSON, the exact config.yaml blocks, skill copies and cron jobs that
        would be written. Changes nothing on disk.

    wire_hermes.py apply <blueprint> --hermes-home <dir>
        Apply the wiring idempotently: merge the ``mcp_servers.vault`` block, the
        ``model`` block and the matching ``custom_providers`` entry into
        ``$HERMES_HOME/config.yaml``; copy the four second-brain skills into
        ``$HERMES_HOME/skills/``; merge the two cron jobs (ingester + linter) into
        ``$HERMES_HOME/cron/jobs.json`` without touching unrelated jobs.
        Keys already correct are skipped; unrelated config keys are preserved.

Secret values are never written and never printed. The generated config references
environment variables (``${VAR}``) by name; the wizard's Execute stage puts the actual
values in ``$HERMES_HOME/.env`` (chmod 600).

Python 3.10+; standard library only. PyYAML is used only to verify a written document
parses when it happens to be importable — it is not required.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blueprint as bp_mod  # noqa: E402

SKILL_NAMES = ("second-brain-hj", "second-brain-query",
               "second-brain-ingester", "second-brain-linter")

INGESTER_NAME = "second-brain-ingest"
LINTER_NAME = "second-brain-lint"
INGESTER_SKILL = "second-brain-ingester"
LINTER_SKILL = "second-brain-linter"

INGESTER_PROMPT = bp_mod.CRON_PROMPTS["ingester"]
LINTER_PROMPT = bp_mod.CRON_PROMPTS["linter"]

ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _repo_dir(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("SECOND_BRAIN_HOME")
    if env and Path(env).expanduser().is_dir():
        return Path(env).expanduser().resolve()
    # <repo>/skills/second-brain-setup/scripts/wire_hermes.py
    return Path(__file__).resolve().parents[3]


def _as_env_name(value) -> str | None:
    if isinstance(value, str) and ENV_NAME_RE.match(value):
        return value
    return None


def _q(value: str) -> str:
    """YAML double-quoted scalar (safe for paths, URLs, ${VAR} references)."""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


# ---------------------------------------------------------------------------
# Desired blocks (generated from the blueprint)
# ---------------------------------------------------------------------------


def desired_vault_entry(bp: dict, repo: Path) -> dict:
    """The mcp_servers.vault entry as plain data."""
    storage = bp["storage"]
    provider = storage.get("provider", "unknown")
    settings = storage.get("settings") if isinstance(storage.get("settings"), dict) else {}
    env: dict[str, str] = {}

    if provider == "onedrive":
        env["VAULT_BACKEND"] = "onedrive"
        env["VAULT_ROOT"] = str(storage.get("vault_root") or "Obsidian")
        env["MS_CLIENT_ID"] = "${MS_CLIENT_ID}"
        env["MS_TENANT_ID"] = "${MS_TENANT_ID}"
        env["MS_REFRESH_TOKEN"] = "${MS_REFRESH_TOKEN}"
    elif provider == "github":
        env["VAULT_BACKEND"] = "github"
        env["VAULT_ROOT"] = str(storage.get("vault_root") or "")
        env["GITHUB_TOKEN"] = "${GITHUB_TOKEN}"
        env["GITHUB_VAULT_REPO"] = str(settings.get("repo") or bp.get("vault", {}).get("path") or "")
        env["GITHUB_VAULT_BRANCH"] = str(settings.get("branch") or "main")
    elif provider == "local":
        env["VAULT_BACKEND"] = "local"
        env["VAULT_LOCAL_PATH"] = str(
            settings.get("vault_local_path") or bp.get("vault", {}).get("path") or "")
    else:
        env["VAULT_BACKEND"] = str(provider)
        env["VAULT_ROOT"] = str(storage.get("vault_root") or "")
        for key in (storage.get("creds", {}) or {}).get("env_keys", []) or []:
            if _as_env_name(key):
                env[key] = "${" + key + "}"

    return {
        "command": "node",
        "args": [str((repo / "mcp-vault" / "dist" / "index.js").resolve())],
        "env": env,
        "timeout": 60,
    }


def render_vault_child(entry: dict, indent: int = 2) -> list[str]:
    """Render the ``vault:`` mapping (no parent ``mcp_servers:`` header)."""
    p = " " * indent
    lines = [f"{p}vault:", f"{p}  command: {entry['command']}", f"{p}  args:"]
    for a in entry["args"]:
        lines.append(f"{p}    - {_q(a)}")
    lines.append(f"{p}  env:")
    for k, v in entry["env"].items():
        lines.append(f"{p}    {k}: {_q(v)}")
    lines.append(f"{p}  timeout: {entry['timeout']}")
    return lines


def desired_model(bp: dict) -> dict | None:
    """Return the model config keys to write (no literal secrets), or None."""
    m = bp.get("model", {})
    provider = m.get("provider")
    if provider == "unknown" or not provider:
        return None
    base_url = m.get("base_url")
    base_url = None if base_url in ("unknown", "") else base_url
    default_model = m.get("default_model")
    default_model = None if default_model in ("unknown", "") else default_model
    api_key_env = _as_env_name(m.get("api_key_env"))

    out: dict[str, str] = {}
    if default_model:
        out["default"] = default_model

    if provider == "soclaas":
        out["provider"] = "custom"
        out["base_url"] = base_url or "https://soclaas-api.comp.nus.edu.sg/v1"
        if api_key_env:
            out["api_key"] = "${" + api_key_env + "}"
    elif provider in ("openai", "anthropic"):
        builtin_env = "OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY"
        default_url = ("https://api.openai.com/v1" if provider == "openai"
                       else "https://api.anthropic.com")
        use_custom = bool(base_url and base_url.rstrip("/") != default_url) or (
            api_key_env is not None and api_key_env != builtin_env)
        if use_custom:
            out["provider"] = "custom"
            if base_url:
                out["base_url"] = base_url
            if api_key_env:
                out["api_key"] = "${" + api_key_env + "}"
        else:
            out["provider"] = provider
            if base_url:
                out["base_url"] = base_url or default_url
    else:  # custom
        out["provider"] = "custom"
        if base_url:
            out["base_url"] = base_url
        if api_key_env:
            out["api_key"] = "${" + api_key_env + "}"
    return out


def desired_custom_provider(bp: dict, repo: Path) -> dict | None:
    """A custom_providers list entry for a custom endpoint (soclaas / custom)."""
    model = bp.get("model", {})
    provider = model.get("provider")
    base_url = model.get("base_url")
    if provider not in ("soclaas", "custom") or not base_url or base_url == "unknown":
        return None
    api_key_env = _as_env_name(model.get("api_key_env"))
    entry = {
        "name": "soclaas" if provider == "soclaas" else str(model.get("name") or "custom"),
        "base_url": base_url,
    }
    if api_key_env:
        entry["api_key"] = "${" + api_key_env + "}"
    default_model = model.get("default_model")
    if default_model and default_model != "unknown":
        entry["model"] = default_model
    return entry


def render_model_block(model: dict, indent: int = 0) -> list[str]:
    p = " " * indent
    lines = [f"{p}model:"]
    for k in ("default", "provider", "base_url", "api_key"):
        if k in model:
            lines.append(f"{p}  {k}: {_q(model[k])}")
    return lines


def render_custom_provider_entry(entry: dict, indent: int = 2) -> list[str]:
    p = " " * indent
    lines = [f"{p}- name: {_q(entry['name'])}"]
    for k in ("base_url", "api_key", "model"):
        if k in entry:
            lines.append(f"{p}  {k}: {_q(entry[k])}")
    return lines


# ---------------------------------------------------------------------------
# Text-based YAML merge (preserves unrelated lines and comments)
# ---------------------------------------------------------------------------


def _is_blank_or_comment(line: str) -> bool:
    s = line.strip()
    return not s or s.startswith("#")


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _top_block_range(lines: list[str], key: str) -> tuple[int, int] | None:
    """Find the [start, end) line range of a top-level key block."""
    start = None
    for i, line in enumerate(lines):
        if re.match(rf"^{re.escape(key)}\s*:", line):
            start = i
            break
    if start is None:
        return None
    end = start + 1
    while end < len(lines):
        line = lines[end]
        if not _is_blank_or_comment(line) and _indent_of(line) == 0:
            break
        end += 1
    # trim trailing blank/comment lines back out of the block
    while end > start + 1 and _is_blank_or_comment(lines[end - 1]):
        end -= 1
    return start, end


def _child_range(lines: list[str], start: int, end: int, name: str,
                 entry_prefix: str = "") -> tuple[int, int] | None:
    """Find a child block ``<indent><entry_prefix><name>:`` inside lines[start:end].

    Works for mapping children (``  vault:``) and list entries (``  - name: x``)
    when ``entry_prefix`` is given in the form ``"- "``.
    """
    for i in range(start + 1, end):
        line = lines[i]
        if _is_blank_or_comment(line):
            continue
        ind = _indent_of(line)
        if ind < 2:
            continue
        stripped = line.strip()
        if entry_prefix == "- ":
            if not stripped.startswith("- "):
                continue
            inner = stripped[2:]
            # list entries keyed by `name: <value>` (e.g. custom_providers)
            m = re.match(r'^name\s*:\s*["\']?([^"\'#]+?)["\']?\s*$', inner)
            if not m or m.group(1).strip() != name:
                continue
        else:
            if ind != 2 or stripped.startswith("- "):
                continue
            inner = stripped
            if not re.match(rf"^{re.escape(name)}\s*:", inner):
                continue
        j = i + 1
        while j < end:
            l2 = lines[j]
            if not _is_blank_or_comment(l2) and _indent_of(l2) <= ind:
                break
            j += 1
        while j > i + 1 and _is_blank_or_comment(lines[j - 1]):
            j -= 1
        return i, j
    return None


def _insert_child(lines: list[str], block: tuple[int, int], child_lines: list[str],
                  replace: tuple[int, int] | None) -> list[str]:
    if replace is not None:
        return lines[:replace[0]] + child_lines + lines[replace[1]:]
    start, end = block
    return lines[:end] + child_lines + lines[end:]


def merge_mcp_servers(text: str, entry: dict) -> str:
    lines = text.splitlines()
    child = render_vault_child(entry, 2)
    block = _top_block_range(lines, "mcp_servers")
    if block is None:
        if lines and lines[-1].strip() != "":
            lines.append("")
        lines.extend(["mcp_servers:"] + child)
        return "\n".join(lines) + "\n"
    existing = _child_range(lines, block[0], block[1], "vault")
    lines = _insert_child(lines, block, child, existing)
    return "\n".join(lines) + "\n"


def merge_model(text: str, model: dict) -> str:
    lines = text.splitlines()
    desired_lines = render_model_block(model, 0)
    block = _top_block_range(lines, "model")
    if block is None:
        if lines and lines[-1].strip() != "":
            lines.append("")
        lines.extend(desired_lines)
        return "\n".join(lines) + "\n"
    # preserve unknown extra keys already present in the existing model block
    start, end = block
    known = {"default", "provider", "base_url", "api_key", "api_mode"}
    extras: list[str] = []
    for line in lines[start + 1:end]:
        if _is_blank_or_comment(line):
            continue
        m = re.match(r"^  ([A-Za-z0-9_\-]+)\s*:", line)
        if m and m.group(1) not in known:
            extras.append(line)
    new_block = desired_lines + extras
    lines = lines[:start] + new_block + lines[end:]
    return "\n".join(lines) + "\n"


def merge_custom_providers(text: str, entry: dict | None) -> str:
    if entry is None:
        return text
    lines = text.splitlines()
    child = render_custom_provider_entry(entry, 2)
    block = _top_block_range(lines, "custom_providers")
    if block is None:
        if lines and lines[-1].strip() != "":
            lines.append("")
        lines.extend(["custom_providers:"] + child)
        return "\n".join(lines) + "\n"
    start, end = block
    existing = _child_range(lines, start, end, entry["name"], entry_prefix="- ")
    if existing is None:
        lines = lines[:end] + child + lines[end:]
    else:
        lines = lines[:existing[0]] + child + lines[existing[1]:]
    return "\n".join(lines) + "\n"


def verify_yaml(text: str) -> str | None:
    """Return an error string if the merged text is not valid YAML (when PyYAML exists)."""
    try:
        import yaml  # type: ignore
    except Exception:
        return None  # PyYAML absent: the text merge is the contract
    try:
        yaml.safe_load(text)
        return None
    except Exception as exc:  # pragma: no cover - defensive
        return f"merged config.yaml does not parse as YAML: {exc}"


# ---------------------------------------------------------------------------
# Cron jobs (stdlib cron matcher for next_run_at)
# ---------------------------------------------------------------------------


def _cron_field(expr: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in expr.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"empty cron field part in {expr!r}")
        step = 1
        if "/" in part:
            part, step_s = part.split("/", 1)
            step = int(step_s)
            if step <= 0:
                raise ValueError(f"bad cron step in {expr!r}")
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            a_s, b_s = part.split("-", 1)
            a, b = int(a_s), int(b_s)
        else:
            a = int(part)
            b = hi if step != 1 else int(part)
        if b < lo or a > hi:
            raise ValueError(f"cron field out of range in {expr!r}")
        for v in range(max(a, lo), min(b, hi) + 1, step):
            out.add(v)
    return out


def validate_cron(expr: str) -> None:
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError(f"cron expression must have 5 fields: {expr!r}")
    _cron_field(parts[0], 0, 59)
    _cron_field(parts[1], 0, 23)
    _cron_field(parts[2], 1, 31)
    _cron_field(parts[3], 1, 12)
    _cron_field(parts[4], 0, 7)


def cron_next(expr: str, now: datetime | None = None) -> str | None:
    """Next fire time as ISO-8601 (local timezone-aware), stdlib only."""
    try:
        validate_cron(expr)
    except ValueError:
        return None
    mins, hours, dom, mon, dow = expr.split()

    def match(field: str, lo: int, hi: int, value: int, wrap: bool = False) -> bool:
        vals = _cron_field(field, lo, hi)
        if wrap and 7 in vals:
            vals = set(vals) | {0}
        return value in vals

    # Use local timezone-aware time, matching Hermes's default clock.
    tz = (now.tzinfo if now is not None and now.tzinfo else datetime.now().astimezone().tzinfo)
    cur = (now or datetime.now(tz)).replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = cur + timedelta(days=400)
    while cur < limit:
        if not match(mon, 1, 12, cur.month):
            # jump to first day of next month
            cur = (cur.replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1)
            continue
        if not match(dom, 1, 31, cur.day) or not match(dow, 0, 7, (cur.weekday() + 1) % 7, wrap=True):
            cur = (cur + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if not match(hours, 0, 23, cur.hour):
            cur = (cur + timedelta(hours=1)).replace(minute=0)
            continue
        if not match(mins, 0, 59, cur.minute):
            cur += timedelta(minutes=1)
            continue
        return cur.isoformat()
    return None


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def desired_cron_jobs(bp: dict) -> list[dict]:
    cron = bp.get("cron", {})
    ing = cron.get("ingester")
    lin = cron.get("linter")
    jobs = []
    for role, name, skill, prompt, expr in (
            ("ingester", INGESTER_NAME, INGESTER_SKILL, INGESTER_PROMPT, ing),
            ("linter", LINTER_NAME, LINTER_SKILL, LINTER_PROMPT, lin)):
        if not expr or expr == "unknown":
            continue
        jobs.append({
            "role": role, "name": name, "skill": skill, "prompt": prompt,
            "schedule": expr,
        })
    return jobs


def _job_schedule_obj(expr: str) -> dict:
    return {"kind": "cron", "expr": expr, "display": expr}


def _new_job(spec: dict) -> dict:
    now = _iso_now()
    return {
        "id": uuid.uuid4().hex[:12],
        "name": spec["name"],
        "prompt": spec["prompt"],
        "skills": [spec["skill"]],
        "skill": spec["skill"],
        "model": None,
        "provider": None,
        "provider_snapshot": None,
        "model_snapshot": None,
        "base_url": None,
        "script": None,
        "no_agent": False,
        "context_from": None,
        "schedule": _job_schedule_obj(spec["schedule"]),
        "schedule_display": spec["schedule"],
        "repeat": {"times": None, "completed": 0},
        "enabled": True,
        "state": "scheduled",
        "paused_at": None,
        "paused_reason": None,
        "created_at": now,
        "next_run_at": cron_next(spec["schedule"]),
        "last_run_at": None,
        "last_status": None,
        "last_error": None,
        "last_delivery_error": None,
        "deliver": "local",
        "origin": None,
        "enabled_toolsets": None,
        "workdir": None,
    }


def _find_job(jobs: list[dict], spec: dict) -> dict | None:
    for job in jobs:
        if not isinstance(job, dict):
            continue
        if job.get("skill") == spec["skill"] or spec["skill"] in (job.get("skills") or []):
            return job
        if job.get("name") in (spec["name"], "second-brain-" + spec["role"]):
            return job
    return None


def _job_is_correct(job: dict, spec: dict) -> bool:
    sched = job.get("schedule") or {}
    return (job.get("skill") == spec["skill"]
            and (job.get("skills") or []) == [spec["skill"]]
            and sched.get("kind") == "cron" and sched.get("expr") == spec["schedule"]
            and job.get("enabled", True) is True
            and job.get("state", "scheduled") != "paused"
            and bool(job.get("prompt")))


def _update_job(job: dict, spec: dict) -> dict:
    updated = dict(job)
    updated["skills"] = [spec["skill"]]
    updated["skill"] = spec["skill"]
    if not updated.get("prompt"):
        updated["prompt"] = spec["prompt"]
    if not updated.get("name"):
        updated["name"] = spec["name"]
    updated["schedule"] = _job_schedule_obj(spec["schedule"])
    updated["schedule_display"] = spec["schedule"]
    if not updated.get("next_run_at"):
        updated["next_run_at"] = cron_next(spec["schedule"])
    return updated


# ---------------------------------------------------------------------------
# Skill copy
# ---------------------------------------------------------------------------


def _dirs_equal(a: Path, b: Path) -> bool:
    if not a.is_dir() or not b.is_dir():
        return False
    a_files = sorted(p.relative_to(a) for p in a.rglob("*") if p.is_file()
                     and "__pycache__" not in p.parts)
    b_files = sorted(p.relative_to(b) for p in b.rglob("*") if p.is_file()
                     and "__pycache__" not in p.parts)
    if a_files != b_files:
        return False
    for rel in a_files:
        try:
            if (a / rel).read_bytes() != (b / rel).read_bytes():
                return False
        except OSError:
            return False
    return True


def _effective_skills_dir(bp: dict, hermes_home: Path) -> Path:
    """Where the four skills go.

    If the blueprint's ``skills_dir`` is blank or is the ``skills/`` folder of the
    blueprint's own ``agenthost.home``, follow the ``--hermes-home`` we are wiring
    (so a temp HERMES_HOME never writes into the real ~/.hermes). Explicit custom
    locations are honoured as written.
    """
    raw = bp.get("agenthost", {}).get("skills_dir") or ""
    bp_home = bp.get("agenthost", {}).get("home") or "~/.hermes"
    home_skills = Path(os.path.expanduser(bp_home)) / "skills"
    if not raw or Path(os.path.expanduser(raw)) == home_skills:
        return hermes_home / "skills"
    return Path(os.path.expanduser(raw))


def skill_plan(bp: dict, repo: Path, hermes_home: Path) -> list[dict]:
    skills_dir = _effective_skills_dir(bp, hermes_home)
    out = []
    for name in SKILL_NAMES:
        src = repo / "skills" / name
        dst = skills_dir / name
        if not src.is_dir():
            action = "missing-source"
        elif not dst.exists():
            action = "copy"
        elif _dirs_equal(src, dst):
            action = "skip-correct"
        else:
            action = "skip-existing"
        out.append({"name": name, "src": str(src), "dst": str(dst), "action": action})
    return out


# ---------------------------------------------------------------------------
# plan / apply
# ---------------------------------------------------------------------------


def build_plan(bp: dict, repo: Path, hermes_home: Path) -> dict:
    entry = desired_vault_entry(bp, repo)
    model = desired_model(bp)
    custom = desired_custom_provider(bp, repo)
    jobs = desired_cron_jobs(bp)
    config_path = hermes_home / "config.yaml"
    current = config_path.read_text(encoding="utf-8") if config_path.is_file() else ""

    new_text = current
    if entry:
        new_text = merge_mcp_servers(new_text, entry)
    if model:
        new_text = merge_model(new_text, model)
    if custom:
        new_text = merge_custom_providers(new_text, custom)

    # secrets that must exist in the hermes env for the config references to resolve
    env_needed: list[str] = []
    for v in entry["env"].values():
        env_needed.extend(re.findall(r"\$\{([^}]+)\}", v))
    for d in (model or {}, custom or {}):
        for v in d.values():
            if isinstance(v, str):
                env_needed.extend(re.findall(r"\$\{([^}]+)\}", v))
    env_needed = sorted(set(env_needed))

    jobs_path = hermes_home / "cron" / "jobs.json"
    existing_jobs: list[dict] = []
    if jobs_path.is_file():
        try:
            data = json.loads(jobs_path.read_text(encoding="utf-8"))
            existing_jobs = data.get("jobs", []) if isinstance(data, dict) else (
                data if isinstance(data, list) else [])
        except (OSError, json.JSONDecodeError):
            existing_jobs = []

    cron_plan = []
    for spec in jobs:
        job = _find_job(existing_jobs, spec)
        if job is None:
            action = "create"
            payload = _new_job(spec)
        elif _job_is_correct(job, spec):
            action = "skip-correct"
            payload = job
        else:
            action = "update"
            payload = _update_job(job, spec)
        cron_plan.append({
            "role": spec["role"],
            "name": spec["name"],
            "skill": spec["skill"],
            "schedule": spec["schedule"],
            "action": action,
            "job": {k: payload.get(k) for k in
                    ("id", "name", "skill", "skills", "schedule", "schedule_display",
                     "enabled", "state", "prompt", "deliver")},
        })

    return {
        "blueprint": {
            "mode": bp.get("mode"),
            "generated_from": bp.get("generated_from"),
            "storage": bp.get("storage", {}).get("provider"),
            "model": bp.get("model", {}).get("provider"),
            "agenthost": bp.get("agenthost", {}).get("provider"),
        },
        "config": {
            "path": str(config_path),
            "would_change": new_text != current,
            "mcp_servers_block": "\n".join(
                ["mcp_servers:"] + render_vault_child(entry, 2)) if entry else None,
            "model_block": "\n".join(render_model_block(model, 0)) if model else None,
            "custom_providers_entry": "\n".join(
                render_custom_provider_entry(custom, 2)) if custom else None,
        },
        "env": {
            "hermes_env_path": str(hermes_home / ".env"),
            "required_keys": env_needed,
        },
        "skills": skill_plan(bp, repo, hermes_home),
        "cron": {
            "path": str(jobs_path),
            "jobs": cron_plan,
        },
    }


def apply(bp: dict, repo: Path, hermes_home: Path) -> dict:
    plan = build_plan(bp, repo, hermes_home)
    hermes_home.mkdir(parents=True, exist_ok=True)
    actions: dict[str, list[dict] | dict] = {"config": {}, "skills": [], "cron": [], "env": {}}

    # ---- config.yaml ------------------------------------------------------
    config_path = hermes_home / "config.yaml"
    current = config_path.read_text(encoding="utf-8") if config_path.is_file() else ""
    entry = desired_vault_entry(bp, repo)
    model = desired_model(bp)
    custom = desired_custom_provider(bp, repo)
    new_text = current
    if entry:
        new_text = merge_mcp_servers(new_text, entry)
    if model:
        new_text = merge_model(new_text, model)
    if custom:
        new_text = merge_custom_providers(new_text, custom)
    if new_text != current or not config_path.is_file():
        err = verify_yaml(new_text)
        if err:
            raise SystemExit(f"ERROR: {err}")
        config_path.write_text(new_text, encoding="utf-8")
        try:
            os.chmod(config_path, 0o600)
        except OSError:
            pass
        actions["config"] = {"path": str(config_path), "action": "written"}
    else:
        actions["config"] = {"path": str(config_path), "action": "skip-correct"}

    # ---- skills -----------------------------------------------------------
    for item in plan["skills"]:
        src, dst = Path(item["src"]), Path(item["dst"])
        if item["action"] == "copy":
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            actions["skills"].append({"name": item["name"], "action": "copied", "dst": str(dst)})
        else:
            actions["skills"].append({"name": item["name"], "action": item["action"], "dst": str(dst)})

    # ---- cron jobs.json ---------------------------------------------------
    jobs_path = hermes_home / "cron" / "jobs.json"
    jobs_dir = jobs_path.parent
    if jobs_dir.exists() and not jobs_dir.is_dir():
        jobs_path = hermes_home / "cron_dir_placeholder"  # pragma: no cover
    specs = desired_cron_jobs(bp)
    if specs:
        jobs_dir.mkdir(parents=True, exist_ok=True)
        if jobs_path.is_file():
            try:
                raw = json.loads(jobs_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise SystemExit(f"ERROR: {jobs_path} is not valid JSON: {exc}")
            if isinstance(raw, dict):
                data = dict(raw)
                jobs = list(data.get("jobs", []))
            elif isinstance(raw, list):
                data = {"jobs": []}
                jobs = list(raw)
            else:
                raise SystemExit(f"ERROR: unexpected jobs.json shape in {jobs_path}")
        else:
            data = {"jobs": []}
            jobs = []
        changed = False
        for spec in specs:
            job = _find_job(jobs, spec)
            if job is None:
                jobs.append(_new_job(spec))
                actions["cron"].append({"name": spec["name"], "action": "created"})
                changed = True
            elif _job_is_correct(job, spec):
                actions["cron"].append({"name": spec["name"], "action": "skip-correct"})
            else:
                idx = jobs.index(job)
                jobs[idx] = _update_job(job, spec)
                actions["cron"].append({"name": spec["name"], "action": "updated"})
                changed = True
        if changed or not jobs_path.is_file():
            data["jobs"] = jobs
            data["updated_at"] = _iso_now()
            tmp = jobs_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, jobs_path)
        actions["cron_path"] = str(jobs_path)  # type: ignore[assignment]

    actions["env"] = {
        "hermes_env_path": str(hermes_home / ".env"),
        "required_keys": plan["env"]["required_keys"],
        "note": "secret values are written to this env file by the wizard Execute stage; "
                "this script never writes or prints secrets",
    }
    return actions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="wire a second-brain blueprint into a Hermes home")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "apply"):
        p = sub.add_parser(name)
        p.add_argument("blueprint")
        p.add_argument("--hermes-home", required=True,
                       help="target Hermes home directory (never pass ~/.hermes for tests)")
        p.add_argument("--repo", help="second-brain repo dir (default: inferred)")
    args = parser.parse_args(argv)

    bp_path = Path(args.blueprint)
    try:
        bp = json.loads(bp_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"ERROR: blueprint not found: {bp_path}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as exc:
        print(f"ERROR: invalid JSON in {bp_path}: {exc}", file=sys.stderr)
        return 1

    errors, warnings = bp_mod.validate_blueprint(bp)
    if errors:
        for e in errors:
            print(f"error: {e}", file=sys.stderr)
        return 1

    repo = _repo_dir(args.repo)
    hermes_home = Path(args.hermes_home).expanduser().resolve()
    if hermes_home == Path("~/.hermes").expanduser().resolve() and args.command == "apply":
        # Guard: the wizard targets whatever --hermes-home says; this is only a warning.
        print("warning: applying to the real ~/.hermes home", file=sys.stderr)

    if args.command == "plan":
        print(json.dumps(build_plan(bp, repo, hermes_home), indent=2, sort_keys=True))
        return 0

    result = apply(bp, repo, hermes_home)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
