# Morning tasks: runs at every Windows logon (Task Scheduler task MorningTasks) and runs only what is due.
#   Daily  (first logon of the day): OpenCode history clean-up.
#   Weekly (7 or more days after the last successful run): the backup to Google Drive, G:\My Drive\mybizz-backups:
#     database\       the five database dumps made by weekly-backup.sh (two most recent weeks)
#     files\          mirror copies of C:\data-mybizz-mgt, C:\mybizz, C:\dev and C:\pdlf, without Git history
#     wsl\            mirror copy of the film projects, ~/video_explainer
#   Weekly, after the backup: empties the pip and npm download caches in Ubuntu.
#   Every logon: if drive C: has less than 50 GB free, the pop-up hands the disk space procedure to Claude.
# Shows one pop-up only when a task failed or the weekly dream cycle is due. Writes one log line per task.
$ErrorActionPreference = 'Continue'
$Host.UI.RawUI.WindowTitle = 'Morning tasks running - do not open WSL yet'
$LogDir  = 'C:\mybizz\logs\morning-tasks'
$Log     = Join-Path $LogDir 'morning-tasks.log'
$State   = Join-Path $LogDir 'state.json'
$Drive   = 'G:\My Drive\mybizz-backups'
$DbLocal = 'C:\backup-gbrain'
$MinFreeGB = 50
$Procedure = 'C:\mybizz\mybizz-os-docs\operating-procedures\disk-space\disk-space-reference.md'
$Skip    = @('.git', 'node_modules', '__pycache__', '.venv')
$Mirrors = [ordered]@{
  'C:\data-mybizz-mgt'                                  = 'files\data-mybizz-mgt'
  'C:\mybizz'                                           = 'files\mybizz'
  'C:\dev'                                              = 'files\dev'
  'C:\pdlf'                                             = 'files\pdlf'
  '\\wsl.localhost\Ubuntu\home\dev-p\video_explainer'   = 'wsl\video_explainer'
}
New-Item -ItemType Directory -Force $LogDir | Out-Null
$today = (Get-Date).Date

function Write-Log($task, $result) {
  $line = "{0}  {1,-14} {2}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm'), $task, $result
  Add-Content -Path $Log -Value $line
  Write-Host $line
}
function Days-Since($value) {
  if (-not $value) { return 9999 }
  return ($today - [datetime]::ParseExact($value, 'yyyy-MM-dd', $null)).Days
}
function Wait-ForDrive {
  for ($i = 0; $i -lt 30; $i++) { if (Test-Path 'G:\My Drive') { return $true }; Start-Sleep -Seconds 10 }
  return $false
}

$s = @{ daily = $null; weekly = $null }
if (Test-Path $State) { (Get-Content -Raw $State | ConvertFrom-Json).psobject.Properties | Where-Object { $s.ContainsKey($_.Name) } | ForEach-Object { $s[$_.Name] = $_.Value } }
$problems = @()
$notes = @()
$hand = @()
$todayText = $today.ToString('yyyy-MM-dd')

# ---------- Daily ----------
if ((Days-Since $s.daily) -ge 1) {
  Write-Host 'OpenCode history clean-up ...'
  & wsl.exe bash /mnt/c/mybizz/scripts/opencode-session-prune.sh
  if ($LASTEXITCODE -eq 0) { Write-Log 'opencode-prune' 'OK'; $s.daily = $todayText } else { Write-Log 'opencode-prune' "FAILED (exit $LASTEXITCODE)"; $problems += 'OpenCode history clean-up failed.' }
}

# ---------- Weekly ----------
if ((Days-Since $s.weekly) -ge 7) {
  Write-Host 'Weekly backup to Google Drive (about 10 minutes) ...'
  $ok = $true
  & wsl.exe bash /mnt/c/mybizz/scripts/weekly-backup.sh
  if ($LASTEXITCODE -eq 0) { Write-Log 'database-dump' 'OK' } else {
    Write-Log 'database-dump' "FAILED (exit $LASTEXITCODE)"; $ok = $false
    $problems += 'The weekly database backup failed. Its log is in C:\mybizz\logs\weekly-backup\. If PostgreSQL 15 is named there, start it: PowerShell (Admin): Start-Service postgresql-x64-15, then log off and on again. Answer NO to the dream cycle until the backup has succeeded.'
  }
  if (-not (Wait-ForDrive)) {
    Write-Log 'drive' 'FAILED (Google Drive not found)'; $ok = $false
    $problems += 'Google Drive (G:\My Drive) was not found, so nothing was copied to it. Check that Google Drive is running, then log off and on again.'
  } else {
    if ($ok) {
      try {
        $dbDir = Join-Path $Drive 'database'
        New-Item -ItemType Directory -Force $dbDir | Out-Null
        $todayDumps = Get-ChildItem $DbLocal -Filter "*-$todayText.dump"
        if ($todayDumps.Count -ne 5) { throw 'expected 5 dumps' }
        $todayDumps | Copy-Item -Destination $dbDir -Force -ErrorAction Stop
        $dates = Get-ChildItem $dbDir -Filter '*.dump' | ForEach-Object { if ($_.Name -match '(\d{4}-\d{2}-\d{2})\.dump$') { $Matches[1] } } | Sort-Object -Unique -Descending
        $dates | Select-Object -Skip 2 | ForEach-Object { Remove-Item (Join-Path $dbDir "*-$_.dump") -Force }
        Write-Log 'drive-database' 'OK'
      } catch {
        Write-Log 'drive-database' 'FAILED'; $ok = $false
        $problems += 'The database dumps could not be copied to Google Drive.'
      }
    }
    foreach ($src in $Mirrors.Keys) {
      $dest = Join-Path $Drive $Mirrors[$src]
      robocopy $src $dest /MIR /XJ /R:2 /W:5 /NP /NFL /NDL /XD $Skip | Out-Null
      if ($LASTEXITCODE -ge 8) {   # robocopy: 0-7 = success, 8 or more = failure
        Write-Log 'drive-files' "FAILED $src (exit $LASTEXITCODE)"; $ok = $false
        $problems += "The copy of $src to Google Drive failed."
      } else { Write-Log 'drive-files' "OK $src" }
    }
  }
  & wsl.exe bash -c 'rm -rf ~/.cache/pip ~/.npm/_cacache'
  if ($LASTEXITCODE -eq 0) { Write-Log 'cache-clean' 'OK' } else { Write-Log 'cache-clean' "FAILED (exit $LASTEXITCODE)" }
  if ($ok) {
    $s.weekly = $todayText
    $notes += 'The weekly backup is done. Today, in OpenCode (build mode): run /mb-memory-system-diagnostic and answer yes to the dream cycle at its end.'
  }
}

$s | ConvertTo-Json | Set-Content -Path $State

# ---------- Every logon: disk space ----------
$freeGB = [math]::Round((Get-PSDrive C).Free / 1GB)
if ($freeGB -lt $MinFreeGB) {
  Write-Log 'disk-space' "LOW ($freeGB GB free)"
  $hand += "Disk space low: $freeGB GB free on drive C: (the limit is $MinFreeGB GB).`r`nOpen Claude Code and say: run the disk space procedure.`r`nThe procedure: $Procedure"
} else { Write-Log 'disk-space' "OK ($freeGB GB free)" }

# ---------- One pop-up, only when needed ----------
if ($problems.Count -gt 0 -or $notes.Count -gt 0 -or $hand.Count -gt 0) {
  $text = ''
  if ($problems.Count -gt 0) { $text += "PROBLEMS:`r`n" + ($problems -join "`r`n`r`n") + "`r`n`r`nIf a problem stays after logging on again, paste C:\mybizz\logs\morning-tasks\morning-tasks.log to Claude.`r`n`r`n" }
  if ($hand.Count -gt 0) { $text += "HAND TO CLAUDE:`r`n" + ($hand -join "`r`n`r`n") + "`r`n`r`n" }
  if ($notes.Count -gt 0) { $text += "TO DO TODAY:`r`n" + ($notes -join "`r`n") }
  Add-Content -Path $Log -Value ($text -split "`r`n" | ForEach-Object { "                  $_" })
  $Host.UI.RawUI.WindowTitle = 'Morning tasks finished - read the pop-up'
  Write-Host ''
  Write-Host 'Finished. Read the pop-up and click OK.'
  Add-Type -AssemblyName System.Windows.Forms
  $owner = New-Object System.Windows.Forms.Form
  $owner.TopMost = $true
  $owner.ShowInTaskbar = $false
  $owner.StartPosition = 'CenterScreen'
  $owner.Opacity = 0
  $owner.Show()
  $owner.Activate()
  [System.Windows.Forms.MessageBox]::Show($owner, $text, 'Morning tasks') | Out-Null
  $owner.Close()
}
