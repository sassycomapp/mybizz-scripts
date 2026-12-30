#!/usr/bin/env bash
# Makes every Mybizz skill available to Claude Code, from the one installed copy each skill already has.
# Run by the developer in the WSL terminal, never by an agent. Safe to run again: it only adds what is missing.
#   bash /mnt/c/mybizz/scripts/install-claude-skills.sh
# What it does:
#   1. Links each skill folder of ~/.agents/skills into ~/.claude/skills (Matt Pocock's and Anvil's skills).
#   2. Links the Mybizz, PDLF, Archify and security skills of ~/.config/opencode/skills into ~/.claude/skills,
#      so OpenCode and Claude Code read the same installed copy, which commit-all.sh keeps up to date.
#   3. Copies graphify's own Claude Code skill from its installed package (graphify's installer is not used,
#      because it also writes into ~/.claude/CLAUDE.md).
#   4. Installs gstack for Claude Code with gstack's own setup, with every settings.json hook switched off.
#   5. Proves ~/.claude/settings.json and ~/.claude/CLAUDE.md are unchanged.
set -uo pipefail

CS="$HOME/.claude/skills"
mkdir -p "$CS"
sum() { [ -f "$1" ] && sha256sum "$1" | cut -d' ' -f1 || echo "absent"; }
SET_BEFORE=$(sum "$HOME/.claude/settings.json"); MD_BEFORE=$(sum "$HOME/.claude/CLAUDE.md")
ADDED=0; KEPT=0; FAILED=0

link() { # link <name> <target folder>
  local name="$1" target="$2"
  if [ ! -f "$target/SKILL.md" ]; then echo "   FAILED  $name: no SKILL.md in $target"; FAILED=$((FAILED + 1)); return; fi
  if [ -e "$CS/$name" ] || [ -L "$CS/$name" ]; then echo "   kept    $name (already present)"; KEPT=$((KEPT + 1)); return; fi
  ln -s "$target" "$CS/$name" && { echo "   linked  $name -> $target"; ADDED=$((ADDED + 1)); }
}

echo "1. Matt Pocock and Anvil skills (~/.agents/skills)"
for d in "$HOME"/.agents/skills/*/; do
  n="$(basename "$d")"; link "$n" "$(readlink -f "$d")"
done

echo "2. Mybizz, PDLF, Archify and security skills (~/.config/opencode/skills)"
for n in archify pdlf-init secure-software-engineering security-audit-methodology \
         mb-archify-scope mb-close-out mb-compile-rules mb-form-builder mb-memory-system-diagnostic \
         mb-project-docs mb-sentinel-review mb-submit-memory mb-sysdoc-creator \
         mb-catalogue mb-extract mb-map-keeper; do
  link "$n" "$HOME/.config/opencode/skills/$n"
done

echo "3. graphify (from its installed package)"
GP="$(python3 -c 'import graphify, os; print(os.path.dirname(graphify.__file__))' 2>/dev/null)"
if [ -z "$GP" ] || [ ! -f "$GP/skill.md" ]; then echo "   FAILED  graphify: package not found"; FAILED=$((FAILED + 1));
elif [ -e "$CS/graphify" ]; then echo "   kept    graphify (already present)"; KEPT=$((KEPT + 1));
else
  mkdir -p "$CS/graphify" && cp -r "$GP/skills/claude/references" "$CS/graphify/" && cp "$GP/skill.md" "$CS/graphify/SKILL.md" \
    && graphify --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1 > "$CS/graphify/.graphify_version" \
    && { echo "   copied  graphify"; ADDED=$((ADDED + 1)); } || { echo "   FAILED  graphify copy"; FAILED=$((FAILED + 1)); }
fi

echo "4. gstack (gstack's own setup, host claude, no hooks)"
if (cd /mnt/c/mybizz/gstack && ./setup --host claude --no-team --no-plan-tune-hooks --no-timeline-stop-hook); then
  echo "   gstack setup finished"
else
  echo "   FAILED  gstack setup (read its message above)"; FAILED=$((FAILED + 1))
fi

echo "5. Controls unchanged"
SET_AFTER=$(sum "$HOME/.claude/settings.json"); MD_AFTER=$(sum "$HOME/.claude/CLAUDE.md")
if [ "$SET_BEFORE" = "$SET_AFTER" ] && [ "$MD_BEFORE" = "$MD_AFTER" ]; then
  echo "   settings.json and CLAUDE.md unchanged"
else
  echo "   FAILED  ~/.claude/settings.json or ~/.claude/CLAUDE.md changed: stop and tell Claude"; FAILED=$((FAILED + 1))
fi

echo
echo "Linked or copied: $ADDED   Already present: $KEPT   Failed: $FAILED"
[ $FAILED -eq 0 ] && echo "RESULT: PASS" || echo "RESULT: FAIL"
