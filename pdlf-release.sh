#!/usr/bin/env bash
# Releases one PDLF task by hand, when the check itself has a fault. Only the developer runs this.
# It signs in as pdlf_developer and asks for that user's password each time. The release and its reason stay in the ledger.
#
#   bash pdlf-release.sh {slug} {run} {step} {task} "{reason}" [{ticket}]
set -euo pipefail
PSQL='C:\Program Files\PostgreSQL\15\bin\psql.exe'
{ [ $# -eq 5 ] || [ $# -eq 6 ]; } || { sed -n '2,5s/^# \{0,1\}//p' "$0" >&2; exit 2; }
SLUG=$1; RUN=$2; STEP=${3^^}; TASK=$4; REASON=$5; TICKET=${6:-}
for v in "$SLUG" "$RUN" "$STEP" "$TASK" ${TICKET:+"$TICKET"}; do [[ "$v" =~ ^[A-Za-z0-9-]+$ ]] || { echo "Not a valid name: $v" >&2; exit 2; }; done
[[ "$TASK" =~ ^[0-9]+$ ]] || { echo "The task is a number." >&2; exit 2; }
[ -n "${REASON// /}" ] || { echo "A release needs the reason." >&2; exit 2; }
read -rsp "pdlf_developer password: " PW; echo >&2
[ -n "$PW" ] || { echo "No password given." >&2; exit 2; }
OUT=$(printf "UPDATE tasks SET released_at = now(), release_reason = '%s' WHERE project_slug = '%s' AND run = '%s' AND step_number = '%s' AND ticket = '%s' AND task_no = %s AND status = 'in_progress' RETURNING title;\n" \
  "${REASON//\'/\'\'}" "$SLUG" "$RUN" "$STEP" "$TICKET" "$TASK" \
  | powershell.exe -NoProfile -Command "\$env:PGPASSWORD='${PW//\'/\'\'}'; \$input | & '$PSQL' -h 127.0.0.1 -p 5433 -U pdlf_developer -d pdlf -w -At -v ON_ERROR_STOP=1 -f -; exit \$LASTEXITCODE" | tr -d '\r')
case "$OUT" in *"UPDATE 1"*) echo "Released: Step $STEP, task $TASK. The task can now be closed." ;; *) echo "Nothing released: no such task is under way. $OUT" >&2; exit 1 ;; esac
