#!/usr/bin/env bash
# Records the developer's decision on a PDLF gate in the ledger. Only the developer runs this.
# It signs in as pdlf_developer, the only ledger user allowed to write the gates table, and asks
# for that user's password each time. The password is never stored.
#
#   bash pdlf-gate.sh --check                                  proves the ledger answers; writes nothing
#   bash pdlf-gate.sh {slug} {gate} {run}                      records {gate} as passed for that run
#   bash pdlf-gate.sh {slug} build-verified {run} {ticket} ...  records build-verified for each ticket named
#   bash pdlf-gate.sh reopen {slug} {gate} {run} "{reason}"    reopens a passed gate, with the reason
#   bash pdlf-gate.sh reopen {slug} build-verified {run} {ticket} "{reason}"
#
# {gate} is one of the seven gates of spec-gate-procedure. A gate is passed only when its step row
# for the run exists and the gate is not already passed and open; of several tickets, all are recorded or none. Reopening never deletes: the gate
# row keeps when it was passed and gains when and why it was reopened. A reopened gate is passed
# again with the same pass command, which writes a new row.
set -euo pipefail

PSQL='C:\Program Files\PostgreSQL\15\bin\psql.exe'

usage() {
  cat >&2 <<'EOF'
Usage:
  bash pdlf-gate.sh --check
  bash pdlf-gate.sh {slug} {gate} {run} [{ticket} ...]
  bash pdlf-gate.sh reopen {slug} {gate} {run} [{ticket}] "{reason}"
EOF
  exit 2
}

ask_password() {
  read -rsp "pdlf_developer password: " PGPASSWORD; echo >&2
  [ -n "$PGPASSWORD" ] || { echo "No password given." >&2; exit 2; }
  PW_PS=${PGPASSWORD//\'/\'\'}
  unset PGPASSWORD
}

sql() {
  printf '%s\n' "$1" | powershell.exe -NoProfile -Command "\$env:PGPASSWORD='$PW_PS'; \$input | & '$PSQL' -h 127.0.0.1 -p 5433 -U pdlf_developer -d pdlf -w -At -v ON_ERROR_STOP=1 -f -; exit \$LASTEXITCODE" | tr -d '\r'
  return "${PIPESTATUS[1]}"
}

valid_name() { [[ "$1" =~ ^[a-z0-9-]+$ ]] || { echo "Not a valid name: $1" >&2; exit 2; }; }

if [ "${1:-}" = "--check" ]; then
  ask_password
  [ "$(sql "SELECT 1")" = "1" ] && echo "ledger answers" && exit 0
  echo "ledger does not answer" >&2; exit 1
fi

MODE=pass
if [ "${1:-}" = "reopen" ]; then MODE=reopen; shift; fi

if [ "$MODE" = "pass" ]; then
  [ $# -ge 3 ] || usage
  SLUG=$1; GATE=$2; RUN=$3; shift 3; TICKETS=("$@"); REASON=
else
  { [ $# -eq 4 ] || [ $# -eq 5 ]; } || usage
  SLUG=$1; GATE=$2; RUN=$3
  if [ $# -eq 5 ]; then TICKETS=("$4"); REASON=$5; else TICKETS=(); REASON=$4; fi
  [ -n "${REASON// /}" ] || { echo "A reopen needs the reason." >&2; exit 2; }
fi

case "$GATE" in
  domain-locked) STEP=16 ;;
  concept-locked) STEP=21 ;;
  screens-approved) STEP=26 ;;
  architecture-verified) STEP=34 ;;
  build-verified) STEP=39 ;;
  production-released) STEP=44 ;;
  released) STEP=46 ;;
  *) echo "Unknown gate: $GATE" >&2; exit 2 ;;
esac
valid_name "$SLUG"; valid_name "$RUN"
if [ "$GATE" = "build-verified" ]; then
  [ ${#TICKETS[@]} -gt 0 ] || { echo "build-verified needs the ticket." >&2; exit 2; }
  for t in "${TICKETS[@]}"; do valid_name "$t"; done
  [ "$(printf '%s\n' "${TICKETS[@]}" | sort -u | wc -l)" -eq ${#TICKETS[@]} ] || { echo "A ticket is named twice." >&2; exit 2; }
else
  [ ${#TICKETS[@]} -eq 0 ] || { echo "Only build-verified takes a ticket." >&2; exit 2; }
  TICKETS=("")
fi

ask_password

# Every ticket is checked before anything is written.
IDS=()
for TICKET in "${TICKETS[@]}"; do
  WHAT="$SLUG, run $RUN${TICKET:+, ticket $TICKET}"
  ID=$(sql "SELECT id FROM steps WHERE project_slug = '$SLUG' AND step_number = '$STEP' AND run = '$RUN' AND ticket = '$TICKET'")
  [ -n "$ID" ] || { echo "No Step $STEP row for $WHAT: the gate's step has not started. Nothing written." >&2; exit 1; }
  OPEN_ROW=$(sql "SELECT id FROM gates WHERE step_id = $ID AND gate_name = '$GATE' AND passed AND reopened_at IS NULL")
  if [ "$MODE" = "pass" ]; then
    [ -z "$OPEN_ROW" ] || { echo "$GATE is already passed for $WHAT. Nothing written." >&2; exit 1; }
  else
    [ -n "$OPEN_ROW" ] || { echo "$GATE is not passed for $WHAT: nothing to reopen." >&2; exit 1; }
  fi
  IDS+=("$ID")
done
LIST=$(IFS=,; echo "${IDS[*]}")

if [ "$MODE" = "pass" ]; then
  sql "INSERT INTO gates (project_slug, step_id, gate_name, passed, approved_at, notes) SELECT '$SLUG', id, '$GATE', true, now(), 'Approved by the developer with pdlf-gate.sh' FROM steps WHERE id IN ($LIST)" >/dev/null
  echo "Recorded:"
  sql "SELECT g.gate_name || ' passed for ' || g.project_slug || ', run ' || s.run || CASE WHEN s.ticket <> '' THEN ', ticket ' || s.ticket ELSE '' END || ', at ' || g.approved_at FROM gates g JOIN steps s ON s.id = g.step_id WHERE g.step_id IN ($LIST) AND g.gate_name = '$GATE' AND g.passed AND g.reopened_at IS NULL ORDER BY s.id"
else
  R=${REASON//\'/\'\'}
  sql "UPDATE gates SET reopened_at = now(), reopen_reason = '$R' WHERE id = $OPEN_ROW" >/dev/null
  echo "Reopened: $(sql "SELECT gate_name || ' reopened for ' || project_slug || ', run $RUN, at ' || reopened_at FROM gates WHERE id = $OPEN_ROW")"
fi
