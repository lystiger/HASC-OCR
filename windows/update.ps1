# Updates HASC to the latest GitHub release: double-click update.cmd (in C:\HASC\tools, or the
# "HASC update" shortcut). fix.cmd (-Repair) reinstalls the installed version, for a half-done update;
# downgrade.cmd (-Choose) asks which release to install, older ones included. It downloads the release's Windows bundle and runs that bundle's installer,
# which keeps the data and settings. The repository is public, so no token is needed; a token saved
# earlier (encrypted to this Windows user) or given with -Token is still sent.
param(
    [string]$InstallDir = "C:\HASC",
    [string]$Repo = "lystiger/HASC-OCR",
    [string]$Token = "",
    [string]$ZipPath = "",
    [System.Security.SecureString]$HascPassword,
    [string]$Version = "",
    [switch]$Choose,
    [switch]$Repair,
    [switch]$CheckOnly,
    [switch]$Force,
    [switch]$NonInteractive
)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")

if (-not (Test-Admin)) {
    if ($NonInteractive) { throw "Run this as Administrator." }
    Restart-Elevated $PSCommandPath (Get-ForwardArguments $PSBoundParameters)
    exit
}

# One file per Windows user, since each is encrypted to the user who saved it.
$TokenFile = Join-Path $InstallDir "tools\github-token-$env:USERNAME.dat"
$CheckTokenFile = Join-Path $InstallDir "tools\github-token-check.dat"

function Save-CheckToken([string]$Plain) {
    # The daily update check runs as SYSTEM, which cannot read a token encrypted to this user: it gets
    # a copy encrypted to this PC, readable by administrators and SYSTEM only (Protect-TokenFile).
    # Any account that can read it could decrypt it, so the file is locked down before the token goes in.
    Add-Type -AssemblyName System.Security
    $bytes = [Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($Plain), $null, "LocalMachine")
    Set-Content $CheckTokenFile -Value "" -Encoding ASCII
    Protect-TokenFile
    Set-Content $CheckTokenFile -Value ([Convert]::ToBase64String($bytes)) -Encoding ASCII
}

function Get-Token {
    # Never asks: the repository is public. Returns the given or saved token, else "" (anonymous).
    if ($Token) { return $Token }
    if (Test-Path $TokenFile) {
        $saved = $null
        try { $saved = Get-Plain (Get-Content $TokenFile | ConvertTo-SecureString) }
        catch { Remove-Item $TokenFile -Force }  # unreadable (this user's key changed): go without it
        if ($saved) {
            # Installs from before the update check have no copy for it yet.
            if (-not (Test-Path $CheckTokenFile)) { Save-CheckToken $saved }
            return $saved
        }
    }
    return ""
}

function Update-CheckStatus {
    # The admins' banner reads tools\update-status.json, which only the "HASC update check" task writes.
    # Run it now, so a token just saved (or just refused by GitHub) shows without waiting for noon.
    # A start while it runs is ignored, and a run the installer began may predate the token: wait it out.
    try {
        for ($i = 0; $i -lt 60 -and (Get-ScheduledTask -TaskName "HASC update check" -ErrorAction Stop).State -eq "Running"; $i++) { Start-Sleep -Seconds 2 }
        Start-ScheduledTask -TaskName "HASC update check" -ErrorAction Stop
    } catch { Write-Host "Could not start the update check: $($_.Exception.Message)" }
}

function Update-Hasc {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $installed = (Get-Content (Join-Path $InstallDir "VERSION.txt") -ErrorAction SilentlyContinue)
    $work = Join-Path $env:TEMP "hasc-update"
    if (Test-Path $work) { Remove-Item $work -Recurse -Force }
    New-Item -ItemType Directory -Path $work | Out-Null

    if (-not $ZipPath) {
        $api = "https://api.github.com/repos/$Repo/releases"
        if ($Repair) {
            # A release tag in VERSION.txt is reinstalled; anything else (missing, a dev build) gets the latest.
            if ($installed -match "^v\d") { $Version = $installed }
        }
        if ($Choose) {
            Step "Asking GitHub for the releases"
            # 100 is GitHub's most per page: with 15, an install older than the 15th release was not found and the default became the latest.
            $all = @(Invoke-GitHub "$api`?per_page=100" "application/vnd.github+json" "" (Get-Token) @($TokenFile, $CheckTokenFile) | ConvertFrom-Json |
                Where-Object { $_.assets | Where-Object { $_.name -like "hasc-*-win64.zip" } })
            if ($all.Count -eq 0) { throw "GitHub lists no release with a Windows bundle." }
            $tags = @($all | ForEach-Object { $_.tag_name })
            # The default is the release before the installed one: the usual reason to go back.
            $at = [array]::IndexOf($tags, $installed)
            $default = if ($at -ge 0 -and $at + 1 -lt $tags.Count) { $tags[$at + 1] } else { $tags[0] }
            $Version = (Read-Text "Installed: $installed`n`nWhich version should be installed? Newest first:`n$($tags -join ', ')" $default).Trim()
            if ($Version -notin $tags) { throw "$Version is not one of the listed releases. Nothing was changed." }
        }
        if ($Version) {
            Step "Asking GitHub for release $Version"
            try { $release = Invoke-GitHub "$api/tags/$Version" "application/vnd.github+json" "" (Get-Token) @($TokenFile, $CheckTokenFile) | ConvertFrom-Json }
            catch { throw "GitHub has no release $Version ($($_.Exception.Message)). Nothing was changed." }
        } else {
            Step "Asking GitHub for the latest release"
            $release = Invoke-GitHub "$api/latest" "application/vnd.github+json" "" (Get-Token) @($TokenFile, $CheckTokenFile) | ConvertFrom-Json
        }
        $asset = $release.assets | Where-Object { $_.name -like "hasc-*-win64.zip" } | Select-Object -First 1
        if (-not $asset) { throw "Release $($release.tag_name) has no Windows bundle yet. Try again in a few minutes." }
        Write-Host "Release: $($release.tag_name) ($($asset.name)); installed: $installed"
        if ($CheckOnly) { return }
        $tag = $release.tag_name
        if ($Repair) {
            $question = "Repair HASC: install $tag again over the current install ($installed)?`n`nUse this when an update stopped half-way, for example because an antivirus blocked it. Turn the antivirus off first. The data and settings are kept."
        } elseif ($Version -and $Version -ne $installed) {
            $question = "Install $tag in place of $installed?`n`nThe website stops for about a minute. The data and settings are kept, and the database is backed up first. If $tag does not work with data from a newer version, run HASC update to go back to the latest."
        } else {
            if ($tag -eq $installed -and -not $Force -and -not $Version) {
                Show-Info "HASC is up to date ($installed)."
                return
            }
            $question = "Update HASC from $installed to $tag?`n`nThe website stops for about a minute. The data and settings are kept."
        }
        if (-not (Confirm-Choice $question)) { return }
        # The zip runs as Administrator, so it must match the checksum CI published next to it.
        $sum = $release.assets | Where-Object { $_.name -eq "$($asset.name).sha256" } | Select-Object -First 1
        if (-not $sum) { throw "Release $($release.tag_name) has no checksum ($($asset.name).sha256), so it cannot be checked. Nothing was changed." }
        Step "Downloading $($asset.name)"
        $ZipPath = Join-Path $work $asset.name
        Invoke-GitHub $asset.url "application/octet-stream" $ZipPath (Get-Token) @($TokenFile, $CheckTokenFile)
        $sumPath = Join-Path $work $sum.name
        Invoke-GitHub $sum.url "application/octet-stream" $sumPath (Get-Token) @($TokenFile, $CheckTokenFile)
        $expected = ((Get-Content $sumPath -Raw).Trim() -split "\s+")[0]
        $actual = (Get-FileHash $ZipPath -Algorithm SHA256).Hash
        if ($actual -ne $expected) { throw "The downloaded $($asset.name) does not match its checksum (expected $expected, got $actual). Nothing was changed." }
    }

    Step "Unpacking"
    $bundle = Join-Path $work "bundle"
    Expand-Archive -LiteralPath $ZipPath -DestinationPath $bundle
    Get-ChildItem $bundle -Recurse -File | Unblock-File
    $installArgs = @{ InstallDir = $InstallDir; Yes = $true }
    if ($HascPassword) { $installArgs.HascPassword = $HascPassword }
    if ($NonInteractive) { $installArgs.NonInteractive = $true }
    # The new release's own installer does the update; it asks before it changes anything.
    & (Join-Path $bundle "install.ps1") @installArgs
    $code = $LASTEXITCODE
    Protect-TokenFile
    Set-Location $env:TEMP
    Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
    if ($code -ne 0 -and $null -ne $code) { Update-CheckStatus; exit $code }
}

try {
    Update-Hasc
} catch {
    Update-CheckStatus
    # An antivirus that blocks the installer half-way leaves HASC stopped: fix.cmd reinstalls it.
    Exit-WithError $_ "If HASC stopped working, turn off the antivirus and run fix.cmd (in $InstallDir\tools, or the HASC fix shortcut)."
}
Update-CheckStatus
# A caller reads $LASTEXITCODE; without this it would be the last native command's.
exit 0
