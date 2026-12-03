# One-time setup on the office PC: remote PowerShell for Lystiger over Tailscale (OpenSSH, key only).
# Double-click autopilot.cmd (in C:\HASC\tools or the unzipped bundle); safe to run again.
# The switch is on the Tailscale side (its ACL), not on this PC: port 22 is open to Tailscale addresses
# only, so with no Tailscale rule allowing it, nobody can connect.
param(
    [string]$KeysFile = (Join-Path $PSScriptRoot "autopilot_keys.txt"),
    [switch]$NonInteractive,
    # CI only: skip Windows Update and test the download from GitHub.
    [switch]$SkipWindowsUpdate
)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")

$SshDir = Join-Path $env:ProgramData "ssh"
$AuthorizedKeys = Join-Path $SshDir "administrators_authorized_keys"
$SshdConfig = Join-Path $SshDir "sshd_config"
# Used when Windows Update cannot install OpenSSH: Microsoft's own build, pinned to this file's SHA256.
$OpenSshMsiUrl = "https://github.com/PowerShell/Win32-OpenSSH/releases/download/10.4.0.0p1-Preview/OpenSSH-Win64-v10.4.0.0.msi"
$OpenSshMsiSha256 = "788D8643464A01EB63640A2FD746F9ED23D106B5A901A35F88DC8CD40E446AC9"
$TailscaleRange = "100.64.0.0/10"
$RuleName = "HASC autopilot SSH (Tailscale only)"
$PowerShellExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"

if (-not (Test-Admin)) {
    if ($NonInteractive) { throw "Run this as Administrator." }
    Restart-Elevated $PSCommandPath (Get-ForwardArguments $PSBoundParameters)
    exit
}

function Install-OpenSsh {
    # Windows Update first (Windows' own OpenSSH). If that fails, for example because updates are paused or
    # go through a company server, the MSI from Microsoft's GitHub release, checked against the pinned hash.
    if (Get-Service sshd -ErrorAction SilentlyContinue) { return }
    $wuError = "skipped"
    if (-not $SkipWindowsUpdate) {
        try { Add-WindowsCapability -Online -Name "OpenSSH.Server~~~~0.0.1.0" | Out-Null; $wuError = "" }
        catch { $wuError = $_.Exception.Message }
        if (Get-Service sshd -ErrorAction SilentlyContinue) { return }
    }
    Write-Host "Windows Update could not install it ($wuError). Downloading it from Microsoft's GitHub release instead."
    $fail = "Could not install the OpenSSH server, from Windows Update or from GitHub. Nothing else was changed. Check that this PC is online and try again."
    $msi = Join-Path $env:TEMP "hasc-openssh.msi"
    $ProgressPreference = "SilentlyContinue"  # Windows PowerShell's progress bar makes the download very slow.
    try { Invoke-WebRequest -UseBasicParsing -Uri $OpenSshMsiUrl -OutFile $msi }
    catch { throw "$fail`n`n(Windows Update: $wuError)`n(GitHub: $($_.Exception.Message))" }
    if ((Get-FileHash $msi -Algorithm SHA256).Hash -ne $OpenSshMsiSha256) {
        Remove-Item $msi -Force
        throw "The OpenSSH file downloaded from GitHub is not the expected one (SHA256 differs), so it was not installed. Nothing was changed."
    }
    $p = Start-Process msiexec.exe -ArgumentList @("/i", "`"$msi`"", "/qn", "/norestart", "ADDLOCAL=Server") -Wait -PassThru
    Remove-Item $msi -Force
    if ($p.ExitCode -notin @(0, 3010)) { throw "$fail`n`n(msiexec exit code $($p.ExitCode))" }
    if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) { throw $fail }
}

function Get-SshdHome {
    # Windows' OpenSSH is in System32\OpenSSH, the GitHub one in Program Files\OpenSSH: ask the service.
    $path = (Get-CimInstance Win32_Service -Filter "Name='sshd'").PathName.Trim()
    if ($path.StartsWith('"')) { $path = $path.Substring(1, $path.IndexOf('"', 1) - 1) } else { $path = ($path -split " ")[0] }
    return Split-Path $path
}

function Set-AuthorizedKeys {
    # Replaces the file with the bundled keys. ASCII without a byte order mark, which sshd would not read.
    $keys = @(Get-Content $KeysFile | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($keys.Count -eq 0) { throw "$KeysFile holds no key." }
    foreach ($k in $keys) { if ($k -notmatch "^ssh-\S+ \S+") { throw "$KeysFile has a line that is not an SSH public key." } }
    [IO.File]::WriteAllText($AuthorizedKeys, (($keys -join "`r`n") + "`r`n"), [Text.Encoding]::ASCII)
    # sshd ignores the file unless only administrators and SYSTEM can write to it.
    Invoke-Native icacls.exe @($AuthorizedKeys, "/inheritance:r", "/grant:r", "${AdminsSid}:F", "${SystemSid}:F", "/Q")
}

function Set-SshdConfig {
    # Sets the two options before any Match block (after one they would apply to that block only).
    # An existing active line for either option is dropped; commented lines are left alone.
    if (-not (Test-Path $SshdConfig)) {
        $default = Join-Path (Get-SshdHome) "sshd_config_default"
        if (Test-Path $default) { Copy-Item $default $SshdConfig } else { Set-Content $SshdConfig "" -Encoding ASCII }
    }
    $lines = @(Get-Content $SshdConfig | Where-Object { $_ -notmatch "^\s*(PasswordAuthentication|PubkeyAuthentication)\s" })
    $lines = @("PasswordAuthentication no", "PubkeyAuthentication yes") + $lines
    # The default file sends administrators to administrators_authorized_keys in a Match block.
    if (-not ($lines | Where-Object { $_ -match "^\s*AuthorizedKeysFile\s.*administrators_authorized_keys" })) {
        $lines += @("", "Match Group administrators", "       AuthorizedKeysFile __PROGRAMDATA__/ssh/administrators_authorized_keys")
    }
    [IO.File]::WriteAllLines($SshdConfig, $lines, (New-Object Text.UTF8Encoding $false))
    Invoke-Native (Join-Path (Get-SshdHome) "sshd.exe") @("-t")
}

function Set-Firewall {
    # Our rule, then every other enabled inbound allow rule for TCP 22 (the default OpenSSH-Server-In-TCP
    # opens it to everyone) is narrowed to the Tailscale range.
    Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName $RuleName -Direction Inbound -Protocol TCP -LocalPort 22 -RemoteAddress $TailscaleRange -Action Allow -Profile Any | Out-Null
    $open = Get-NetFirewallPortFilter | Where-Object { $_.Protocol -eq "TCP" -and ($_.LocalPort -contains "22") } | Get-NetFirewallRule |
        Where-Object { $_.Direction -eq "Inbound" -and $_.Enabled -eq "True" -and $_.Action -eq "Allow" }
    foreach ($r in $open) { Set-NetFirewallRule -Name $r.Name -RemoteAddress $TailscaleRange }
}

function Get-TailscaleIp {
    $exe = Get-Command tailscale.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1
    if (-not $exe -and (Test-Path "$env:ProgramFiles\Tailscale\tailscale.exe")) { $exe = "$env:ProgramFiles\Tailscale\tailscale.exe" }
    if (-not $exe) { return "" }
    try { return ("$(& $exe ip -4 2>$null | Select-Object -First 1)").Trim() } catch { return "" }
}

try {
    Step "OpenSSH server"
    Install-OpenSsh
    # The first start makes the host keys and a default sshd_config.
    Set-Service sshd -StartupType Automatic
    if ((Get-Service sshd).Status -ne "Running") { Start-Service sshd }

    Step "Keys that may log in"
    New-Item -ItemType Directory -Path $SshDir -Force | Out-Null
    Set-AuthorizedKeys

    Step "Key-only login"
    Set-SshdConfig

    Step "Firewall: port 22 only from Tailscale ($TailscaleRange)"
    Set-Firewall

    Step "Default shell: Windows PowerShell"
    New-Item -Path "HKLM:\SOFTWARE\OpenSSH" -Force | Out-Null
    New-ItemProperty -Path "HKLM:\SOFTWARE\OpenSSH" -Name DefaultShell -Value $PowerShellExe -PropertyType String -Force | Out-Null

    Step "Restarting sshd"
    Restart-Service sshd
    if ((Get-Service sshd).Status -ne "Running") { throw "sshd did not start." }

    $who = (& whoami).Trim()
    $ip = Get-TailscaleIp
    $shown = $ip
    if (-not $shown) { $shown = "<this PC's Tailscale address>" }
    $user = ($who -split "\\")[-1]
    $text = "Remote PowerShell is on.`n`nLog in as Windows user: $who`nFrom the laptop: ssh $user@$shown"
    if (-not $ip) { $text += "`n`nTailscale was not found on this PC, so the address is not known. Install Tailscale and sign in, or read the address in the Tailscale admin console." }
    $text += "`n`nAccess is switched on and off in the Tailscale admin console (the ACL), not on this PC. Only Tailscale addresses can reach port 22, and only the key in autopilot_keys.txt can log in."
    Show-Info $text
} catch {
    Exit-WithError $_
}
exit 0
