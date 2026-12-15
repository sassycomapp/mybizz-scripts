#!/usr/bin/env bash
# Weekly database backup: the five databases of both PostgreSQL instances, saved to C:\backup-gbrain.
# Run by morning-tasks.ps1 once 7 days have passed since the last successful run; morning-tasks.ps1 then copies
# the dumps to Google Drive. Exit 0 = all done; exit 9 = a step failed (see the log).
set -uo pipefail
D=$(date +%F)
WINB=/mnt/c/backup-gbrain
LOGDIR=/mnt/c/mybizz/logs/weekly-backup; mkdir -p "$LOGDIR" "$WINB"
LOG="$LOGDIR/weekly-backup-$D.log"
exec > >(tee -a "$LOG") 2>&1
FAIL=0
step() { echo; echo "== $1"; }
fail() { echo "   FAILED: $1"; FAIL=1; }
PGW='C:\Program Files\PostgreSQL\15\bin\pg_dump.exe'
URL=$(python3 -c 'import json,os;print(json.load(open(os.path.expanduser("~/.gbrain/config.json")))["database_url"])')
BASE=${URL%/*}

step "1. Instance B (WSL, PostgreSQL 16, port 5432)"
for pair in "gbrain:gbrain-db-backup" "memory_governor:memory_governor-db-backup" "postgres:postgres-b-admin-db-backup"; do
  db=${pair%%:*}; name="${pair#*:}-$D.dump"
  if pg_dump "$BASE/$db" -Fc -f "$WINB/$name"; then echo "   dumped $name"; else fail "$name"; fi
done

step "2. Instance A (Windows, PostgreSQL 15, port 5433)"
for trip in "pdlf:pdlf_agent:pdlf-db-backup" "postgres:postgres:postgres-a-admin-db-backup"; do
  IFS=: read -r db user stem <<< "$trip"; name="$stem-$D.dump"
  if powershell.exe -NoProfile -Command "& '$PGW' -h 127.0.0.1 -p 5433 -U $user -d $db -w -Fc -f 'C:\\backup-gbrain\\$name'; exit \$LASTEXITCODE"; then
    echo "   dumped $name"; else fail "$name"; fi
done

step "3. Check that each dump can be read"
n=0
for f in "$WINB"/*-"$D".dump; do
  [ -e "$f" ] || continue; n=$((n+1))
  if [ -s "$f" ] && pg_restore -l "$f" > /dev/null 2>&1; then echo "   readable $(basename "$f")"; else fail "unreadable $(basename "$f")"; fi
done
[ "$n" -eq 5 ] || fail "expected 5 dumps, found $n"

step "4. Keep the two most recent weeks"
if [ "$FAIL" -eq 0 ]; then
  for d in $(ls "$WINB" | grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}\.dump$' | sed 's/\.dump$//' | sort -u | sort -r | tail -n +3); do
    rm -f "$WINB"/*"$d".dump; echo "   removed week $d"
  done
else echo "   skipped because a step above failed"; fi

echo
if [ "$FAIL" -eq 0 ]; then echo "WEEKLY BACKUP: ALL DONE"; exit 0; else echo "WEEKLY BACKUP: FAILED - see $LOG"; exit 9; fi
