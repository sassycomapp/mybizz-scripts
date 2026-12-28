#!/usr/bin/env bash
# Puts the Systems Manager and the lock in place. Only the developer runs this, in the WSL terminal. It may be run again.
#
#   bash /mnt/c/mybizz/scripts/install-pdlf-lock.sh
#
# 1. The lock in the PDLF ledger (pdlf-lock.sql): applied completely or not at all.
# 2. The password of pdlf_checker: made here at random and kept only on the Windows side. It is never shown.
# 3. The agent, copied to ~/.claude/agents/.
# 4. Claude Code's settings (install-pdlf-lock.py). The settings of before are kept in ~/backups/.
set -euo pipefail
HERE=/mnt/c/mybizz/scripts
PSQL='C:\Program Files\PostgreSQL\15\bin\psql.exe'
[ -z "${CLAUDECODE:-}" ] || { echo "This is run by David in his own terminal, not by an agent." >&2; exit 2; }
PGADMIN_PASSWORD=$(set -a; . /mnt/c/pdlf/.env >/dev/null 2>&1; printf %s "${PGADMIN_PASSWORD:-}")
[ -n "$PGADMIN_PASSWORD" ] || { echo "STOPPED: /mnt/c/pdlf/.env holds no PGADMIN_PASSWORD. Nothing was changed." >&2; exit 1; }
as() {  # as USER: runs the SQL on standard input as that user
  local pw=""; [ "$1" = postgres ] && pw="\$env:PGPASSWORD='${PGADMIN_PASSWORD//\'/\'\'}'; "
  powershell.exe -NoProfile -Command "$pw\$input | & '$PSQL' -h 127.0.0.1 -p 5433 -U $1 -d pdlf -w -At -v ON_ERROR_STOP=1 -q -f -; exit \$LASTEXITCODE" | tr -d '\r'
  return "${PIPESTATUS[0]}"
}

echo "1. The lock in the ledger"
as postgres < "$HERE/pdlf-lock.sql" || { echo "STOPPED: the ledger was not changed. Paste this to Claude." >&2; exit 1; }
echo "   done"

echo "2. The sign-in of the check program"
if [ "$(echo 'SELECT 1' | as pdlf_checker 2>/dev/null || true)" = "1" ]; then echo "   already there"; else
  PW=$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 32)
  echo "ALTER ROLE pdlf_checker PASSWORD '$PW';" | as postgres >/dev/null
  printf '%s\n' "$PW" | powershell.exe -NoProfile -Command '$pw = @($input)[0].Trim(); $f = "$env:APPDATA\postgresql\pgpass.conf"; $keep = @(Get-Content $f -ErrorAction SilentlyContinue | Where-Object { $_ -and $_ -notmatch ":pdlf_checker:" }); [IO.File]::WriteAllLines($f, [string[]]($keep + "127.0.0.1:5433:pdlf:pdlf_checker:$pw"))'
  unset PW
  [ "$(echo 'SELECT 1' | as pdlf_checker)" = "1" ] || { echo "STOPPED: the check program cannot sign in. Paste this to Claude." >&2; exit 1; }
  echo "   done"
fi

echo "3. The agent"
mkdir -p ~/.claude/agents && cp "$HERE/agents/systems-manager.md" ~/.claude/agents/systems-manager.md && echo "   done"

echo "4. The settings"
python3 "$HERE/install-pdlf-lock.py" "$HOME"

[ "$(echo "SELECT count(*) FROM pg_trigger WHERE tgname IN ('tasks_guard','steps_guard','steps_reopened') AND tgenabled = 'O'" | as pdlf_checker)" = "3" ] || { echo "STOPPED: the lock is not complete. Paste this to Claude." >&2; exit 1; }
echo; echo "ALL IN PLACE."
