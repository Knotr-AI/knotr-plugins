#!/usr/bin/env python3
"""Validate marketplace manifests, MCP config, and skill layout for CI and local runs."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MCP_URL = "https://knotr.ai/mcp/v1"
EXPECTED_SKILLS = [
    "use-knotr-artifacts",
    "use-knotr-knowledge",
    "use-knotr-skills",
    "use-knotr-style",
]
FORBIDDEN_IN_COMMIT = ("test_credentials", "reviewer_instructions")
CONNECT_VERSION_PATHS = (
    ("cursor marketplace metadata", ROOT / ".cursor-plugin/marketplace.json", ("metadata", "version")),
    (
        "cursor marketplace plugin",
        ROOT / ".cursor-plugin/marketplace.json",
        ("plugins", 0, "version"),
    ),
    ("claude marketplace", ROOT / ".claude-plugin/marketplace.json", ("version",)),
    (
        "claude marketplace plugin",
        ROOT / ".claude-plugin/marketplace.json",
        ("plugins", 0, "version"),
    ),
    ("knotr-connect cursor plugin", ROOT / "knotr-connect/.cursor-plugin/plugin.json", ("version",)),
    ("knotr-connect claude plugin", ROOT / "knotr-connect/.claude-plugin/plugin.json", ("version",)),
)
JSON_MANIFESTS = (
    ROOT / ".cursor-plugin/marketplace.json",
    ROOT / ".claude-plugin/marketplace.json",
    ROOT / "knotr-connect/.cursor-plugin/plugin.json",
    ROOT / "knotr-connect/.claude-plugin/plugin.json",
    ROOT / "knotr-connect/mcp.json",
    ROOT / "knotr-connect/.mcp.json",
    ROOT / "knotr/mcp.json",
    ROOT / "knotr/plugin.json",
)


def die(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


def load_json(path: Path) -> object:
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        die(f"{path.relative_to(ROOT)}: invalid JSON ({exc})")
    except OSError as exc:
        die(f"{path.relative_to(ROOT)}: cannot read ({exc})")
    return None  # unreachable


def dig(data: object, keys: tuple[str | int, ...]) -> object:
    current = data
    for key in keys:
        if isinstance(current, dict) and isinstance(key, str):
            if key not in current:
                die(f"missing key {'.'.join(str(k) for k in keys)}")
            current = current[key]
        elif isinstance(current, list) and isinstance(key, int):
            if key >= len(current):
                die(f"missing index {key} in path {keys}")
            current = current[key]
        else:
            die(f"invalid path {keys}")
    return current


def check_connect_versions() -> None:
    versions: list[str] = []
    for label, path, key_path in CONNECT_VERSION_PATHS:
        if not path.is_file():
            die(f"{path.relative_to(ROOT)}: missing file for {label}")
        data = load_json(path)
        version = dig(data, key_path)
        if not isinstance(version, str) or not version.strip():
            die(f"{label}: version must be a non-empty string")
        versions.append(version)
    if len(set(versions)) != 1:
        die(f"Knotr Connect versions differ: {dict(zip([l for l, _, _ in CONNECT_VERSION_PATHS], versions))}")


def check_mcp() -> None:
    knotr_mcp = load_json(ROOT / "knotr/mcp.json")
    if not isinstance(knotr_mcp, dict):
        die("knotr/mcp.json must be an object")
    server = dig(knotr_mcp, ("mcpServers", "knotr"))
    if not isinstance(server, dict):
        die("knotr/mcp.json: mcpServers.knotr must be an object")
    if server.get("type") != "streamable-http" or server.get("url") != MCP_URL:
        die("knotr/mcp.json must use streamable-http and https://knotr.ai/mcp/v1")
    if "headers" in server:
        die("knotr/mcp.json must not include headers")

    cursor_mcp = load_json(ROOT / "knotr-connect/mcp.json")
    if not isinstance(cursor_mcp, dict):
        die("knotr-connect/mcp.json must be an object")
    cursor_server = dig(cursor_mcp, ("mcpServers", "knotr"))
    if cursor_server.get("url") != MCP_URL:
        die("knotr-connect/mcp.json must point knotr at https://knotr.ai/mcp/v1")

    claude_mcp = load_json(ROOT / "knotr-connect/.mcp.json")
    if not isinstance(claude_mcp, dict):
        die("knotr-connect/.mcp.json must be an object")
    claude_server = dig(claude_mcp, ("mcpServers", "knotr"))
    if claude_server.get("type") != "http" or claude_server.get("url") != MCP_URL:
        die("knotr-connect/.mcp.json must use type http and https://knotr.ai/mcp/v1")


def check_committed_openai_plugin() -> None:
    plugin = load_json(ROOT / "knotr/plugin.json")
    if not isinstance(plugin, dict):
        die("knotr/plugin.json must be an object")
    packed = json.dumps(plugin)
    for token in FORBIDDEN_IN_COMMIT:
        if token in packed:
            die(f"knotr/plugin.json must not include {token} in git")
    openai = plugin.get("extensions", {}).get("com.openai", {})
    review = openai.get("review", {}) if isinstance(openai, dict) else {}
    if isinstance(review, dict) and "demo_recording_url" in review:
        die("knotr/plugin.json must not commit review.demo_recording_url (use plugin.local.json or CI env)")


def parse_skill_frontmatter_name(text: str) -> str | None:
    if not text.startswith("---"):
        return None
    match = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    if not match:
        return None
    block = match.group(1)
    for line in block.splitlines():
        if line.startswith("name:"):
            return line.split(":", 1)[1].strip()
    return None


def check_skills() -> None:
    connect_skills = ROOT / "knotr-connect/skills"
    knotr_skills = ROOT / "knotr/skills"
    for name in EXPECTED_SKILLS:
        skill_dir = connect_skills / name
        if not skill_dir.is_dir():
            die(f"knotr-connect/skills/{name}: missing directory")
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            die(f"knotr-connect/skills/{name}/SKILL.md: missing")

        link = knotr_skills / name
        if not link.is_symlink():
            die(f"knotr/skills/{name}: must be a symlink to knotr-connect")
        if not link.resolve().samefile(skill_dir.resolve()):
            die(f"knotr/skills/{name}: symlink target must be knotr-connect/skills/{name}")

        frontmatter_name = parse_skill_frontmatter_name(skill_md.read_text())
        if frontmatter_name != name:
            die(f"knotr-connect/skills/{name}/SKILL.md: frontmatter name must be {name!r}, got {frontmatter_name!r}")

    extra = sorted(
        p.name
        for p in connect_skills.iterdir()
        if p.is_dir() and p.name not in EXPECTED_SKILLS
    )
    if extra:
        die(f"unexpected skill directories under knotr-connect/skills: {extra}")

    logo_link = ROOT / "knotr/assets/logo.png"
    logo_src = ROOT / "knotr-connect/assets/logo.png"
    if not logo_link.is_symlink() or not logo_link.resolve().samefile(logo_src):
        die("knotr/assets/logo.png must symlink to knotr-connect/assets/logo.png")


def check_commands() -> None:
    commands = ROOT / "knotr-connect/commands"
    if not commands.is_dir():
        die("knotr-connect/commands: missing directory")
    md_files = sorted(commands.glob("*.md"))
    if not md_files:
        die("knotr-connect/commands: expected at least one .md command")
    for path in md_files:
        if path.stat().st_size == 0:
            die(f"{path.relative_to(ROOT)}: empty file")


def main() -> None:
    for path in JSON_MANIFESTS:
        if not path.is_file():
            die(f"{path.relative_to(ROOT)}: missing")
        load_json(path)

    check_connect_versions()
    check_mcp()
    check_committed_openai_plugin()
    check_skills()
    check_commands()
    print("All manifest checks passed.")


if __name__ == "__main__":
    main()