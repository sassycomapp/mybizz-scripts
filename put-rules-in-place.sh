#!/usr/bin/env bash
# Puts the rules drafted in the workspace Projects-Cupcake in force. Run by the developer, never by an agent.
#   bash /mnt/c/mybizz/scripts/put-rules-in-place.sh
# It copies the drafts to the folder of the rules, has Cupcake judge every test, and puts everything back when one fails.
set -uo pipefail
DRAFTS=/home/dev-p/claude-workspace/Projects-Cupcake/rules
LIVE=/mnt/c/dev/project-library-global/rules-cupcake-global
KEEP=/mnt/c/temp/rules-before

exec 8>/tmp/mybizz-rules-8.lock
flock -n 8 || { echo "STOP: this is already running in another window. Nothing was changed."; exit 1; }
cd "$DRAFTS" 2>/dev/null || { echo "STOP: there is no folder $DRAFTS. Nothing was changed."; exit 1; }

changed=()
while IFS= read -r f; do
  cmp -s "$f" "$LIVE/$f" || changed+=("$f")
done < <(find . -type f \( -path './cup-*.md' -o -path './compiled/cup-*.rego' -o -path './compiled/tests.json' \) -printf '%P\n' | sort)
[ "${#changed[@]}" -gt 0 ] || { echo "The drafts hold nothing new. Nothing was changed."; exit 0; }
echo "These files change:"; printf '  %s\n' "${changed[@]}"

rm -rf "$KEEP"
cp -r "$LIVE" "$KEEP" || { echo "STOP: the present rules could not be kept. Nothing was changed."; exit 1; }
back() { rm -rf "$LIVE/compiled"; cp -r "$KEEP/." "$LIVE/"; for f in "${changed[@]}"; do [ -e "$KEEP/$f" ] || rm -f "$LIVE/$f"; done; echo "The rules are as they were."; exit 1; }
for f in "${changed[@]}"; do cp "$f" "$LIVE/$f" || back; done
bash /mnt/c/mybizz/scripts/cupcake-switch.sh install || back
echo "ALL IN PLACE"
