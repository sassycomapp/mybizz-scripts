#!/usr/bin/env bash
# Records the developer's decision on a PDLF gate in the ledger. Only the developer runs this.
# It signs in as pdlf_developer, the only ledger user allowed to write the gates table, and asks
# for that user's password each time. The password is never stored.
#
#   bash pdlf-gate.sh --check                                  proves the ledger answers; writes nothing
#   bash pdlf-gate.sh {slug} {gate} {run}                      records {gate} as passed for that run
#   bash pdlf-gate.sh {slug} build-verified {run} {ticket}     records build-verified for one ticket
#   bash pdlf-gate.sh reopen {slug} {gate} {run} "{reason}"    reopens a passed gate, with the reason
#   bash pdlf-gate.sh reopen {slug} build-verified {run} {ticket} "{reason}"
#
# {gate} is one of the seven gates of spec-gate-procedure. A gate is passed only when its step row
# for the run exists and the gate is not already passed and open. Reopening never deletes: the gate
# row keeps when it was passed and gains when and why it was reopened. A reopened gate is passed
# again with the same pass command, which writes a new row.
set -euo pipefail

PSQL='C:\Program Files\PostgreSQL\15\bin\psql.exe'

usage() {
  cat >&2 <<'EOF'
Usage:
  bash pdlf-gate.sh --check
  bash pdlf-gate.sh {slug} {gate} {run} [{ticket}]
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
  { [ $# -eq 3 ] || [ $# -eq 4 ]; } || usage
  SLUG=$1; GATE=$2; RUN=$3; TICKET=${4:-}; REASON=
else
  { [ $# -eq 4 ] || [ $# -eq 5 ]; } || usage
  SLUG=$1; GATE=$2; RUN=$3
  if [ $# -eq 5 ]; then TICKET=$4; REASON=$5; else TICKET=; REASON=$4; fi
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
  [ -n "$TICKET" ] || { echo "build-verified needs the ticket." >&2; exit 2; }
  valid_name "$TICKET"
else
  [ -z "$TICKET" ] || { echo "Only build-verified takes a ticket." >&2; exit 2; }
fi

ask_password

ID=$(sql "SELECT id FROM steps WHERE project_slug = '$SLUG' AND step_number = '$STEP' AND run = '$RUN' AND ticket = '$TICKET'")
[ -n "$ID" ] || { echo "No Step $STEP row for $SLUG, run $RUN${TICKET:+, ticket $TICKET}: the gate's step has not started." >&2; exit 1; }

OPEN_ROW=$(sql "SELECT id FROM gates WHERE step_id = $ID AND gate_name = '$GATE' AND passed AND reopened_at IS NULL")

if [ "$MODE" = "pass" ]; then
  [ -z "$OPEN_ROW" ] || { echo "$GATE is already passed for $SLUG, run $RUN. Nothing written." >&2; exit 1; }
  sql "INSERT INTO gates (project_slug, step_id, gate_name, passed, approved_at, notes) VALUES ('$SLUG', $ID, '$GATE', true, now(), 'Approved by the developer with pdlf-gate.sh')" >/dev/null
  echo "Recorded: $(sql "SELECT gate_name || ' passed for ' || project_slug || ', run $RUN, at ' || approved_at FROM gates WHERE step_id = $ID AND gate_name = '$GATE' AND passed AND reopened_at IS NULL")"
else
  [ -n "$OPEN_ROW" ] || { echo "$GATE is not passed for $SLUG, run $RUN: nothing to reopen." >&2; exit 1; }
  R=${REASON//\'/\'\'}
  sql "UPDATE gates SET reopened_at = now(), reopen_reason = '$R' WHERE id = $OPEN_ROW" >/dev/null
  echo "Reopened: $(sql "SELECT gate_name || ' reopened for ' || project_slug || ', run $RUN, at ' || reopened_at FROM gates WHERE id = $OPEN_ROW")"
fi
