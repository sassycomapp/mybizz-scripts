#!/usr/bin/env bash
# Puts the lock in place. Only the developer runs this, in the WSL terminal. It may be run again.
#
#   bash /mnt/c/mybizz/scripts/install-pdlf-lock.sh
#
# Run from a folder of drafts, it also puts the lock's files in that folder in place, in C:\mybizz\scripts.
# 1. The lock in the PDLF ledger (pdlf-lock.sql): applied completely or not at all.
# 2. The password of pdlf_checker: made here at random and kept only on the Windows side. It is never shown.
# 3. The proof: every wrong start and every wrong close is tried on the ledger itself, and nothing of it is kept.
# 4. The programs, where this runs from a folder of drafts.
# 5. Claude Code's settings (install-pdlf-lock.py). The settings of before are kept in ~/backups/.
set -euo pipefail
SCRIPTS=/mnt/c/mybizz/scripts
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PSQL='C:\Program Files\PostgreSQL\15\bin\psql.exe'
[ -z "${CLAUDECODE:-}" ] || { echo "This is run by David in his own terminal, not by an agent." >&2; exit 2; }
PGADMIN_PASSWORD=$(set -a; . /mnt/c/pdlf/.env >/dev/null 2>&1; printf %s "${PGADMIN_PASSWORD:-}")
[ -n "$PGADMIN_PASSWORD" ] || { echo "STOPPED: /mnt/c/pdlf/.env holds no PGADMIN_PASSWORD. Nothing was changed." >&2; exit 1; }
as() {  # as USER: runs the SQL on standard input as that user
  local pw=""; [ "$1" = postgres ] && pw="\$env:PGPASSWORD='${PGADMIN_PASSWORD//\'/\'\'}'; "
  powershell.exe -NoProfile -Command "$pw\$input | & '$PSQL' -h 127.0.0.1 -p 5433 -U $1 -d pdlf -w -At -v ON_ERROR_STOP=1 -q -f -; exit \$LASTEXITCODE" | tr -d '\r'
  return "${PIPESTATUS[0]}"
}
proof() { cat <<'SQL'
BEGIN;
DO $proof$
DECLARE
  tries text[][] := ARRAY[
    ['a start without a job sheet',       $t$UPDATE tasks SET sheet = NULL, sheet_hash = NULL; UPDATE tasks SET status = 'in_progress'$t$, 'no job sheet'],
    ['a close without the evidence',      $t$UPDATE tasks SET status = 'complete'$t$, 'no pass of the evidence check'],
    ['a close without the QC',            $t$UPDATE tasks SET evidence_at = now(), evidence_hash = 'a'; UPDATE tasks SET status = 'complete'$t$, 'no pass of the QC'],
    ['a pass by the one who did it',      $t$UPDATE tasks SET evidence_at = now(), evidence_hash = 'a', qc_at = now(), qc_by = 'worker', qc_hash = 'a'; UPDATE tasks SET status = 'complete'$t$, 'passed by the agent that did it'],
    ['work changed after the pass',       $t$UPDATE tasks SET evidence_at = now(), evidence_hash = 'b', qc_at = now(), qc_by = 'qc', qc_hash = 'a'; UPDATE tasks SET status = 'complete'$t$, 'changed after the pass'],
    ['a job sheet changed after the pass', $t$UPDATE tasks SET evidence_at = now(), evidence_hash = 'a', qc_at = now(), qc_by = 'qc', qc_hash = 'a'; UPDATE tasks SET sheet_hash = 'new'; UPDATE tasks SET status = 'complete'$t$, 'no pass of the evidence check'],
    ['a release by a program',            $t$UPDATE tasks SET released_at = now(), release_reason = 'x'$t$, 'only David releases'],
    ['a change of a closed task',         $t$UPDATE tasks SET evidence_at = now(), evidence_hash = 'a', qc_at = now(), qc_by = 'qc', qc_hash = 'a'; UPDATE tasks SET status = 'complete'; UPDATE tasks SET status = 'in_progress'$t$, 'is closed and cannot be changed']];
  mine text := ' WHERE run = ''lock-proof''';
  one text; n integer;
BEGIN
  INSERT INTO tasks (project_slug, run, step_number, task_no, title) SELECT slug, 'lock-proof', '99', 1, 'Proof' FROM projects ORDER BY slug LIMIT 1;
  UPDATE tasks SET sheet = 's', sheet_hash = 'h' WHERE run = 'lock-proof';
  FOR n IN 1 .. array_length(tries, 1) LOOP
    IF n = 2 THEN UPDATE tasks SET status = 'in_progress', session = 'worker', started_at = now() WHERE run = 'lock-proof'; END IF;
    BEGIN
      FOREACH one IN ARRAY string_to_array(tries[n][2], '; ') LOOP EXECUTE one || mine; END LOOP;
      RAISE EXCEPTION 'it was accepted';
    EXCEPTION WHEN OTHERS THEN
      IF strpos(SQLERRM, tries[n][3]) = 0 THEN RAISE EXCEPTION 'PROOF FAILED: %: %', tries[n][1], SQLERRM; END IF;
    END;
  END LOOP;
  UPDATE tasks SET evidence_at = now(), evidence_hash = 'a', qc_at = now(), qc_by = 'qc', qc_hash = 'a' WHERE run = 'lock-proof';
  UPDATE tasks SET status = 'complete' WHERE run = 'lock-proof';
  IF NOT EXISTS (SELECT 1 FROM tasks WHERE run = 'lock-proof' AND completed_at IS NOT NULL) THEN RAISE EXCEPTION 'PROOF FAILED: a right close'; END IF;
END $proof$;
ROLLBACK;
SELECT 'proved ' || count(*) FROM tasks WHERE run = 'lock-proof';
SQL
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

echo "3. The proof on the ledger"
[ "$(proof | as pdlf_checker)" = "proved 0" ] || { echo "STOPPED: the lock does not hold. Paste this to Claude." >&2; exit 1; }
[ "$(echo "SELECT count(*) FROM pg_trigger WHERE tgname IN ('tasks_guard','steps_guard','steps_reopened') AND tgenabled = 'O'" | as pdlf_checker)" = "3" ] || { echo "STOPPED: the lock is not complete. Paste this to Claude." >&2; exit 1; }
echo "   8 wrong attempts refused, 1 right close accepted, nothing kept"

echo "4. The programs"
if [ "$HERE" = "$SCRIPTS" ]; then echo "   already there"; else
  for f in pdlf-lock.sql check-task.py pdlf-task.py install-pdlf-lock.sh; do
    cp "$HERE/$f" "$SCRIPTS/$f" && cmp -s "$HERE/$f" "$SCRIPTS/$f" || { echo "STOPPED: $f was not put in place. Paste this to Claude." >&2; exit 1; }
  done
  echo "   done"
fi

echo "5. The settings"
python3 "$SCRIPTS/install-pdlf-lock.py" "$HOME"

echo; echo "ALL IN PLACE."
