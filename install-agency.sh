#!/usr/bin/env bash
# Puts the Agency in place: its agents, PDLF's own skills, the control programs, the Cupcake rules, the settings.
# Run by the developer, never by an agent.
#   bash /mnt/c/mybizz/scripts/install-agency.sh DRAFTS
# DRAFTS is a folder that Claude prepared. It may hold {name}.md for each agent; the programs named under Programs
# below, this one included; claude-global.md with claude-global.base.md, the global CLAUDE.md after and before the change.
# The Cupcake rules are the compiled ones of project-library-global. When a test of them fails, the old rules and the
# old programs come back, and no setting is changed. Safe to run again.
set -uo pipefail
exec 8>/tmp/mybizz-install-8.lock
flock -n 8 || { echo "STOP: this is already running in another window. Leave that window open until it has finished. Nothing was changed."; exit 1; }
DRAFTS="${1:-}"
AGENTS="${AGENTS:-/mnt/c/mybizz/scripts/agents}"
INSTALLED="${INSTALLED:-/home/dev-p/.claude/agents}"
SOURCE="${SOURCE:-/mnt/c/pdlf/pdlf-library/skills-local}"
SKILLS="${SKILLS:-/home/dev-p/.config/opencode/skills}"
LINKS="${LINKS:-/home/dev-p/.claude/skills}"
SCRIPTS="${SCRIPTS:-/mnt/c/mybizz/scripts}"
SETTINGS="${SETTINGS:-/home/dev-p/.claude/settings.json}"
WORKSPACES="${WORKSPACES:-/home/dev-p/claude-workspace}"
GLOBAL="${GLOBAL:-/mnt/c/data-mybizz-mgt/claude-files/CLAUDE.md}"
FAILED=0
[ -d "$DRAFTS" ] || { echo "STOP: no such folder: '$DRAFTS'"; exit 1; }
result() { if [ "$1" = 0 ]; then echo "   in place  $2"; else echo "   FAILED    $2"; FAILED=1; fi; }

echo "Agents"
for draft in "$DRAFTS"/*.md; do
  [ -f "$draft" ] || continue
  name="$(basename "$draft" .md)"
  case "$name" in
    controller|orchestrator|librarian|qc) ;;
    claude-global|claude-global.base) continue ;;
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

KEEP="$(mktemp -d)"
echo "Programs"
for name in install-agency.sh commit-all.sh cupcake-gate.py cupcake-switch.sh pdlf-sql.sh pdlf-devlog.sql pdlf-task.py; do
  draft="$DRAFTS/$name"
  [ -f "$draft" ] || continue
  case "$name" in
    *.sh) bash -n "$draft" ;;
    *.sql) [ -s "$draft" ] ;;
    *) python3 -c "import ast,sys; ast.parse(open(sys.argv[1], encoding='utf-8').read())" "$draft" ;;
  esac && cp "$SCRIPTS/$name" "$KEEP/$name" && cp "$draft" "$SCRIPTS/$name" && cmp -s "$draft" "$SCRIPTS/$name"
  result $? "$name"
done
[ $FAILED = 0 ] || { echo "SOMETHING FAILED: paste this to Claude"; exit 1; }

echo; echo "Cupcake"
if ! bash "$SCRIPTS/cupcake-switch.sh" install; then
  for name in cupcake-gate.py cupcake-switch.sh; do [ ! -f "$KEEP/$name" ] || cp "$KEEP/$name" "$SCRIPTS/$name"; done
  echo "SOMETHING FAILED: paste this to Claude. The old rules are in force, and no setting was changed."; exit 1
fi

echo; echo "Settings"
python3 - "$SETTINGS" "$WORKSPACES" <<'E'
import json, os, sys
settings, workspaces = sys.argv[1:]

def change(path, make):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    make(data)
    draft = path + ".new"
    with open(draft, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(draft, path)

change(settings, lambda d: d.setdefault("env", {}).update(CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH="4"))
print("   in place  how deep agents may start agents: 4")
for name in ("CS", "FDA", "Ecom", "Subs", "Mgmt"):
    change(f"{workspaces}/Projects-{name}/.claude/settings.local.json", lambda d: d.update(agent="controller"))
    print(f"   in place  Projects-{name}: a new session is the Controller")
E
[ $? = 0 ] || { echo "   FAILED    settings"; FAILED=1; }

if [ -f "$DRAFTS/claude-global.md" ]; then
  echo "Global CLAUDE.md"
  if cmp -s "$DRAFTS/claude-global.md" "$GLOBAL"; then result 0 "CLAUDE.md"
  elif cmp -s "$DRAFTS/claude-global.base.md" "$GLOBAL"; then
    cp "$DRAFTS/claude-global.md" "$GLOBAL" && cmp -s "$DRAFTS/claude-global.md" "$GLOBAL"; result $? "CLAUDE.md"
  else echo "   FAILED    CLAUDE.md was changed since the draft was made, and was left as it is"; FAILED=1; fi
fi

echo
if [ $FAILED = 0 ]; then echo "ALL IN PLACE"; else echo "SOMETHING FAILED: paste this to Claude"; exit 1; fi
