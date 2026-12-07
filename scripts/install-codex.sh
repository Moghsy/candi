#!/usr/bin/env bash
# Install candi for Codex: the flashcards and study-notes skills plus the candi MCP server.
# Idempotent: re-running updates the skills and leaves an existing server entry alone.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
codex_home="${CODEX_HOME:-$HOME/.codex}"
config="$codex_home/config.toml"

for skill in flashcards study-notes; do
  mkdir -p "$codex_home/skills/$skill"
  cp "$root/skills/$skill/SKILL.md" "$codex_home/skills/$skill/SKILL.md"
  echo "skill installed: $codex_home/skills/$skill/SKILL.md"
done

touch "$config"
if grep -q '^\[mcp_servers\.candi\]' "$config"; then
  echo "candi already in $config; left unchanged"
else
  cp "$config" "$config.bak-candi"
  printf '\n[mcp_servers.candi]\ncommand = "python3"\nargs = ["%s/server/candi_server.py"]\n' "$root" >> "$config"
  echo "candi added to $config (backup: $config.bak-candi)"
fi
