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
        # VAULT_ROOT is written explicitly for local too: the MCP server joins
        # VAULT_LOCAL_PATH + VAULT_ROOT when VAULT_ROOT is non-empty and treats an
        # empty VAULT_ROOT as "VAULT_LOCAL_PATH IS the vault root" (flat layout).
        vr = storage.get("vault_root")
        if vr is None or vr == "unknown":
            vr = ""
        env["VAULT_BACKEND"] = "local"
        env["VAULT_ROOT"] = str(vr)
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


def local_layout_warning(bp: dict) -> str | None:
    """Warn when a local blueprint's VAULT_ROOT does not describe the real layout."""
    storage = bp.get("storage") or {}
    if storage.get("provider") != "local":
        return None
    vr = storage.get("vault_root")
    if not isinstance(vr, str) or vr in ("", "unknown"):
        return None
    settings = storage.get("settings") if isinstance(storage.get("settings"), dict) else {}
    base = settings.get("vault_local_path") or (bp.get("vault") or {}).get("path") or ""
    vpath = (bp.get("vault") or {}).get("path") or ""
    if not base:
        return (f"storage.vault_root={vr!r} for local storage nests the vault at "
                f"VAULT_LOCAL_PATH/{vr.strip('/')}; set vault_root to \"\" if the vault "
                f"directory IS the vault root (flat layout).")
    nb = os.path.normpath(os.path.expanduser(str(base)))
    nvp = os.path.normpath(os.path.expanduser(str(vpath))) if vpath not in ("", "unknown") else nb
    nested = os.path.normpath(os.path.join(nb, vr.strip("/")))
    if nvp == nb or nvp != nested:
        return (f"storage.vault_root={vr!r} with VAULT_LOCAL_PATH={base!r} resolves the wired "
                f"MCP server to {nested!r}, but vault.path is {vp_display(vpath, nb)!r}; "
                f"set storage.vault_root to \"\" for a flat vault or fix the paths.")
    return None


def vp_display(vpath: str, base: str) -> str:
    return vpath if vpath not in ("", "unknown") else base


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


class WireError(Exception):
    """A configuration problem that must stop the wiring (never writes bad YAML)."""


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
    raw_key_env = m.get("api_key_env")
    api_key_env = _as_env_name(raw_key_env)
    if raw_key_env == "none":
        api_key_env = None  # explicit keyless endpoint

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
            out["base_url"] = base_url or default_url
            if api_key_env:
                out["api_key"] = "${" + api_key_env + "}"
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
    c = " " * (indent + 2)
    lines = [f"{p}model:"]
    for k in ("default", "provider", "base_url", "api_key"):
        if k in model:
            lines.append(f"{c}{k}: {_q(model[k])}")
    return lines


def render_custom_provider_entry(entry: dict, indent: int = 2, step: int = 2) -> list[str]:
    p = " " * indent
    c = " " * (indent + step)
    lines = [f"{p}- name: {_q(entry['name'])}"]
    for k in ("base_url", "api_key", "model"):
        if k in entry:
            lines.append(f"{c}{k}: {_q(entry[k])}")
    return lines


# ---------------------------------------------------------------------------
# Indentation-aware YAML merge (preserves unrelated lines and comments)
# ---------------------------------------------------------------------------

_HEADER_RE = re.compile(r"^([A-Za-z0-9_\-]+)\s*:(.*)$")
_EMPTY_COLLECTION = ("{}", "[]", "null", "~")


def _is_blank_or_comment(line: str) -> bool:
    s = line.strip()
    return not s or s.startswith("#")


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _is_seq_item(text: str) -> bool:
    s = text.strip()
    return s == "-" or s.startswith("- ")


def _strip_yaml_comment(s: str) -> str:
    """Drop a trailing ' # ...' comment that is outside quotes."""
    out: list[str] = []
    q: str | None = None
    i = 0
    while i < len(s):
        c = s[i]
        if q is not None:
            out.append(c)
            if c == q:
                q = None
        else:
            if c in "\"'":
                q = c
                out.append(c)
            elif c == "#" and (i == 0 or s[i - 1] in " \t"):
                break
            else:
                out.append(c)
        i += 1
    return "".join(out).rstrip()


def _split_key_line(line: str) -> tuple[int, str, str, str | None] | None:
    """Return (indent, key, raw_value, comment) for a mapping-key line."""
    ind = _indent_of(line)
    code = _strip_yaml_comment(line)
    comment = line[len(code):].strip() or None
    m = _HEADER_RE.match(code.strip())
    if not m:
        return None
    return ind, m.group(1), m.group(2).strip(), comment


def _rewrite_header(line: str) -> str:
    """`mcp_servers: {}  # note` -> `mcp_servers:  # note`."""
    sp = _split_key_line(line)
    assert sp is not None
    ind, key, _val, comment = sp
    base = " " * ind + f"{key}:"
    return f"{base}  {comment}" if comment else base


def _top_block_range(lines: list[str], key: str) -> tuple[int, int] | None:
    """Find the [start, end) line range of a top-level key block.

    A block continues past blank/comment lines, deeper-indented lines, and
    sequence items at column 0 (YAML allows a sequence at the same indent as its
    parent mapping key). It ends at the next column-0 mapping key.
    """
    start = None
    for i, line in enumerate(lines):
        if _is_blank_or_comment(line) or _indent_of(line) != 0:
            continue
        if _is_seq_item(line):
            continue
        m = _HEADER_RE.match(_strip_yaml_comment(line).strip())
        if m and m.group(1) == key:
            start = i
            break
    if start is None:
        return None
    end = start + 1
    while end < len(lines):
        line = lines[end]
        if _is_blank_or_comment(line):
            end += 1
            continue
        if _indent_of(line) == 0 and not _is_seq_item(line):
            break
        end += 1
    while end > start + 1 and _is_blank_or_comment(lines[end - 1]):
        end -= 1
    return start, end


def _mapping_base_indent(lines: list[str], start: int, end: int, default: int = 2) -> int:
    """Indentation of the direct children of the mapping block at lines[start]."""
    for i in range(start + 1, end):
        line = lines[i]
        if _is_blank_or_comment(line):
            continue
        ind = _indent_of(line)
        if ind == 0 and _is_seq_item(line):
            return ind  # a sequence directly under a mapping key at column 0
        return ind
    return default


def _mapping_child_range(lines: list[str], start: int, end: int, base: int,
                         child_key: str) -> tuple[int, int] | None:
    """Find [first, last_content_end) of ``<base><child_key>:`` inside a mapping block."""
    for i in range(start + 1, end):
        line = lines[i]
        if _is_blank_or_comment(line) or _indent_of(line) != base:
            continue
        if _is_seq_item(line):
            continue
        sp = _split_key_line(line)
        if sp and sp[1] == child_key:
            j = i + 1
            last = i + 1
            while j < end:
                l2 = lines[j]
                if _is_blank_or_comment(l2):
                    j += 1
                    continue
                if _indent_of(l2) <= base:
                    break
                j += 1
                last = j
            return i, last
    return None


def _require_block_style_header(lines: list[str], start: int, key: str) -> tuple[str, bool]:
    """Validate the block's header line; return (raw_value, was_inline_empty)."""
    sp = _split_key_line(lines[start])
    if sp is None or sp[1] != key:
        raise WireError(f"internal error: expected a '{key}:' header line")
    val = sp[2]
    if not val or val in _EMPTY_COLLECTION:
        return val, bool(val)
    if val.startswith(("{", "[")):
        raise WireError(
            f"{key}: uses inline YAML ('{val[:60]}'). Expand it to block style, then re-run.")
    raise WireError(f"{key}: has an unexpected scalar value '{val[:60]}' (expected a block)")


def merge_mcp_servers(text: str, entry: dict) -> str:
    lines = text.splitlines()
    block = _top_block_range(lines, "mcp_servers")
    if block is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(["mcp_servers:"] + render_vault_child(entry, 2))
        return "\n".join(lines) + "\n"
    start, end = block
    val, inline_empty = _require_block_style_header(lines, start, "mcp_servers")
    base = 2
    if inline_empty:
        lines[start] = _rewrite_header(lines[start])
    else:
        base = _mapping_base_indent(lines, start, end, 2)
    child = render_vault_child(entry, base)
    existing = _mapping_child_range(lines, start, end, base, "vault")
    if existing is not None:
        lines = lines[:existing[0]] + child + lines[existing[1]:]
    else:
        lines = lines[:end] + child + lines[end:]
    return "\n".join(lines) + "\n"


def _set_mapping_keys(lines: list[str], start: int, end: int, base: int,
                      desired: dict[str, str], order: tuple[str, ...]) -> list[str]:
    """Update desired scalar keys in a mapping block in place; append missing ones.

    Existing keys not in ``desired`` keep their lines, children and comments
    completely untouched.
    """
    for k in order:
        if k not in desired:
            continue
        new_line = " " * base + f"{k}: {_q(desired[k])}"
        found = None
        for i in range(start + 1, end):
            line = lines[i]
            if _is_blank_or_comment(line) or _indent_of(line) != base or _is_seq_item(line):
                continue
            sp = _split_key_line(line)
            if sp and sp[1] == k:
                found = i
                break
        if found is not None:
            lines[found] = new_line
        else:
            lines.insert(end, new_line)
            end += 1
    return lines


def merge_model(text: str, model: dict) -> str:
    lines = text.splitlines()
    block = _top_block_range(lines, "model")
    if block is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(render_model_block(model, 0))
        return "\n".join(lines) + "\n"
    start, end = block
    val, inline_empty = _require_block_style_header(lines, start, "model")
    if inline_empty:
        lines[start] = _rewrite_header(lines[start])
        base = 2
    else:
        base = _mapping_base_indent(lines, start, end, 2)
        if base == 0:
            base = 2
    lines = _set_mapping_keys(lines, start, end, base, model,
                              ("default", "provider", "base_url", "api_key"))
    return "\n".join(lines) + "\n"


def _seq_item_ranges(lines: list[str], start: int, end: int, item_indent: int) -> list[list[int]]:
    """[first_line, content_end) for each sequence item at ``item_indent`` in the block."""
    items: list[list[int]] = []
    i = start + 1
    while i < end:
        line = lines[i]
        if _is_blank_or_comment(line):
            i += 1
            continue
        if _indent_of(line) == item_indent and _is_seq_item(line):
            j = i + 1
            last = i + 1
            while j < end:
                l2 = lines[j]
                if _is_blank_or_comment(l2):
                    j += 1
                    continue
                if _indent_of(l2) <= item_indent:
                    break
                j += 1
                last = j
            items.append([i, last])
            i = j
        else:
            i += 1
    return items


def _seq_item_fields(lines: list[str], s: int, e: int, item_indent: int):
    """Return (fields key->line index, field_indent, first_line_key) for an item."""
    code = _strip_yaml_comment(lines[s])
    rest = code.strip()[1:].strip()  # drop '-'
    field_indent = None
    for k in range(s + 1, e):
        l2 = lines[k]
        if _is_blank_or_comment(l2):
            continue
        ind = _indent_of(l2)
        if ind > item_indent:
            field_indent = ind
        break
    if field_indent is None:
        field_indent = item_indent + 2
    fields: dict[str, int] = {}
    first_key = None
    m = _HEADER_RE.match(rest)
    if m:
        first_key = m.group(1)
        fields[first_key] = s
    for k in range(s + 1, e):
        l2 = lines[k]
        if _is_blank_or_comment(l2) or _indent_of(l2) != field_indent:
            continue
        sp = _split_key_line(l2)
        if sp:
            fields.setdefault(sp[1], k)
    return fields, field_indent, first_key


def _seq_item_value(lines: list[str], fields: dict[str, int], s: int, key: str) -> str | None:
    if key not in fields:
        return None
    idx = fields[key]
    if idx == s:
        code = _strip_yaml_comment(lines[s]).strip()[1:].strip()
        m = _HEADER_RE.match(code)
        raw = m.group(2).strip() if m else ""
    else:
        sp = _split_key_line(lines[idx])
        raw = sp[2] if sp else ""
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1]
    return raw


def _seq_item_set(lines: list[str], s: int, e: int, item_indent: int, field_indent: int,
                  fields: dict[str, int], desired: dict[str, str],
                  order: tuple[str, ...]) -> list[str]:
    for k in order:
        if k not in desired:
            continue
        if k in fields:
            idx = fields[k]
            if idx == s:
                lines[s] = " " * item_indent + f"- {k}: {_q(desired[k])}"
            else:
                lines[idx] = " " * field_indent + f"{k}: {_q(desired[k])}"
        else:
            lines.insert(e, " " * field_indent + f"{k}: {_q(desired[k])}")
            e += 1
    return lines


def merge_custom_providers(text: str, entry: dict | None) -> str:
    if entry is None:
        return text
    lines = text.splitlines()
    block = _top_block_range(lines, "custom_providers")
    if block is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(["custom_providers:"] + render_custom_provider_entry(entry, 2))
        return "\n".join(lines) + "\n"
    start, end = block
    val, inline_empty = _require_block_style_header(lines, start, "custom_providers")
    if inline_empty:
        lines[start] = _rewrite_header(lines[start])
        item_indent = 2
    else:
        item_indent = None
        for i in range(start + 1, end):
            line = lines[i]
            if _is_blank_or_comment(line):
                continue
            if not _is_seq_item(line):
                raise WireError(
                    "custom_providers: is not a YAML list (expected '- name: ...' items)")
            item_indent = _indent_of(line)
            break
        if item_indent is None:
            item_indent = 2

    items = _seq_item_ranges(lines, start, end, item_indent)
    matched = None
    for s, e in items:
        fields, field_indent, _fk = _seq_item_fields(lines, s, e, item_indent)
        name = _seq_item_value(lines, fields, s, "name")
        if name == entry["name"]:
            matched = (s, e, fields, field_indent)
            break
    if matched is not None:
        s, e, fields, field_indent = matched
        lines = _seq_item_set(lines, s, e, item_indent, field_indent, fields, entry,
                              ("name", "base_url", "api_key", "model"))
    else:
        new_item = render_custom_provider_entry(entry, item_indent)
        lines = lines[:end] + new_item + lines[end:]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Verification of merged config text (PyYAML when available, stdlib subset parser otherwise)
# ---------------------------------------------------------------------------


class _YamlSubsetError(ValueError):
    pass


def _mini_parse_scalar(v: str):
    v = v.strip()
    if v == "{}":
        return {}
    if v == "[]":
        return []
    if v in ("null", "Null", "NULL", "~"):
        return None
    if v in ("true", "True", "TRUE"):
        return True
    if v in ("false", "False", "FALSE"):
        return False
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        inner = v[1:-1]
        if v[0] == '"':
            inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner
    return v


def _mini_yaml_load(text: str):
    """Tiny stdlib YAML-subset parser: mappings, block sequences, scalars, flow-empty.

    Used only to verify that a merged config.yaml still parses (and that keys
    were not duplicated or mis-indented) when PyYAML is not installed.
    """
    tokens: list[tuple[int, str, int]] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        stripped_left = raw.lstrip(" \t")
        if stripped_left and "\t" in raw[:len(raw) - len(stripped_left)]:
            raise _YamlSubsetError(f"tab in indentation at line {lineno}")
        code = _strip_yaml_comment(raw)
        if not code.strip():
            continue
        indent = len(code) - len(code.lstrip(" "))
        tokens.append((indent, code.strip(), lineno))
    if not tokens:
        return {}
    obj, idx = _mini_parse_block(tokens, 0, tokens[0][0])
    if idx != len(tokens):
        raise _YamlSubsetError(f"unexpected content at line {tokens[idx][2]}")
    return obj


def _mini_parse_block(tokens, i, indent):
    if _is_seq_item(tokens[i][1]):
        return _mini_parse_seq(tokens, i, indent)
    return _mini_parse_map(tokens, i, indent)


def _mini_parse_map(tokens, i, indent):
    out: dict = {}
    n = len(tokens)
    while i < n:
        ind, text, lineno = tokens[i]
        if ind < indent:
            break
        if ind > indent:
            raise _YamlSubsetError(f"unexpected indentation at line {lineno}")
        if _is_seq_item(text):
            raise _YamlSubsetError(f"list item where a mapping key was expected at line {lineno}")
        m = _HEADER_RE.match(text)
        if not m:
            raise _YamlSubsetError(f"expected 'key: value' at line {lineno}")
        key, val = m.group(1), m.group(2).strip()
        if key in out:
            raise _YamlSubsetError(f"duplicate key '{key}' at line {lineno}")
        if val in ("|", ">", "|-", ">-", "|+", ">+"):
            i += 1
            parts = []
            while i < n and tokens[i][0] > indent:
                parts.append(tokens[i][1])
                i += 1
            out[key] = "\n".join(parts)
            continue
        if val:
            out[key] = _mini_parse_scalar(val)
            i += 1
        else:
            i += 1
            if i < n and (tokens[i][0] > indent or
                          (tokens[i][0] == indent and _is_seq_item(tokens[i][1]))):
                sub_indent = tokens[i][0]
                out[key], i = _mini_parse_block(tokens, i, sub_indent)
            else:
                out[key] = None
    return out, i


def _mini_parse_seq(tokens, i, indent):
    out: list = []
    n = len(tokens)
    while i < n:
        ind, text, lineno = tokens[i]
        if ind < indent:
            break
        if ind > indent:
            raise _YamlSubsetError(f"unexpected indentation in list at line {lineno}")
        if not _is_seq_item(text):
            break
        rest = text[1:].strip()
        if not rest:
            i += 1
            if i < n and tokens[i][0] > indent:
                val, i = _mini_parse_block(tokens, i, tokens[i][0])
                out.append(val)
            else:
                out.append(None)
            continue
        if re.match(r"^[A-Za-z0-9_\-]+\s*:(\s|$)", rest):
            synth = [(indent + 2, rest, lineno)]
            j = i + 1
            while j < n and tokens[j][0] > indent:
                synth.append(tokens[j])
                j += 1
            val, consumed = _mini_parse_map(synth, 0, indent + 2)
            if consumed != len(synth):
                raise _YamlSubsetError(f"malformed list item at line {lineno}")
            out.append(val)
            i = j
            continue
        out.append(_mini_parse_scalar(rest))
        i += 1
    return out, i


def _parse_config_text(text: str):
    """Parse with PyYAML when importable, else the stdlib subset parser."""
    try:
        import yaml  # type: ignore
    except Exception:
        return _mini_yaml_load(text), "stdlib"
    return yaml.safe_load(text), "pyyaml"


def verify_yaml(text: str) -> str | None:
    """Return an error string if the text does not parse as YAML, else None."""
    try:
        _parse_config_text(text)
        return None
    except Exception as exc:
        return f"YAML does not parse: {exc}"


def _check_expected(merged_obj: dict, orig_obj: dict, expected: dict) -> str | None:
    mcp_env = expected.get("mcp_env")
    if mcp_env is not None:
        mcp_servers = merged_obj.get("mcp_servers")
        srv = mcp_servers.get("vault") if isinstance(mcp_servers, dict) else None
        if not isinstance(srv, dict):
            return "merged config.yaml is missing mcp_servers.vault"
        env = srv.get("env") if isinstance(srv.get("env"), dict) else None
        if env is None:
            return "mcp_servers.vault has no env mapping after merge"
        for k, v in mcp_env.items():
            if k not in env or str(env.get(k)) != str(v):
                return f"mcp_servers.vault.env.{k} does not match the blueprint after merge"
        if not isinstance(srv.get("args"), list):
            return "mcp_servers.vault.args is not a list after merge"

    model = expected.get("model")
    if model:
        mobj = merged_obj.get("model")
        if not isinstance(mobj, dict):
            return "model block is missing after merge"
        for k, v in model.items():
            if str(mobj.get(k)) != str(v):
                return f"model.{k} does not match the blueprint after merge"

    custom = expected.get("custom_provider")
    if custom:
        cps = merged_obj.get("custom_providers")
        if not isinstance(cps, list):
            return "custom_providers is not a list after merge"
        matches = [c for c in cps if isinstance(c, dict) and c.get("name") == custom["name"]]
        if len(matches) != 1:
            return f"custom_providers entry '{custom['name']}' is missing or duplicated"
        for k, v in custom.items():
            if str(matches[0].get(k)) != str(v):
                return f"custom_providers[{custom['name']}].{k} does not match the blueprint"

    # unrelated existing content must survive the merge
    if isinstance(orig_obj, dict):
        for k, v in orig_obj.items():
            if k not in merged_obj:
                return f"merge dropped top-level key '{k}'"
            if k == "mcp_servers" and isinstance(v, dict) and isinstance(merged_obj.get(k), dict):
                for sk, sv in v.items():
                    if sk == "vault":
                        continue
                    if merged_obj[k].get(sk) != sv:
                        return f"merge altered unrelated mcp_servers.{sk}"
            elif k == "model" and isinstance(v, dict) and isinstance(merged_obj.get(k), dict):
                desired_keys = set((model or {}).keys())
                for mk, mv in v.items():
                    if mk in desired_keys:
                        continue
                    if merged_obj[k].get(mk) != mv:
                        return f"merge altered unrelated model.{mk}"
            elif (k == "custom_providers" and isinstance(v, list)
                  and isinstance(merged_obj.get(k), list)):
                for c in v:
                    if not isinstance(c, dict):
                        continue
                    if custom and c.get("name") == custom["name"]:
                        continue
                    if c not in merged_obj[k]:
                        return "merge altered an unrelated custom_providers entry"
            else:
                if merged_obj.get(k) != v:
                    return f"merge altered unrelated top-level key '{k}'"
    return None


def verify_merged(original: str, merged: str, expected: dict) -> tuple[str | None, str | None]:
    """Verify a merge before it is written.

    Returns ``(error, hint)``; ``error`` is None when the merged text is safe to
    write. ``hint == "proposed"`` tells the caller to leave a
    ``config.yaml.proposed`` file for manual review instead of writing in place.
    """
    orig_obj: dict = {}
    if original.strip():
        try:
            parsed_orig, _parser = _parse_config_text(original)
        except Exception as exc:
            return (f"existing config.yaml is not valid YAML ({exc}); refusing to modify it",
                    "proposed")
        if not isinstance(parsed_orig, dict):
            return ("existing config.yaml is not a YAML mapping; refusing to modify it",
                    "proposed")
        orig_obj = parsed_orig
    try:
        merged_obj, _parser2 = _parse_config_text(merged)
    except Exception as exc:
        return (f"merged config.yaml does not parse as YAML ({exc})", "proposed")
    if not isinstance(merged_obj, dict):
        return ("merged config.yaml is not a YAML mapping", "proposed")
    err = _check_expected(merged_obj, orig_obj, expected)
    if err:
        return (err, "proposed")
    return (None, None)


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
        err = bp_mod.validate_cron_expr(expr)
        if err:
            raise WireError(f"cron.{role} is not a valid cron expression: {err}")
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


def _job_next_run(job: dict, spec: dict) -> str | None:
    """A valid upcoming next_run_at for the spec's schedule, else None."""
    cur = job.get("next_run_at")
    expr = spec["schedule"]
    if not isinstance(cur, str):
        return None
    parsed = None
    try:
        parsed = datetime.fromisoformat(cur.replace("Z", "+00:00"))
    except ValueError:
        parsed = None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
    now = datetime.now(timezone.utc)
    if parsed <= now:
        return None
    # the stored time must be one the cron expression can actually fire at
    cand = cron_next(expr, now=parsed - timedelta(minutes=1))
    if cand is None:
        return None
    try:
        if datetime.fromisoformat(cand) != parsed:
            return None
    except ValueError:
        return None
    return cur


def _job_is_correct(job: dict, spec: dict) -> bool:
    sched = job.get("schedule") or {}
    return (job.get("skill") == spec["skill"]
            and (job.get("skills") or []) == [spec["skill"]]
            and sched.get("kind") == "cron" and sched.get("expr") == spec["schedule"]
            and job.get("enabled", True) is True
            and job.get("state", "scheduled") != "paused"
            and bool(job.get("prompt"))
            and _job_next_run(job, spec) is not None)


def _update_job(job: dict, spec: dict) -> dict:
    """Bring an existing matching job to the desired state (enabled, scheduled, next run)."""
    updated = dict(job)
    updated["skills"] = [spec["skill"]]
    updated["skill"] = spec["skill"]
    if not updated.get("prompt"):
        updated["prompt"] = spec["prompt"]
    if not updated.get("name"):
        updated["name"] = spec["name"]
    sched = updated.get("schedule") or {}
    if not (sched.get("kind") == "cron" and sched.get("expr") == spec["schedule"]):
        updated["schedule"] = _job_schedule_obj(spec["schedule"])
        updated["schedule_display"] = spec["schedule"]
        updated["next_run_at"] = cron_next(spec["schedule"])
    if updated.get("enabled") is not True:
        updated["enabled"] = True
    if updated.get("state") in (None, "", "paused", "disabled", "stopped"):
        updated["state"] = "scheduled"
    if updated.get("paused_at") is not None:
        updated["paused_at"] = None
    if updated.get("paused_reason") is not None:
        updated["paused_reason"] = None
    if _job_next_run(updated, spec) is None:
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


def _is_within(path: Path, root: Path) -> bool:
    try:
        Path(path).relative_to(root)
        return True
    except ValueError:
        return False


def _effective_skills_dir(bp: dict, hermes_home: Path) -> Path:
    """Where the four skills go — always inside ``--hermes-home``.

    The target is ``--hermes-home/skills`` unless the blueprint names a
    ``skills_dir`` that resolves to a different location, in which case it is
    honoured ONLY when it still lies inside ``--hermes-home``. A blueprint
    skills_dir outside the hermes home being wired (e.g. a production path on a
    temp-HERMES_HOME run) is never written to — the run fails loudly instead.
    """
    raw = bp.get("agenthost", {}).get("skills_dir") or ""
    default = hermes_home / "skills"
    bp_home = Path(os.path.expanduser(bp.get("agenthost", {}).get("home") or "~/.hermes"))
    home_skills = bp_home / "skills"
    if not raw:
        return default
    cand_raw = Path(os.path.expanduser(raw))
    if cand_raw == home_skills:
        # the default relative to the blueprint's home: follow --hermes-home
        return default
    cand = cand_raw if cand_raw.is_absolute() else (hermes_home / cand_raw)
    cand = cand.resolve() if cand.is_absolute() else cand
    home_res = hermes_home.resolve()
    if cand == default.resolve() or _is_within(cand, home_res):
        return cand
    raise WireError(
        f"blueprint agenthost.skills_dir resolves to {cand}, outside --hermes-home "
        f"({home_res}); refusing to write skills outside the home being wired. "
        f"Use a skills_dir under the target hermes home or drop the custom path.")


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


def _compute_config(current: str, entry: dict, model: dict | None,
                    custom: dict | None) -> str:
    new_text = current
    if entry:
        new_text = merge_mcp_servers(new_text, entry)
    if model:
        new_text = merge_model(new_text, model)
    if custom:
        new_text = merge_custom_providers(new_text, custom)
    return new_text


def _expected_config_checks(entry: dict, model: dict | None,
                            custom: dict | None) -> dict:
    return {
        "mcp_env": dict(entry["env"]) if entry else None,
        "model": dict(model) if model else None,
        "custom_provider": dict(custom) if custom else None,
    }


def build_plan(bp: dict, repo: Path, hermes_home: Path,
               _warnings: list[str] | None = None) -> dict:
    _warnings = _warnings or []
    entry = desired_vault_entry(bp, repo)
    model = desired_model(bp)
    custom = desired_custom_provider(bp, repo)
    jobs = desired_cron_jobs(bp)
    config_path = hermes_home / "config.yaml"
    current = config_path.read_text(encoding="utf-8") if config_path.is_file() else ""

    new_text = _compute_config(current, entry, model, custom)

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
                     "enabled", "state", "next_run_at", "prompt", "deliver")},
        })

    verify_error, _hint = (None, None)
    if new_text != current or not config_path.is_file():
        verify_error, _hint = verify_merged(
            current, new_text, _expected_config_checks(entry, model, custom))

    return {
        "blueprint": {
            "mode": bp.get("mode"),
            "generated_from": bp.get("generated_from"),
            "storage": bp.get("storage", {}).get("provider"),
            "model": bp.get("model", {}).get("provider"),
            "agenthost": bp.get("agenthost", {}).get("provider"),
        },
        "warnings": ([w for w in (local_layout_warning(bp),) if w] +
                     list(_warnings)),
        "config": {
            "path": str(config_path),
            "would_change": new_text != current,
            "verify_error": verify_error,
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
    _w: list[str] = []
    plan = build_plan(bp, repo, hermes_home, _warnings=_w)
    hermes_home.mkdir(parents=True, exist_ok=True)
    actions: dict[str, list[dict] | dict] = {"config": {}, "skills": [], "cron": [], "env": {}}

    # ---- config.yaml ------------------------------------------------------
    config_path = hermes_home / "config.yaml"
    current = config_path.read_text(encoding="utf-8") if config_path.is_file() else ""
    entry = desired_vault_entry(bp, repo)
    model = desired_model(bp)
    custom = desired_custom_provider(bp, repo)
    new_text = _compute_config(current, entry, model, custom)
    if new_text != current or not config_path.is_file():
        error, hint = verify_merged(
            current, new_text, _expected_config_checks(entry, model, custom))
        if error:
            proposed = hermes_home / "config.yaml.proposed"
            proposed.write_text(new_text, encoding="utf-8")
            try:
                os.chmod(proposed, 0o600)
            except OSError:
                pass
            raise WireError(
                f"{error}. Nothing was written to {config_path}; the proposed merged content "
                f"is at {proposed} for manual review. Fix the mentioned shape (or the "
                f"existing config) and re-run apply.")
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
                raise WireError(f"{jobs_path} is not valid JSON: {exc}")
            if isinstance(raw, dict):
                data = dict(raw)
                jobs = list(data.get("jobs", []))
            elif isinstance(raw, list):
                data = {"jobs": []}
                jobs = list(raw)
            else:
                raise WireError(f"unexpected jobs.json shape in {jobs_path}")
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


def _check_home_guards(bp: dict, hermes_home: Path, allow_production: bool,
                       command: str) -> None:
    """Refuse dangerous / inconsistent --hermes-home targets."""
    real_home = Path("~/.hermes").expanduser().resolve()
    opt_in = allow_production or os.environ.get("SECOND_BRAIN_ALLOW_PRODUCTION_HOME") == "1"
    if hermes_home == real_home and not opt_in:
        raise WireError(
            f"refusing to {command} into the real ~/.hermes ({real_home}). Pass "
            "--allow-production-home (or set SECOND_BRAIN_ALLOW_PRODUCTION_HOME=1) if that "
            "is genuinely the intended agent home; for tests always use a temp --hermes-home.")

    bp_home_raw = (bp.get("agenthost") or {}).get("home")
    if isinstance(bp_home_raw, str) and bp_home_raw and bp_home_raw != "unknown":
        bp_home = Path(os.path.expanduser(bp_home_raw))
        try:
            bp_home_res = bp_home.resolve()
        except OSError:
            bp_home_res = bp_home
        if bp_home_res != hermes_home:
            raise WireError(
                f"--hermes-home ({hermes_home}) does not match blueprint agenthost.home "
                f"({bp_home_res}); they must point at the same directory (derive "
                "--hermes-home / HERMES_HOME from blueprint.agenthost.home).")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="wire a second-brain blueprint into a Hermes home")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "apply"):
        p = sub.add_parser(name)
        p.add_argument("blueprint")
        p.add_argument("--hermes-home", required=True,
                       help="target Hermes home directory (must match blueprint agenthost.home)")
        p.add_argument("--repo", help="second-brain repo dir (default: inferred)")
        p.add_argument("--allow-production-home", action="store_true",
                       help="permit wiring the real ~/.hermes (otherwise refused)")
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

    errors, _warnings = bp_mod.validate_blueprint(bp)
    if errors:
        for e in errors:
            print(f"error: {e}", file=sys.stderr)
        return 1

    repo = _repo_dir(args.repo)
    hermes_home = Path(args.hermes_home).expanduser().resolve()
    try:
        _check_home_guards(bp, hermes_home, args.allow_production_home, args.command)
        if args.command == "plan":
            _warn: list[str] = [f"{w}" for w in _warnings]
            print(json.dumps(build_plan(bp, repo, hermes_home, _warnings=_warn),
                             indent=2, sort_keys=True))
            return 0
        result = apply(bp, repo, hermes_home)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except WireError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
