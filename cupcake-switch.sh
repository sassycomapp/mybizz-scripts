#!/usr/bin/env bash
# Cupcake for Claude Code. Only the developer runs this; every agent is refused it.
#   install   puts the compiled rules in place, has Cupcake judge every test, and connects Claude Code
#             only when all pass. When one fails, everything is put back as it was
#   on | off  connects or disconnects Claude Code; the rules stay in place
#   status    says which it is
set -uo pipefail
COMPILED=/mnt/c/dev/project-library-global/rules-cupcake-global/compiled
POLICIES=/home/dev-p/.config/cupcake/policies
FALLBACK=/home/dev-p/.config/cupcake/fallback/.cupcake/policies
SETTINGS=/home/dev-p/.claude/settings.json
KEEP=/mnt/c/temp/cupcake-before
export PATH="/usr/local/bin:/usr/bin:/bin"

connect() {   # connect on | off | status
  python3 - "$SETTINGS" "$1" <<'E'
import json, os, sys
path, want = sys.argv[1:]
data = json.load(open(path, encoding="utf-8"))
command = "python3 /mnt/c/mybizz/scripts/cupcake-gate.py"
hooks = data.setdefault("hooks", {}).setdefault("PreToolUse", [])
mine = [h for h in hooks if any(command == x.get("command") for x in h.get("hooks", []))]
if want != "status":
    for h in mine:
        hooks.remove(h)
    if want == "on":
        hooks.insert(0, {"matcher": "*", "hooks": [{"type": "command", "command": command, "timeout": 300}]})
    draft = path + ".new"
    with open(draft, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    json.load(open(draft, encoding="utf-8"))
    os.replace(draft, path)
    mine = want == "on"
print("Cupcake for Claude Code is", "ON" if mine else "OFF")
E
}

case "${1:-}" in
on)
  [ -f "$POLICIES/claude/cup-shared-facts.rego" ] || { echo "STOP: the rules are not in place. Run: install"; exit 1; }
  connect on; echo "It holds for every session opened from now on." ;;
off)
  connect off; echo "Sessions already open keep it until they are closed." ;;
status)
  connect status; ls "$POLICIES/claude"/cup-*.rego 2>/dev/null | grep -vc shared-facts | sed 's/$/ rules in place/' ;;
install)
  exec 9>/tmp/mybizz-install-9.lock
  flock -n 9 || { echo "STOP: this is already running in another window. Leave that window open until it has finished. Nothing was changed."; exit 1; }
  [ -d "$COMPILED" ] || { echo "STOP: no compiled rules in $COMPILED"; exit 1; }
  opa check --strict "$COMPILED"/cup-*.rego || { echo "STOP: the rules do not compile. Nothing was changed."; exit 1; }
  rm -rf "$KEEP"; mkdir -p "$KEEP" && cp -r "$POLICIES/claude" "$KEEP/claude" && cp "$SETTINGS" "$KEEP/settings.json" && { [ ! -d "$FALLBACK/claude" ] || cp -r "$FALLBACK/claude" "$KEEP/fallback"; } || { echo "STOP: no safe copy could be made. Nothing was changed."; exit 1; }

  # The issuer's own three rules are kept, unused, beside the other set-aside files: the Mybizz rules cover their subjects
  if [ -d "$POLICIES/claude/builtins" ]; then mkdir -p "$POLICIES/bak"; rm -rf "$POLICIES/bak/claude-builtins"; mv "$POLICIES/claude/builtins" "$POLICIES/bak/claude-builtins"; fi
  rm -f "$POLICIES"/claude/cup-*.rego; cp "$COMPILED"/cup-*.rego "$POLICIES/claude/"
  (cd "$COMPILED" && ls cup-*.rego) > "$POLICIES/claude/rules.list"
  # Cupcake loads system/evaluate.rego of the fallback home by itself; a second copy stops it
  rm -rf "$FALLBACK/claude"; mkdir -p "$FALLBACK/claude"
  cp "$FALLBACK/opencode/cup-noop-fallback.rego" "$FALLBACK/claude/"

  echo "The rules are in place. Cupcake now judges every test. Nothing in a test is carried out."; echo "This takes about 6 minutes and shows nothing until the end. Leave this window open, and start it only once."; echo
  if python3 /mnt/c/mybizz/scripts/cupcake-test.py; then
    echo; connect on
    echo "ALL PASS. The rules are kept. They hold for every session opened from now on."
  else
    rm -rf "$POLICIES/claude"; cp -r "$KEEP/claude" "$POLICIES/claude"; rm -rf "$FALLBACK/claude"
    [ ! -d "$KEEP/fallback" ] || cp -r "$KEEP/fallback" "$FALLBACK/claude"
    echo; echo "A test went wrong. The new rules were taken out again, and Claude Code works as before."; exit 1
  fi ;;
*) echo "Use: bash cupcake-switch.sh install | on | off | status"; exit 1 ;;
esac
