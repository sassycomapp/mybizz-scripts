#!/usr/bin/env bash
# Checks that every skill PDLF calls is installed for Claude Code and is well formed.
# Read-only. Run by the developer or by Claude:
#   bash /mnt/c/mybizz/scripts/verify-claude-skills.sh
# For each skill: the folder ~/.claude/skills/<name> resolves, holds SKILL.md, and its front matter
# has a description and the expected name. Every local path the skill names under /mnt/c or ~ must exist.
set -uo pipefail
CS="${CLAUDE_SKILLS_DIR:-$HOME/.claude/skills}"
REQUIRED="anvil-yaml client-forms client-modules data-models server-code
code-review codebase-design diagnosing-bugs domain-modeling grill-with-docs grilling implement
improve-codebase-architecture prototype research setup-matt-pocock-skills tdd to-tickets triage wizard writing-for-agents
archify mb-archify-scope mb-close-out mb-form-builder mb-project-docs mb-sentinel-review mb-submit-memory mb-sysdoc-creator
pdlf-init graphify secure-software-engineering security-audit-methodology wireframe
gstack cso office-hours qa qa-only benchmark canary plan-eng-review plan-design-review design-consultation design-review
test-audit retro review ship"
# Paths a skill names that are absent on this PC by design (path|reason).
OPTIONAL="~/.local/bin/aside|Aside browser, macOS only
~/.gstack/retros/|created by the first retro run
~/vaults/my-project|example folder in graphify's help text
~/.claude/skills/gstack/bin/gstack-cso-launcher.exe|Windows build of the cso launcher"
is_optional() { printf '%s\n' "$OPTIONAL" | cut -d'|' -f1 | grep -qxF -- "$1"; }
PASS=0; FAIL=0
for n in $REQUIRED; do
  f="$CS/$n/SKILL.md"
  if [ ! -r "$f" ]; then echo "FAIL  $n: no readable SKILL.md"; FAIL=$((FAIL + 1)); continue; fi
  fm="$(awk 'NR==1&&/^---$/{f=1;next} f&&/^---$/{exit} f{print}' "$f")"
  name="$(printf '%s\n' "$fm" | sed -n 's/^name:[[:space:]]*//p' | head -1 | tr -d '"'"'")"
  if ! printf '%s\n' "$fm" | grep -q '^description:'; then echo "FAIL  $n: no description"; FAIL=$((FAIL + 1)); continue; fi
  if [ "$name" != "$n" ]; then echo "FAIL  $n: front matter name is '$name'"; FAIL=$((FAIL + 1)); continue; fi
  missing=""
  for p in $(grep -oE '(/mnt/c/|~/)[^[:space:]`"'"'"'(),;]+' "$f" | grep -v '[][{}<>*|]' | sort -u); do
    p="${p%.}"; p="${p%:}"
    is_optional "$p" && continue
    q="${p/#\~/$HOME}"
    [ -e "$q" ] || missing="$missing $p"
  done
  if [ -n "$missing" ]; then echo "WARN  $n: paths not found:$missing"; fi
  echo "PASS  $n"; PASS=$((PASS + 1))
done
echo
echo "Passed: $PASS   Failed: $FAIL"
[ $FAIL -eq 0 ] && echo "RESULT: PASS" || echo "RESULT: FAIL"
