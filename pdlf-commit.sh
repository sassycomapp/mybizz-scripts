#!/usr/bin/env bash
# Saves the work of a PDLF run: commits one repository of one project and sends it to GitHub, or brings
# GitHub's changes to this computer. The only way a PDLF session commits, pushes or pulls.
#
#   bash /mnt/c/mybizz/scripts/pdlf-commit.sh {slug} {repository} "{message}"
#   bash /mnt/c/mybizz/scripts/pdlf-commit.sh {slug} {repository} --pull
#
# {repository} is one of the project's own: {slug}-project-library, {slug}-app1, {slug}-app3 or
# {slug}-deploy; for Mgmt also mb-5-mgmt. App 2 is refused: only a release changes App 2, and David tags it.
# It never forces, never tags, never deletes a branch and never touches another project. It stops, and
# changes nothing on GitHub, when: a secret or a private settings file would be committed; a commit check
# refuses; GitHub and this computer changed the same lines; or commit-all is running.
set -uo pipefail

ROOT=/mnt/c/dev
stop() { echo "STOPPED: $1" >&2; exit 1; }

[ $# -eq 3 ] || { sed -n '5,6p' "$0" | sed 's/^# *//' >&2; exit 2; }
SLUG=$1; NAME=$2; MSG=$3
[[ $SLUG =~ ^mb-[0-9]-[a-z0-9]+$ ]] || stop "not a project: $SLUG"
case "$NAME" in
  "$SLUG-project-library"|"$SLUG-app1"|"$SLUG-app3"|"$SLUG-deploy") ;;
  mb-5-mgmt) [ "$SLUG" = mb-5-mgmt ] || stop "$NAME is not a repository of $SLUG" ;;
  *) stop "$NAME is not a repository this script may save for $SLUG" ;;
esac
[ -n "${MSG// /}" ] || stop "a commit message is needed"

REPO="$ROOT/dev-$SLUG/$NAME"
[ -d "$REPO/.git" ] || stop "$REPO is not a Git repository"
[ "$(realpath "$REPO")" = "$REPO" ] || stop "$REPO is a link to another place"
cd "$REPO" || stop "$REPO cannot be opened"
BRANCH=$(git symbolic-ref --short -q HEAD) || stop "$NAME is not on a branch"
[ "$BRANCH" = master ] || [ "$BRANCH" = main ] || stop "$NAME is on the branch $BRANCH, not master or main"
URL=$(git remote get-url --push origin 2>/dev/null) || stop "$NAME has no GitHub address"
[[ $URL =~ ^https://github\.com/sassycomapp/$NAME(\.git)?$ ]] \
  || stop "$NAME does not point at its own GitHub repository"
[ ! -d .git/rebase-merge ] && [ ! -d .git/rebase-apply ] && [ ! -f .git/MERGE_HEAD ] || stop "$NAME holds an unfinished merge"
pgrep -f 'commit-all\.sh' >/dev/null && stop "commit-all is running; run this again when it has finished"

exec 9>"${TMPDIR:-/tmp}/pdlf-commit-$NAME.lock"
flock -w 60 9 || stop "another session is saving $NAME"

git fetch -q origin || stop "GitHub does not answer"
UP="origin/$BRANCH"
HAS_UP=0; git rev-parse -q --verify "$UP" >/dev/null && HAS_UP=1

if [ "$MSG" = "--pull" ]; then
  [ $HAS_UP -eq 1 ] || stop "GitHub has no branch $BRANCH of $NAME"
  git merge --ff-only -q "$UP" || stop "$NAME has local work GitHub does not have; save it first"
  echo "PULLED: $NAME is at $(git rev-parse --short HEAD)"
  exit 0
fi

# A prepared change for another repository is put in place before the step that made it is saved.
if [ "$NAME" = "$SLUG-project-library" ]; then
  HELD=$(find . -path '*/outside/*' -type f -not -path './.git/*' | head -3)
  [ -z "$HELD" ] || stop "a prepared change is not yet in place: $HELD"
fi

# Everything changed is staged, except the empty stand-ins that Claude Code's sandbox puts in a folder.
git reset -q
git add -u || stop "the changes cannot be staged"
while IFS= read -r -d '' f; do
  case "/$f" in
    */.mcp.json|*/.claude/*|*/.bashrc|*/.bash_profile|*/.profile|*/.zshrc|*/.zprofile|*/.gitconfig|*/.gitmodules|*/.ripgreprc|*/.vscode/*|*/.idea/*)
      { [ -f "$f" ] && [ -s "$f" ]; } || continue ;;
  esac
  git add -- "$f" || stop "$f cannot be staged"
done < <(git ls-files --others --exclude-standard -z)

PRIVATE=$(git diff --cached --name-only --diff-filter=d | grep -E '(^|/)\.env($|\.)|\.(pem|p12|pfx|key)$' | grep -vE '\.env\.(example|sample|template)$' || true)
if [ -n "$PRIVATE" ]; then git reset -q; stop "private files would be committed: $PRIVATE"; fi

if ! git diff --cached --quiet; then
  if ! gitleaks protect --staged --redact --no-banner -l error -s . >&2; then
    git reset -q; stop "the secret scan found something in $NAME, or could not run; nothing was committed"
  fi
  git commit -q -m "$MSG" || stop "the commit check refused $NAME; nothing was sent"
  DONE="committed"
else
  DONE="nothing to commit"
fi

if [ $HAS_UP -eq 1 ] && [ "$(git rev-list --count "HEAD..$UP")" -gt 0 ]; then
  if ! git rebase -q "$UP" >/dev/null 2>&1; then
    git rebase --abort; stop "GitHub and this computer changed the same lines of $NAME; the work is committed here and not sent"
  fi
  DONE="$DONE, joined with GitHub's changes"
fi
git push -q -u origin "$BRANCH" || stop "GitHub refused the push of $NAME; the work is committed here"
[ "$(git rev-parse HEAD)" = "$(git rev-parse "$UP")" ] || stop "$NAME is not level with GitHub"

# The words of the project library can be searched at once. Search by meaning needs a key that an agent never
# holds, so the next commit-all adds it.
if [ "$NAME" = "$SLUG-project-library" ]; then
  PATH="$HOME/.bun/bin:$HOME/.local/bin:$PATH"
  if gbrain sync --source "$NAME" --no-pull --no-embed --exclude 'obsolete/**' --exclude '**/obsolete/**' >/dev/null 2>&1; then
    DONE="$DONE, search updated"
  else
    DONE="$DONE; the search index was NOT updated (the next commit-all does it)"
  fi
fi
LEFT=$(git status --porcelain --untracked-files=no | wc -l)
[ "$LEFT" -eq 0 ] || stop "$NAME still holds $LEFT uncommitted change(s)"
echo "SAVED: $NAME at $(git rev-parse --short HEAD) ($DONE; level with GitHub)"
