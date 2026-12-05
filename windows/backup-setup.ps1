# Switches the nightly off-site backup on, or rotates its keys: run as Administrator, also over SSH.
# The secrets come from stdin only, one per line, never from arguments (a command line can be read by other
# processes and ends up in logs): AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, RESTIC_PASSWORD, RESTIC_REPOSITORY.
# The hasc password is the fifth line, unless the caller passes -HascPassword as update.ps1 expects (then the
# caller must not have read stdin first: the four values would be lost in its buffer). Example:
#   ssh admin@pc 'Set-ExecutionPolicy -Scope Process Bypass -Force; & C:\HASC\tools\backup-setup.ps1' < values-then-password
# It writes config\backup.env as hasc (so it is EFS-encrypted to hasc), makes the repository only if it does
# not exist yet (hasc.backup init: an existing one is kept), registers the "HASC backup" task, runs one backup
# and prints its result. Running it again is safe. The new keys are tried on a draft first: backup.env is
# replaced only when they work, so a typo cannot break a working backup. The values are read and written as
# UTF-8 without a BOM and are not trimmed: a password keeps its spaces and its accents.
param(
    [string]$InstallDir = "C:\HASC",
    [System.Security.SecureString]$HascPassword
)
$ErrorActionPreference = "Stop"
$NonInteractive = $true  # no windows: this runs over SSH
. (Join-Path $PSScriptRoot "common.ps1")

function Read-Line([string]$What) {
    # Bytes from the stdin handle, decoded as UTF-8 with no BOM: needs no console, unlike [Console]::InputEncoding.
    if (-not $script:StdIn) { $script:StdIn = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), (New-Object System.Text.UTF8Encoding $false), $false) }
    $line = $script:StdIn.ReadLine()
    if ($null -eq $line) { throw "Standard input has no $What. Nothing was changed." }
    $line = $line.TrimEnd("`r", "`n")
    if ($line.Trim().Length -eq 0) { throw "Standard input has no $What. Nothing was changed." }
    return $line
}

function Wait-BackupTask {
    for ($i = 0; $i -lt 400; $i++) {
        Start-Sleep -Seconds 30
        $state = (Get-ScheduledTask -TaskName "HASC backup").State
        if ($state -notin @("Queued", "Running")) { return }
    }
    throw "The backup is still running after 3 hours. It keeps going; see $Logs\backup.log."
}

if (-not (Test-Admin)) { throw "Run this as Administrator." }
$Config = Join-Path $InstallDir "config"
$Logs = Join-Path $InstallDir "logs"
$Db = Join-Path $InstallDir "data\hasc.db"
$Py = Join-Path $InstallDir "python\python.exe"
$Code = Join-Path $InstallDir "HASC-OCR"
$Status = Join-Path $Logs "backup-status.json"
$names = @("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "RESTIC_PASSWORD", "RESTIC_REPOSITORY")

# One setup at a time: two would share backup.env and the task, and one's rollback could undo the other.
$mutex = New-Object System.Threading.Mutex($false, "Global\HascBackupSetup")
try { $held = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $held = $true }
if (-not $held) { Write-Host "Another backup setup is running on this PC. Wait for it to finish, then run this again." -ForegroundColor Red; exit 1 }
# Drafts left by an interrupted setup (power cut, killed session): plaintext settings must not stay.
# The config patterns catch drafts of v1.4.7, which wrote them there.
Remove-Item (Join-Path $Logs "backup.env.*.new"), (Join-Path $Config "backup.env.*.new"), (Join-Path $Config "backup.env.*.old") -Force -ErrorAction SilentlyContinue
try {
    $values = @($names | ForEach-Object { "$_=$(Read-Line $_)" })
    if ($HascPassword) { $script:HascPassword = $HascPassword }
    else { $script:HascPassword = ConvertTo-SecureString (Read-Line "hasc password") -AsPlainText -Force }
    if (-not (Test-Path (Join-Path $InstallDir "bin\restic.exe"))) { throw "bin\restic.exe is missing: update HASC first. Nothing was changed." }
    Step "Checking the '$Account' password"
    Test-HascPassword

    Step "Trying the new settings, then writing backup.env"
    # The draft sits in the logs folder (hasc and admins only), under a unique name, and is deleted in the
    # finally, like zalo.env in install.ps1. It cannot be written in config: that folder is EFS-encrypted, a
    # new file there is encrypted to its creator, and an admin over key-only SSH has no usable EFS key. hasc
    # reads the draft: `init` opens the repository with it (and makes it only if it does not exist yet), then
    # hasc copies it to config\backup.env, which is encrypted to hasc. The command has no leading quote, so
    # cmd /c keeps the quotes around paths with spaces. The old backup.env is made and put back by hasc too,
    # and is kept until the task is registered: if registering throws, it is put back.
    $stamp = [guid]::NewGuid().ToString("N")
    $draft = Join-Path $Logs "backup.env.$stamp.new"
    $old = Join-Path $Config "backup.env.$stamp.old"
    $live = Join-Path $Config "backup.env"
    $hadEnv = Test-Path $live
    $keepOld = $false
    try {
        [IO.File]::WriteAllText($draft, (($values -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))
        Invoke-AsHasc "`"`"$Py`" -m hasc.backup --db `"$Db`" --env-file `"$draft`" init >> `"$Logs\backup-setup.log`" 2>&1`"" $Code
        if ($hadEnv) { Invoke-AsHasc "copy /y `"$live`" `"$old`" >nul" }
        Invoke-AsHasc "copy /y `"$draft`" `"$live`" >nul"
        Step "Registering the task HASC backup (02:00 daily)"
        try { Register-BackupTask $InstallDir }
        catch {
            # If the copy back fails too, the saved old file stays for the operator.
            $keepOld = $true
            if ($hadEnv) { Invoke-AsHasc "copy /y `"$old`" `"$live`" >nul" } else { Remove-Item $live -Force -ErrorAction SilentlyContinue }
            $keepOld = $false
            throw
        }
    } finally {
        Remove-Item $draft -Force -ErrorAction SilentlyContinue
        if (-not $keepOld) { Remove-Item $old -Force -ErrorAction SilentlyContinue }
    }

    Step "Running the first backup (the first upload can take hours)"
    $before = if (Test-Path $Status) { (Get-Item $Status).LastWriteTimeUtc } else { [datetime]::MinValue }
    Start-ScheduledTask -TaskName "HASC backup"
    Wait-BackupTask
    $code = (Get-ScheduledTaskInfo -TaskName "HASC backup").LastTaskResult
    $result = if ((Test-Path $Status) -and (Get-Item $Status).LastWriteTimeUtc -gt $before) { Get-Content $Status -Raw -Encoding UTF8 | ConvertFrom-Json } else { $null }
    if ($code -ne 0) { throw "The backup task ended with code $code. See $Logs\backup.log." }
    if ($result -and $result.ok) { Write-Host "Backup OK: snapshot $($result.snapshot_id), $($result.files) files, $($result.added_bytes) bytes added, repository $($result.repo_bytes) bytes." }
    elseif ($result) { throw "Backup failed: $($result.error)" }
    else { throw "The backup left no result. See $Logs\backup.log." }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
} finally {
    $mutex.ReleaseMutex()
}
exit 0
