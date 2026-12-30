#!/usr/bin/env bash
# Puts agents of the Agency in place, with PDLF's own skills. Run by the developer, never by an agent.
#   bash /mnt/c/mybizz/scripts/install-agency.sh DRAFTS
# DRAFTS is a folder with the agent files Claude prepared, {name}.md, and a commit-all.sh when that changes too.
# Safe to run again. It removes nothing, and changes no other agent, skill or setting.
set -uo pipefail
DRAFTS="${1:-}"
AGENTS="${AGENTS:-/mnt/c/mybizz/scripts/agents}"
INSTALLED="${INSTALLED:-/home/dev-p/.claude/agents}"
SOURCE="${SOURCE:-/mnt/c/pdlf/pdlf-library/skills-local}"
SKILLS="${SKILLS:-/home/dev-p/.config/opencode/skills}"
LINKS="${LINKS:-/home/dev-p/.claude/skills}"
SCRIPTS="${SCRIPTS:-/mnt/c/mybizz/scripts}"
FAILED=0
[ -d "$DRAFTS" ] || { echo "STOP: no such folder: '$DRAFTS'"; exit 1; }
result() { if [ "$1" = 0 ]; then echo "   in place  $2"; else echo "   FAILED    $2"; FAILED=1; fi; }

echo "Agents"
for draft in "$DRAFTS"/*.md; do
  [ -f "$draft" ] || continue
  name="$(basename "$draft" .md)"
  case "$name" in
    controller|orchestrator|librarian|qc) ;;
    *) echo "   FAILED    $name is not an agent of the Agency"; FAILED=1; continue ;;
  esac
  mkdir -p "$INSTALLED"
  cp "$draft" "$AGENTS/$name.md" && cp "$AGENTS/$name.md" "$INSTALLED/$name.md" && cmp -s "$draft" "$INSTALLED/$name.md"
  result $? "$name"
done

echo "Skills"
for source in "$SOURCE"/*/SKILL.md; do
  name="$(basename "$(dirname "$source")")"
  mkdir -p "$SKILLS/$name" && cp "$source" "$SKILLS/$name/SKILL.md"
  [ -e "$LINKS/$name" ] || [ -L "$LINKS/$name" ] || ln -s "$SKILLS/$name" "$LINKS/$name"
  cmp -s "$source" "$LINKS/$name/SKILL.md"
  result $? "$name"
done

if [ -f "$DRAFTS/commit-all.sh" ]; then
  echo "Program"
  bash -n "$DRAFTS/commit-all.sh" && cp "$DRAFTS/commit-all.sh" "$SCRIPTS/commit-all.sh" \
    && cmp -s "$DRAFTS/commit-all.sh" "$SCRIPTS/commit-all.sh"
  result $? "commit-all.sh"
fi

if [ $FAILED = 0 ]; then echo "ALL IN PLACE"; else echo "SOMETHING FAILED: paste this to Claude"; exit 1; fi
