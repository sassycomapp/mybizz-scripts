#!/usr/bin/env bash
# Runs SQL against the PDLF ledger as pdlf_agent. This is the one way an agent reaches the ledger.
#
#   bash pdlf-sql.sh "SELECT ..."        runs the SQL given as the argument
#   bash pdlf-sql.sh < file.sql          runs the SQL read from standard input
#   bash pdlf-sql.sh --devlog {slug}     reads the ledger into the project's temp/devlog.json, for pdlf-devlog.py
#
# The SQL travels to psql.exe on standard input, never inside the PowerShell command line, so
# quotes in the SQL need no escaping. pdlf_agent can read every table and write every table
# except gates, which only pdlf_developer writes (pdlf-gate.sh). The password is held on the
# Windows side; -w makes psql.exe fail rather than ask for one. Output is unaligned, one row per
# line, fields separated by "|". The exit code is psql's: 0 when every statement succeeded.
set -euo pipefail

PSQL='C:\Program Files\PostgreSQL\15\bin\psql.exe'

if [ "${1:-}" = --devlog ] && [ $# -eq 2 ]; then
  [[ $2 =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]] || { echo "Not a project: $2" >&2; exit 2; }
  set -- "\\set slug $2 \\\\ \\i C:/mybizz/scripts/pdlf-devlog.sql"
fi
if [ $# -gt 1 ]; then
  echo "Usage: bash pdlf-sql.sh \"<SQL>\"   or   bash pdlf-sql.sh < file.sql" >&2; exit 2
fi

if [ $# -eq 1 ]; then
  printf '%s\n' "$1"
else
  cat
fi | powershell.exe -NoProfile -Command "\$input | & '$PSQL' -h 127.0.0.1 -p 5433 -U pdlf_agent -d pdlf -w -At -v ON_ERROR_STOP=1 -f -; exit \$LASTEXITCODE" | tr -d '\r'
exit "${PIPESTATUS[1]}"
