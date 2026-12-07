# Shared by install.ps1, update.ps1 and delete.ps1: elevation, small dialog windows, and helpers.
# Dot-source it; the caller sets $NonInteractive (CI) before calling the dialogs.

$Account = "hasc"
# hasc-zalo is installed only once the Zalo bot is set up (config\zalo.env); every loop checks it exists.
$Services = @("hasc-web", "hasc-worker", "hasc-redirect", "hasc-zalo")
$WebsiteUrl = "https://localhost/login"
# The authority the installer makes for the website's HTTPS (hasc/certs.py), trusted on this PC.
$CaSubject = "CN=HASC local CA"
# Well-known SIDs, so the scripts work whatever language Windows is in.
$AdminsSid = "*S-1-5-32-544"
$SystemSid = "*S-1-5-18"
# Windows PowerShell 5.1 downloads very slowly while it draws a progress bar.
$ProgressPreference = "SilentlyContinue"
# Windows PowerShell 5.1 may still offer only old TLS versions, which the HTTPS website refuses.
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

function Test-Admin {
    return ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Restart-Elevated([string]$ScriptPath, [string[]]$Arguments) {
    # Opens the Windows "allow this app" prompt and runs the script again as Administrator.
    $list = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$ScriptPath`"") + $Arguments
    Start-Process powershell.exe -Verb RunAs -ArgumentList $list
}

function Get-ForwardArguments($Bound) {
    # The script's own parameters ($PSBoundParameters), for Restart-Elevated. Secure strings are left
    # out: they are encrypted to this window's user, so the elevated run asks for them again.
    $list = @()
    foreach ($k in $Bound.Keys) {
        $v = $Bound[$k]
        # Plain-text secrets stay off the command line, which other processes can read.
        if ($k -in @("Token", "AdminPassword")) { continue }
        if ($v -is [System.Management.Automation.SwitchParameter]) { if ($v.IsPresent) { $list += "-$k" } }
        elseif ($v -isnot [System.Security.SecureString]) {
            # A trailing backslash would escape the closing quote.
            $s = "$v"
            if ($s.EndsWith("\")) { $s += "\" }
            $list += @("-$k", "`"$s`"")
        }
    }
    return $list
}

function Protect-TokenFile {
    # The saved GitHub tokens (update.ps1): administrators only. Runs after every install and update,
    # since the installer resets the tools folder. The old shared token file is no longer used.
    $tools = Join-Path $InstallDir "tools"
    Remove-Item (Join-Path $tools "github-token.dat") -Force -ErrorAction SilentlyContinue
    foreach ($f in Get-ChildItem $tools -Filter "github-token-*.dat" -ErrorAction SilentlyContinue) {
        Invoke-Native icacls.exe @($f.FullName, "/inheritance:r", "/grant:r", "${AdminsSid}:F", "${SystemSid}:F", "/Q") | Out-Null
    }
}

function Invoke-GitHub([string]$Url, [string]$Accept, [string]$OutFile, [string]$Token = "", [string[]]$ForgetOn401 = @()) {
    # Used by update.ps1 and check_update.ps1. The repository is public, so a token is optional: it is sent
    # only when given. A 401 with a token deletes the saved token files named in $ForgetOn401 and asks
    # again without it, so a bad saved token never breaks the update or the check.
    # GitHub answers a release download with a redirect to its file store, which must be fetched
    # without the token: so redirects are followed by hand.
    $request = [System.Net.HttpWebRequest]::Create($Url)
    $request.AllowAutoRedirect = $false
    $request.UserAgent = "hasc-update"
    $request.Accept = $Accept
    if ($Token) { $request.Headers.Add("Authorization", "Bearer $Token") }
    try { $response = $request.GetResponse() }
    catch [System.Net.WebException] {
        $code = 0
        if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
        if ($code -eq 401 -and $Token) {
            foreach ($f in $ForgetOn401) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
            return (Invoke-GitHub $Url $Accept $OutFile "")
        }
        if ($code -eq 401) { throw "GitHub refused the request (HTTP 401). Try again later." }
        if ($code -eq 403 -and $Token) { throw "GitHub refused the request (HTTP 403): the token may lack Contents read on HASC-OCR, or GitHub is limiting requests. Try again later." }
        if ($code -eq 403) { throw "GitHub refused the request (HTTP 403), most likely because it limits anonymous requests. Try again later." }
        if ($code -eq 404 -and $Token) { throw "GitHub found no release (HTTP 404), or the token cannot see HASC-OCR." }
        if ($code -eq 404) { throw "GitHub found no release (HTTP 404)." }
        throw
    }
    $status = [int]$response.StatusCode
    if ($status -ge 300 -and $status -lt 400) {
        $location = $response.Headers["Location"]
        $response.Close()
        Invoke-WebRequest $location -OutFile $OutFile -UseBasicParsing
        return
    }
    try {
        if ($OutFile) {
            $file = [System.IO.File]::Create($OutFile)
            try { $response.GetResponseStream().CopyTo($file) } finally { $file.Close() }
            return
        }
        return (New-Object System.IO.StreamReader($response.GetResponseStream())).ReadToEnd()
    } finally {
        $response.Close()
    }
}

function Step([string]$Text) { Write-Host ""; Write-Host "==> $Text" -ForegroundColor Cyan }

function Invoke-Native {
    # -Secret: the arguments hold a password, so the error message leaves them out.
    param([string]$Exe, [string[]]$Arguments, [switch]$Secret)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        $shown = $Arguments -join ' '
        if ($Secret) { $shown = $Arguments[0..1] -join ' ' }
        throw "$Exe $shown failed with exit code $LASTEXITCODE"
    }
}

function Get-Plain([System.Security.SecureString]$Secure) {
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

# --- Dialogs -----------------------------------------------------------------------------------------
if (-not $NonInteractive) {
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    [System.Windows.Forms.Application]::EnableVisualStyles()
}

function Show-Info([string]$Text) {
    Write-Host $Text
    if (-not $NonInteractive) {
        [System.Windows.Forms.MessageBox]::Show($Text, "HASC", "OK", "Information") | Out-Null
    }
}

function Show-Error([string]$Text) {
    Write-Host $Text -ForegroundColor Red
    if (-not $NonInteractive) {
        [System.Windows.Forms.MessageBox]::Show($Text, "HASC: something went wrong", "OK", "Error") | Out-Null
    }
}

function Confirm-Choice([string]$Text, [bool]$Default = $true, [switch]$Warning) {
    if ($NonInteractive) { return $Default }
    $icon = [System.Windows.Forms.MessageBoxIcon]::Question
    if ($Warning) { $icon = [System.Windows.Forms.MessageBoxIcon]::Warning }
    # Enter picks the default button, so it must be No when the safe answer is No.
    $button = [System.Windows.Forms.MessageBoxDefaultButton]::Button1
    if (-not $Default) { $button = [System.Windows.Forms.MessageBoxDefaultButton]::Button2 }
    return [System.Windows.Forms.MessageBox]::Show($Text, "HASC", [System.Windows.Forms.MessageBoxButtons]::YesNo, $icon, $button) -eq "Yes"
}

function New-Dialog([string]$Text, [int]$Height) {
    $form = New-Object System.Windows.Forms.Form
    $form.Text = "HASC"
    $form.Size = New-Object System.Drawing.Size(460, $Height)
    $form.StartPosition = "CenterScreen"
    $form.FormBorderStyle = "FixedDialog"
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.TopMost = $true
    $form.Font = New-Object System.Drawing.Font("Segoe UI", 10)
    $label = New-Object System.Windows.Forms.Label
    $label.Text = $Text
    $label.Location = New-Object System.Drawing.Point(16, 14)
    $label.Size = New-Object System.Drawing.Size(410, ($Height - 130))
    $form.Controls.Add($label)
    return $form
}

function Add-Buttons($Form, [switch]$NoCancel) {
    $y = $Form.ClientSize.Height - 44
    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = "OK"
    $ok.DialogResult = "OK"
    $ok.Location = New-Object System.Drawing.Point(244, $y)
    $ok.Size = New-Object System.Drawing.Size(90, 30)
    $Form.Controls.Add($ok)
    $Form.AcceptButton = $ok
    if (-not $NoCancel) {
        $cancel = New-Object System.Windows.Forms.Button
        $cancel.Text = "Cancel"
        $cancel.DialogResult = "Cancel"
        $cancel.Location = New-Object System.Drawing.Point(340, $y)
        $cancel.Size = New-Object System.Drawing.Size(90, 30)
        $Form.Controls.Add($cancel)
        $Form.CancelButton = $cancel
    }
}

function Read-Text([string]$Text, [string]$Default = "", [switch]$Secret) {
    # Returns a string, or a SecureString with -Secret. Cancel stops the script.
    if ($NonInteractive) { return $Default }
    $form = New-Dialog $Text 230
    $box = New-Object System.Windows.Forms.TextBox
    $box.Location = New-Object System.Drawing.Point(16, ($form.ClientSize.Height - 84))
    $box.Size = New-Object System.Drawing.Size(414, 28)
    $box.Text = $Default
    if ($Secret) { $box.UseSystemPasswordChar = $true }
    $form.Controls.Add($box)
    Add-Buttons $form
    $form.Add_Shown({ $box.Focus() })
    if ($form.ShowDialog() -ne "OK") { throw "Cancelled." }
    $value = $box.Text
    $form.Dispose()
    # A secret is kept exactly as typed; a path dragged into the box arrives in quotes.
    if ($Secret) {
        if ($value.Length -eq 0) { return (New-Object System.Security.SecureString) }
        return (ConvertTo-SecureString $value -AsPlainText -Force)
    }
    return $value.Trim().Trim('"')
}

function Show-Secret([string]$Text, [string]$Value) {
    # Shows a value once, in a box it can be copied from. Never written to the console.
    if ($NonInteractive) { return }
    $form = New-Dialog $Text 230
    $box = New-Object System.Windows.Forms.TextBox
    $box.Location = New-Object System.Drawing.Point(16, ($form.ClientSize.Height - 84))
    $box.Size = New-Object System.Drawing.Size(414, 28)
    $box.Text = $Value
    $box.ReadOnly = $true
    $box.Font = New-Object System.Drawing.Font("Consolas", 12)
    $form.Controls.Add($box)
    Add-Buttons $form -NoCancel
    $form.ShowDialog() | Out-Null
    $form.Dispose()
}

function Select-File([string]$Title, [string]$Filter, [string]$Default = "") {
    if ($NonInteractive) { return $Default }
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Title = $Title
    $dialog.Filter = $Filter
    if ($Default -and (Test-Path -LiteralPath $Default)) { $dialog.InitialDirectory = Split-Path $Default -Parent }
    if ($dialog.ShowDialog() -ne "OK") { throw "Cancelled." }
    return $dialog.FileName
}

function Select-Folder([string]$Title) {
    if ($NonInteractive) { return "" }
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = $Title
    if ($dialog.ShowDialog() -ne "OK") { throw "Cancelled." }
    return $dialog.SelectedPath
}

# --- The hasc account --------------------------------------------------------------------------------
function Get-HascCredential {
    if (-not $script:HascPassword) {
        $script:HascPassword = Read-Text "Password of the Windows account '$Account' (the one chosen when HASC was installed)." -Secret
    }
    return New-Object System.Management.Automation.PSCredential (".\$Account", $script:HascPassword)
}

function Invoke-AsHasc([string]$Command, [string]$WorkingDirectory, [switch]$Visible) {
    # Runs a command as hasc with its profile loaded, so EFS uses hasc's key.
    if ($env:SSH_CONNECTION) { Invoke-AsHascTask $Command $WorkingDirectory; return }
    $style = "Hidden"
    if ($Visible) { $style = "Normal" }
    if (-not $WorkingDirectory -or -not (Test-Path $WorkingDirectory)) { $WorkingDirectory = $env:SystemRoot }
    $p = Start-Process cmd.exe -ArgumentList "/c $Command" -Credential (Get-HascCredential) -LoadUserProfile `
        -WorkingDirectory $WorkingDirectory -WindowStyle $style -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "As ${Account}: '$Command' failed with exit code $($p.ExitCode)" }
}

function Invoke-AsHascTask([string]$Command, [string]$WorkingDirectory) {
    # Over SSH there is no desktop, so a process started with -Credential dies at once (0xC0000142).
    # A one-off scheduled task runs as hasc instead: Task Scheduler logs it on with the password and
    # loads its profile. The task is deleted afterwards, and Windows keeps no copy of the password.
    if (-not $WorkingDirectory -or -not (Test-Path $WorkingDirectory)) { $WorkingDirectory = $env:SystemRoot }
    $plain = (Get-HascCredential).GetNetworkCredential().Password
    # A task logged on with a password needs "Log on as a batch job".
    Set-ServiceLogonRight (Get-AccountSid $Account) -Right SeBatchLogonRight
    $name = "HASC as $Account " + [guid]::NewGuid().ToString("N").Substring(0, 8)
    $action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c $Command" -WorkingDirectory $WorkingDirectory
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1)
    try {
        Register-ScheduledTask -TaskName $name -Action $action -Settings $settings -User $Account -Password $plain -RunLevel Limited | Out-Null
        Start-ScheduledTask -TaskName $name
        # 267011: has not run yet; 267009: running.
        $deadline = (Get-Date).AddMinutes(65)
        do {
            Start-Sleep -Milliseconds 500
            $state = (Get-ScheduledTask -TaskName $name).State
            $code = (Get-ScheduledTaskInfo -TaskName $name).LastTaskResult
        } while ((($state -in @("Queued", "Running")) -or ($code -in @(267009, 267011))) -and (Get-Date) -lt $deadline)
    } finally {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    }
    if ($code -ne 0) { throw "As ${Account}: '$Command' failed with exit code $code" }
}

function Register-BackupTask([string]$InstallDir) {
    # The nightly backup (backup-setup.ps1, install.ps1): 02:00 daily as hasc, since its data and config
    # are EFS-encrypted to hasc. Logon type Password needs "Log on as a batch job" and hasc's password,
    # which Windows keeps for the task. A PC that was off at 02:00 backs up when it is next on.
    $plain = (Get-HascCredential).GetNetworkCredential().Password
    Set-ServiceLogonRight (Get-AccountSid $Account) -Right SeBatchLogonRight
    # The working directory is where the hasc package is (HASC-OCR); python -m finds it there.
    $action = New-ScheduledTaskAction -Execute "`"$(Join-Path $InstallDir 'python\python.exe')`"" `
        -Argument "-m hasc.backup --db `"$InstallDir\data\hasc.db`" run" -WorkingDirectory (Join-Path $InstallDir "HASC-OCR")
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3)
    Register-ScheduledTask -TaskName "HASC backup" -Action $action -Trigger (New-ScheduledTaskTrigger -Daily -At "02:00") `
        -Settings $settings -User $Account -Password $plain -RunLevel Limited -Force | Out-Null
}

function Stop-BackupTask {
    # Install, update and delete replace python.exe and restic.exe, which a running backup holds open.
    # Disabled while files are copied (a catch-up run at boot cannot start); Register-BackupTask enables it again.
    # Throws if a run is still going after the wait: the caller has changed nothing yet. $script:BackupTaskDisabled
    # says this run disabled it, so a failure re-enables only a task that was enabled before.
    # No task is fine; any other lookup error throws, so a failed query never skips the stop.
    try { $task = Get-ScheduledTask -TaskName "HASC backup" -ErrorAction Stop }
    catch { if ($_.CategoryInfo.Category -eq "ObjectNotFound") { return }; throw }
    if ($task.State -ne "Disabled") { $script:BackupTaskDisabled = $true }
    Disable-ScheduledTask -TaskName "HASC backup" | Out-Null
    $busy = @("Running", "Queued")
    if ((Get-ScheduledTask -TaskName "HASC backup").State -in $busy) { Stop-ScheduledTask -TaskName "HASC backup" }
    for ($i = 0; $i -lt 60 -and (Get-ScheduledTask -TaskName "HASC backup").State -in $busy; $i++) { Start-Sleep -Seconds 2 }
    if ((Get-ScheduledTask -TaskName "HASC backup").State -in $busy) { throw "The nightly backup is still running and could not be stopped. Nothing was changed. Try again in a few minutes." }
}

function Grant-ServiceQuery([string]$Sid) {
    # By default only interactive users, services and administrators may ask a service for its state, and a
    # scheduled task's logon is none of these: hasc is added, so the watchdog can run `sc query`. Services are
    # reinstalled by every install, so this is granted again each time.
    foreach ($s in $Services) {
        if (-not (Get-Service $s -ErrorAction SilentlyContinue)) { continue }
        $sddl = ((& sc.exe sdshow $s) -join "").Trim()
        if ($LASTEXITCODE -ne 0) { throw "sc.exe sdshow $s failed with exit code $LASTEXITCODE" }
        if ($sddl.Contains(";;;$Sid)")) { continue }
        $ace = "(A;;CCLCSWLOCRRC;;;$Sid)"  # read only: what interactive users have
        $at = $sddl.IndexOf("S:(")
        $new = if ($at -ge 0) { $sddl.Insert($at, $ace) } else { $sddl + $ace }
        Invoke-Native sc.exe @("sdset", $s, $new) | Out-Null
    }
}

function Register-WatchdogTask([string]$InstallDir) {
    # The health watchdog (install.ps1): every 15 minutes from midnight, so 07:30 is a run, as hasc like the
    # backup task. Registering also enables a task that Stop-WatchdogTask disabled.
    $plain = (Get-HascCredential).GetNetworkCredential().Password
    $sid = Get-AccountSid $Account
    Set-ServiceLogonRight $sid -Right SeBatchLogonRight
    Grant-ServiceQuery $sid
    $action = New-ScheduledTaskAction -Execute "`"$(Join-Path $InstallDir 'python\python.exe')`"" `
        -Argument "-m hasc.watchdog --db `"$InstallDir\data\hasc.db`" run" -WorkingDirectory (Join-Path $InstallDir "HASC-OCR")
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 15)
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    Register-ScheduledTask -TaskName "HASC watchdog" -Action $action -Trigger $trigger `
        -Settings $settings -User $Account -Password $plain -RunLevel Limited -Force | Out-Null
}

function Stop-WatchdogTask {
    # Install, update and delete replace python.exe, which a running watchdog holds open. Disabled while files
    # are copied; a run already going is waited for (its time limit is 5 minutes), never stopped, since it may
    # be sending. $script:WatchdogTaskDisabled says this run disabled it. No task is fine.
    try { $task = Get-ScheduledTask -TaskName "HASC watchdog" -ErrorAction Stop }
    catch { if ($_.CategoryInfo.Category -eq "ObjectNotFound") { return }; throw }
    if ($task.State -ne "Disabled") { $script:WatchdogTaskDisabled = $true }
    Disable-ScheduledTask -TaskName "HASC watchdog" | Out-Null
    $busy = @("Running", "Queued")
    for ($i = 0; $i -lt 150 -and (Get-ScheduledTask -TaskName "HASC watchdog").State -in $busy; $i++) { Start-Sleep -Seconds 2 }
    if ((Get-ScheduledTask -TaskName "HASC watchdog").State -in $busy) { throw "The health watchdog is still running after 5 minutes. Nothing was changed. Try again in a few minutes." }
}

function Test-HascPassword {
    try { Invoke-AsHasc "exit 0" }
    catch { $script:HascPassword = $null; throw "That is not the password of '$Account', or it could not be checked ($($_.Exception.Message)). Nothing was changed." }
}

function Set-ServiceLogonRight([string]$Sid, [switch]$Remove, [string]$Right = "SeServiceLogonRight") {
    $cfg = Join-Path $env:TEMP "hasc-rights.inf"
    $sdb = Join-Path $env:TEMP "hasc-rights.sdb"
    try {
        Invoke-Native secedit.exe @("/export", "/cfg", $cfg, "/areas", "USER_RIGHTS", "/quiet")
        $lines = Get-Content $cfg
        $line = $lines | Where-Object { $_ -like "$Right*" }
        $pattern = "\*" + [regex]::Escape($Sid) + "(,|\s*$)"
        $has = $line -and ($line -match $pattern)
        if ($Remove) {
            if (-not $has) { return }
            $lines = $lines | ForEach-Object {
                if ($_ -like "$Right*") { ($_ -replace (",?\*" + [regex]::Escape($Sid) + "(?=,|\s*$)"), "") -replace "= ,", "= " } else { $_ }
            }
        } else {
            if ($has) { return }
            if ($line) {
                $lines = $lines | ForEach-Object { if ($_ -like "$Right*") { "$_,*$Sid" } else { $_ } }
            } else {
                $lines = $lines | ForEach-Object { $_; if ($_ -eq "[Privilege Rights]") { "$Right = *$Sid" } }
            }
        }
        Set-Content $cfg $lines -Encoding Unicode
        Invoke-Native secedit.exe @("/configure", "/db", $sdb, "/cfg", $cfg, "/areas", "USER_RIGHTS", "/quiet")
    } finally {
        Remove-Item $cfg, $sdb -Force -ErrorAction SilentlyContinue
    }
}

function Get-AccountSid([string]$User) {
    return (New-Object System.Security.Principal.NTAccount($User)).Translate([System.Security.Principal.SecurityIdentifier]).Value
}

function Exit-WithError($ErrorRecord, [string]$Hint = "") {
    # Cancel in a dialog is not an error: stop quietly.
    if ($ErrorRecord.Exception.Message -eq "Cancelled.") { Write-Host "Cancelled."; exit 2 }
    $text = $ErrorRecord.Exception.Message
    if ($Hint) { $text += "`n`n$Hint" }
    Show-Error $text
    exit 1
}
