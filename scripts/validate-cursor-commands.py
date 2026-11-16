#!/usr/bin/env python3
"""Validate .cursor/commands, matching skills/evals, and plugin manifest."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from eval_lib import (
    index_ship_gate_for,
    normalize_ship_gate_list,
    parse_cases_by_section,
    parse_ship_gate,
)

ROOT = Path(__file__).resolve().parents[1]
COMMANDS_DIR = ROOT / ".cursor" / "commands"
SKILLS_DIR = ROOT / ".cursor" / "skill-contracts"
SKILLS_STUB_DIR = ROOT / ".cursor" / "skills"
INDEX_PATH = ROOT / ".cursor" / "docs" / "COMMANDS_INDEX.md"
PLUGIN_MANIFEST = ROOT / ".cursor-plugin" / "plugin.json"
MARKETPLACE_MANIFEST = ROOT / ".cursor-plugin" / "marketplace.json"

PLUGIN_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")

EXPECTED_COMMANDS = 44
EXPECTED_SKILLS = 44
MIN_EVAL_CASES = 3

REQUIRED_SECTIONS = [
    "## Overview",
    "## Defaults",
    "## Steps",
    "## Anti-patterns",
    "## Examples",
    "## Maintainers",
]

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
FORBIDDEN_PATH_RE = re.compile(
    r"file://[^\s\`'\"]+|"
    r"emaraschio/dotfiles|github\.com/emaraschio/dotfiles|"
    r"/Users/[^/\s]+/code/emaraschio/dotfiles",
    re.IGNORECASE,
)

PORTABLE_DOC_SUFFIXES = {".md", ".mdc", ".yaml", ".yml"}
PORTABLE_DOC_FILES = ("README.md", "CONTRIBUTING.md")
PORTABLE_DOC_DIRS = (".cursor", "docs")

SECTION_TITLE_BULLET_RE = re.compile(r"^- \*\*(.+?)\.\*\*", re.MULTILINE)


def extract_markdown_section(text: str, heading: str) -> str | None:
    """Return body under ``## heading`` until the next ``## `` heading, or None."""
    m = re.search(rf"^## {re.escape(heading)}\n\n(.*?)(?=\n## |\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else None


def titled_rule_titles(section_body: str | None) -> list[str]:
    """Titles from ``- **Title.** ...`` bullets (Anti-patterns / titled Guardrails)."""
    if not section_body:
        return []
    return SECTION_TITLE_BULLET_RE.findall(section_body)


def parse_frontmatter(text: str) -> dict[str, str]:
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}
    data: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            data[k.strip()] = v.strip()
    return data


def count_case_headings(path: Path) -> int:
    text = path.read_text(encoding="utf-8")
    return len(re.findall(r"^###\s+", text, re.MULTILINE))


def scan_forbidden_paths(root: Path) -> list[str]:
    errors: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix not in PORTABLE_DOC_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if FORBIDDEN_PATH_RE.search(text):
            errors.append(
                f"{path}: contains non-portable reference "
                "(file://, private dotfiles URL, or absolute dotfiles path)"
            )
    return errors


def validate_plugin_manifest() -> list[str]:
    errors: list[str] = []
    if not PLUGIN_MANIFEST.is_file():
        errors.append(f"{PLUGIN_MANIFEST}: missing plugin manifest")
        return errors

    try:
        data = json.loads(PLUGIN_MANIFEST.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f"{PLUGIN_MANIFEST}: invalid JSON ({exc})")
        return errors

    if not isinstance(data, dict):
        errors.append(f"{PLUGIN_MANIFEST}: root must be a JSON object")
        return errors

    name = data.get("name")
    if not isinstance(name, str) or not name:
        errors.append(f"{PLUGIN_MANIFEST}: missing required field 'name'")
    elif not PLUGIN_NAME_RE.match(name):
        errors.append(
            f"{PLUGIN_MANIFEST}: name '{name}' must be lowercase kebab-case"
        )
    elif name != "cursor-commands":
        errors.append(
            f"{PLUGIN_MANIFEST}: name must be 'cursor-commands', got '{name}'"
        )

    version = data.get("version")
    if version is not None:
        if not isinstance(version, str) or not SEMVER_RE.match(version):
            errors.append(f"{PLUGIN_MANIFEST}: version must be semver, got '{version}'")

    commands_rel = data.get("commands")
    if commands_rel is None:
        errors.append(f"{PLUGIN_MANIFEST}: missing required field 'commands'")
    elif not isinstance(commands_rel, str):
        errors.append(f"{PLUGIN_MANIFEST}: 'commands' must be a string path")
    elif commands_rel.startswith("/") or ".." in Path(commands_rel).parts:
        errors.append(f"{PLUGIN_MANIFEST}: 'commands' path must be relative: {commands_rel}")
    elif not (ROOT / commands_rel).is_dir():
        errors.append(f"{PLUGIN_MANIFEST}: 'commands' path missing: {commands_rel}")

    skills_rel = data.get("skills")
    if skills_rel is not None:
        errors.append(
            f"{PLUGIN_MANIFEST}: remove 'skills' (catalog bodies live in skillContracts; "
            "indexing .cursor/skills duplicates slash commands in the / menu)"
        )

    contracts_rel = data.get("skillContracts")
    if contracts_rel is None:
        errors.append(f"{PLUGIN_MANIFEST}: missing required field 'skillContracts'")
    elif not isinstance(contracts_rel, str):
        errors.append(f"{PLUGIN_MANIFEST}: 'skillContracts' must be a string path")
    elif contracts_rel.startswith("/") or ".." in Path(contracts_rel).parts:
        errors.append(
            f"{PLUGIN_MANIFEST}: 'skillContracts' path must be relative: {contracts_rel}"
        )
    elif not (ROOT / contracts_rel).is_dir():
        errors.append(f"{PLUGIN_MANIFEST}: 'skillContracts' path missing: {contracts_rel}")

    description = data.get("description")
    if not isinstance(description, str) or not description.strip():
        errors.append(f"{PLUGIN_MANIFEST}: missing or empty 'description'")

    return errors


def resolve_plugin_source(source: str) -> Path:
    normalized = source.strip()
    if normalized in (".", "./"):
        return ROOT
    return (ROOT / normalized).resolve()


def validate_marketplace_manifest() -> list[str]:
    errors: list[str] = []
    if not MARKETPLACE_MANIFEST.is_file():
        errors.append(f"{MARKETPLACE_MANIFEST}: missing marketplace manifest")
        return errors

    try:
        data = json.loads(MARKETPLACE_MANIFEST.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f"{MARKETPLACE_MANIFEST}: invalid JSON ({exc})")
        return errors

    if not isinstance(data, dict):
        errors.append(f"{MARKETPLACE_MANIFEST}: root must be a JSON object")
        return errors

    name = data.get("name")
    if not isinstance(name, str) or not name:
        errors.append(f"{MARKETPLACE_MANIFEST}: missing required field 'name'")
    elif not PLUGIN_NAME_RE.match(name):
        errors.append(
            f"{MARKETPLACE_MANIFEST}: name '{name}' must be lowercase kebab-case"
        )

    owner = data.get("owner")
    if not isinstance(owner, dict) or not isinstance(owner.get("name"), str) or not owner.get("name"):
        errors.append(f"{MARKETPLACE_MANIFEST}: missing owner.name")

    plugins = data.get("plugins")
    if not isinstance(plugins, list) or not plugins:
        errors.append(f"{MARKETPLACE_MANIFEST}: plugins must be a non-empty array")
        return errors

    for index, entry in enumerate(plugins):
        label = f"{MARKETPLACE_MANIFEST}: plugins[{index}]"
        if not isinstance(entry, dict):
            errors.append(f"{label}: must be an object")
            continue
        plugin_name = entry.get("name")
        source = entry.get("source")
        if not isinstance(plugin_name, str) or not plugin_name:
            errors.append(f"{label}: missing name")
            continue
        if not isinstance(source, str) or not source.strip():
            errors.append(f"{label}: missing source")
            continue
        if source.startswith("/") or ".." in Path(source).parts:
            errors.append(f"{label}: source must be relative: {source}")
            continue
        plugin_root = resolve_plugin_source(source)
        if not plugin_root.is_dir():
            errors.append(f"{label}: source path missing: {source}")
            continue
        if (plugin_root / ".git").exists():
            errors.append(
                f"{label}: source must not include .git; use plugin/ package directory"
            )
        plugin_json = plugin_root / ".cursor-plugin" / "plugin.json"
        if not plugin_json.is_file():
            errors.append(f"{label}: no plugin manifest at {plugin_json.relative_to(ROOT)}")
            continue
        try:
            plugin_data = json.loads(plugin_json.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{label}: plugin manifest invalid JSON ({exc})")
            continue
        manifest_name = plugin_data.get("name")
        if manifest_name != plugin_name:
            errors.append(
                f"{label}: name '{plugin_name}' does not match plugin.json name '{manifest_name}'"
            )

    return errors


def scan_portable_docs() -> list[str]:
    errors: list[str] = []
    for dirname in PORTABLE_DOC_DIRS:
        errors.extend(scan_forbidden_paths(ROOT / dirname))
    for filename in PORTABLE_DOC_FILES:
        path = ROOT / filename
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            if FORBIDDEN_PATH_RE.search(text):
                errors.append(
                    f"{path}: contains non-portable reference "
                    "(file://, private dotfiles URL, or absolute dotfiles path)"
                )
    return errors


PLUGIN_ROOT = ROOT / "plugin"
# Mirrors sync-plugin-package.sh: merge-open-prs host profiles stay out of the
# package, except the generic template and its README.
PLUGIN_PROFILES_DIR = "merge-open-prs/profiles/"
PLUGIN_PROFILES_KEPT = {"merge-open-prs/profiles/_template.yaml", "merge-open-prs/profiles/README.md"}


def _tree_files(root: Path) -> dict[str, bytes]:
    if not root.is_dir():
        return {}
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _diff_trees(name: str, want: dict[str, bytes], have: dict[str, bytes]) -> list[str]:
    drift = [f"{name}/{rel} missing" for rel in sorted(want.keys() - have.keys())]
    drift += [f"{name}/{rel} extra" for rel in sorted(have.keys() - want.keys())]
    drift += [f"{name}/{rel} differs" for rel in sorted(want.keys() & have.keys()) if want[rel] != have[rel]]
    return drift


def plugin_package_drift() -> list[str]:
    """What sync-plugin-package.sh would change in plugin/, compared by content.

    In Python rather than through the script's --check, which needs bash and rsync
    (neither runs on a stock Windows) and compares sizes and times, not content."""
    commands = _tree_files(COMMANDS_DIR)
    contracts = {
        rel: data
        for rel, data in _tree_files(SKILLS_DIR).items()
        if not rel.startswith(PLUGIN_PROFILES_DIR) or rel in PLUGIN_PROFILES_KEPT
    }
    drift = _diff_trees("plugin/.cursor/commands", commands, _tree_files(PLUGIN_ROOT / ".cursor" / "commands"))
    drift += _diff_trees(
        "plugin/.cursor/skill-contracts", contracts, _tree_files(PLUGIN_ROOT / ".cursor" / "skill-contracts")
    )
    if (PLUGIN_ROOT / ".cursor" / "skills").exists():
        drift.append("plugin/.cursor/skills extra")
    packaged = PLUGIN_ROOT / ".cursor-plugin" / "plugin.json"
    if not packaged.is_file() or packaged.read_bytes() != PLUGIN_MANIFEST.read_bytes():
        drift.append("plugin/.cursor-plugin/plugin.json differs")
    return drift


def main() -> int:
    errors: list[str] = []
    check_script = ROOT / "scripts" / "check_forbidden_org_strings.py"
    import subprocess

    if subprocess.run([sys.executable, str(check_script)], check=False).returncode != 0:
        return 1
    errors.extend(scan_portable_docs())
    errors.extend(validate_plugin_manifest())
    errors.extend(validate_marketplace_manifest())

    drift = plugin_package_drift()
    if drift:
        errors.append(
            "plugin/ package out of sync; run ./scripts/sync-plugin-package.sh ("
            + ", ".join(drift[:5])
            + (", ..." if len(drift) > 5 else "")
            + ")"
        )

    command_files = sorted(COMMANDS_DIR.glob("*.md"))
    if len(command_files) != EXPECTED_COMMANDS:
        errors.append(f"expected {EXPECTED_COMMANDS} commands, found {len(command_files)}")

    skill_dirs = sorted(d for d in SKILLS_DIR.iterdir() if d.is_dir())
    if len(skill_dirs) != EXPECTED_SKILLS:
        errors.append(f"expected {EXPECTED_SKILLS} skill-contract dirs, found {len(skill_dirs)}")

    if SKILLS_STUB_DIR.is_dir():
        for child in SKILLS_STUB_DIR.iterdir():
            if child.is_dir() and (child / "SKILL.md").is_file():
                errors.append(
                    f"{child}: catalog SKILL.md must live under .cursor/skill-contracts/, "
                    "not .cursor/skills/ (duplicates slash commands in the / menu)"
                )

    names: list[str] = []
    for path in command_files:
        name = path.stem
        names.append(name)
        text = path.read_text(encoding="utf-8")
        fm = parse_frontmatter(text)
        if not fm:
            errors.append(f"{path}: missing YAML frontmatter")
            continue
        if fm.get("name") != name:
            errors.append(f"{path}: frontmatter name '{fm.get('name')}' != filename")
        if fm.get("requires_skill") != "true":
            errors.append(f"{path}: requires_skill must be true")

        m = FRONTMATTER_RE.match(text)
        if m:
            block = m.group(1)
            path_match = re.search(r"path:\s*(.+)", block)
            if path_match:
                eval_rel = path_match.group(1).strip()
                eval_full = ROOT / eval_rel
                if not eval_full.exists():
                    errors.append(f"{path}: eval path missing: {eval_rel}")
            else:
                errors.append(f"{path}: eval.path missing in frontmatter")

        for sec in REQUIRED_SECTIONS:
            if sec not in text:
                errors.append(f"{path}: missing section {sec}")

        skill_md = SKILLS_DIR / name / "SKILL.md"
        if not skill_md.exists():
            errors.append(f"{path}: missing skill {skill_md}")
        else:
            skill_text = skill_md.read_text(encoding="utf-8")
            anti_titles = titled_rule_titles(
                extract_markdown_section(text, "Anti-patterns")
            )
            guard_titles = titled_rule_titles(
                extract_markdown_section(skill_text, "Guardrails")
            )
            # Titled Guardrails must match Anti-pattern titles (single-source
            # teaching form lives in the command). Untitled Guardrails
            # (legacy short bullets) are grandfathered until a catalog-wide pass.
            if guard_titles:
                if set(guard_titles) != set(anti_titles):
                    only_cmd = sorted(set(anti_titles) - set(guard_titles))
                    only_skill = sorted(set(guard_titles) - set(anti_titles))
                    detail = []
                    if only_cmd:
                        detail.append(f"only in Anti-patterns: {only_cmd}")
                    if only_skill:
                        detail.append(f"only in Guardrails: {only_skill}")
                    errors.append(
                        f"{path}: guardrail_title_mismatch — "
                        + "; ".join(detail)
                    )
                elif guard_titles != anti_titles:
                    errors.append(
                        f"{path}: guardrail_title_order_mismatch — "
                        "Guardrails titles must follow Anti-patterns order"
                    )

        if "SKILL.md" not in text:
            errors.append(f"{path}: Steps must reference SKILL.md")
        user_contract = f"~/.cursor/skill-contracts/{name}/SKILL.md"
        if user_contract not in text:
            errors.append(f"{path}: Steps must include user install fallback {user_contract}")

        eval_cases = SKILLS_DIR / name / "eval" / "cases.md"
        eval_readme = SKILLS_DIR / name / "eval" / "README.md"
        if not eval_cases.exists():
            errors.append(f"{path}: missing {eval_cases}")
        elif count_case_headings(eval_cases) < MIN_EVAL_CASES:
            errors.append(f"{eval_cases}: fewer than {MIN_EVAL_CASES} case headings (###)")
        if not eval_readme.exists():
            errors.append(f"{path}: missing {eval_readme}")

        gate_ids = parse_ship_gate(text)
        if not gate_ids:
            errors.append(f"{path}: eval.ship_gate missing or empty")
        elif eval_cases.exists():
            cases_text = eval_cases.read_text(encoding="utf-8")
            by_section = parse_cases_by_section(cases_text)
            for sec in gate_ids:
                if sec not in by_section:
                    errors.append(
                        f"{path}: missing_section — no ## Section {sec} in cases.md"
                    )
                elif not by_section[sec]:
                    errors.append(
                        f"{path}: missing_case — Section {sec} has no ### cases"
                    )

        index_gate = index_ship_gate_for(name)
        if index_gate is not None and gate_ids:
            index_ids = [
                s.strip()
                for s in re.split(r",\s*", index_gate.replace("—", "").strip())
                if s.strip()
            ]
            if normalize_ship_gate_list(index_ids) != normalize_ship_gate_list(gate_ids):
                errors.append(
                    f"{path}: index_ship_gate_mismatch — index '{index_gate}' "
                    f"!= frontmatter '{', '.join(gate_ids)}'"
                )

    for skill_dir in skill_dirs:
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            errors.append(f"{skill_dir}: missing SKILL.md")
            continue
        skill_fm = parse_frontmatter(skill_md.read_text(encoding="utf-8"))
        if skill_fm.get("user-invocable") != "false":
            errors.append(
                f"{skill_md}: user-invocable must be false (paired slash command owns / menu entry)"
            )

    if INDEX_PATH.exists():
        index_text = INDEX_PATH.read_text(encoding="utf-8")
        for name in names:
            if f"| `{name}` |" not in index_text:
                errors.append(f"COMMANDS_INDEX.md: missing row for {name}")
    else:
        errors.append("COMMANDS_INDEX.md not found")

    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1

    print(
        f"OK: validated {len(command_files)} commands, "
        f"{len(skill_dirs)} skills, plugin and marketplace manifests"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
