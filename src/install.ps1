<#
.SYNOPSIS
    Install GlassLinkXP: copies the app into %APPDATA%, sets up its Python
    environment, and adds a desktop shortcut to the window.

.DESCRIPTION
    This is the one-click installer double-clicking install.cmd runs. It:

      1. Copies pyproject.toml, uv.lock, .python-version, README.md, LICENSE
         and the package itself into %APPDATA%\GlassLinkXP, replacing
         anything already installed there (with a confirmation first).
      2. Runs `uv sync --locked` inside that folder, which provisions its own
         pinned Python and installs every dependency -- including the
         prebuilt Windows tesserocr wheel -- from the hash-checked lockfile.
      3. Fetches eng.traineddata (Tesseract's language data) and points
         TESSDATA_PREFIX at it for your Windows account.
      4. Adds a "GlassLinkXP" shortcut on the desktop, pointing at the window
         and wearing the app's icon.
      5. Offers to install the X-Plane side: XPPython3, if that copy of
         X-Plane does not already have it, and then the dataref plugin.

    Re-run it to update. It asks before replacing the installed app, keeps
    your config.toml, labels.txt and profiles folder, and reconciles them with
    the settings, vocabulary and softkey pages this version ships. In the
    profiles only pages this app wrote and you never edited are changed, and
    what you deleted stays deleted; the previous version of every file it
    changes is kept beside it as .bak. Nothing outside %APPDATA%\GlassLinkXP
    is touched other than the desktop shortcut and the TESSDATA_PREFIX
    environment variable.

    If GlassLinkXP is running from the installed copy -- the window, the
    notification-area icon or the daemon, as it normally is with start at
    login -- its files cannot be replaced. The installer says so and asks you
    to close it (or offers to stop it) before anything is removed. If removing
    the old copy still fails, your kept files are copied back into
    %APPDATA%\GlassLinkXP, the installer tells you where the set-aside copy is,
    and it stops so you can run it again.

.PARAMETER Force
    Replace an existing install without asking first -- including stopping a
    GlassLinkXP that is running from it.

.PARAMETER SkipXPlanePlugin
    Do not offer to install the X-Plane side (XPPython3 + the dataref
    plugin). Without it, GlassLinkXP has nowhere to publish the labels to.

.EXAMPLE
    Double-click install.cmd, or:
    powershell -ExecutionPolicy Bypass -File install.ps1
#>
#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$Force,
    [switch]$SkipXPlanePlugin
)

$ErrorActionPreference = 'Stop'
$SourceRoot = $PSScriptRoot
$Target = Join-Path $env:APPDATA 'GlassLinkXP'

function Write-Step  { param($m) Write-Host "`n==> $m" -ForegroundColor Cyan }
function Write-Ok    { param($m) Write-Host "    OK  $m" -ForegroundColor Green }
function Write-Warn2 { param($m) Write-Host "    !   $m" -ForegroundColor Yellow }
function Fail        { param($m) Write-Host "`nFAILED: $m" -ForegroundColor Red; exit 1 }
function Test-Command { param($n) [bool](Get-Command $n -ErrorAction SilentlyContinue) }

# Every process running from $Root -- its executable under it, or $Root on its
# command line -- and every descendant of one (see step 1a for why children).
function Get-InstalledProcesses {
    param([string]$Root)
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
    $prefix = $Root.TrimEnd('\') + '\'
    $ids = @{}
    foreach ($p in $all) {
        $exe = [string]$p.ExecutablePath
        $cmd = [string]$p.CommandLine
        if (($exe -and $exe.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) -or
            ($cmd -and $cmd.IndexOf($prefix, [StringComparison]::OrdinalIgnoreCase) -ge 0)) {
            $ids[[int]$p.ProcessId] = $true
        }
    }
    do {
        $grew = $false
        foreach ($p in $all) {
            if (-not $ids.ContainsKey([int]$p.ProcessId) -and
                $ids.ContainsKey([int]$p.ParentProcessId)) {
                $ids[[int]$p.ProcessId] = $true
                $grew = $true
            }
        }
    } while ($grew)
    # Never this installer, nor whatever started it: a console or launcher
    # that happens to have the folder on its command line is not the app.
    $byId = @{}
    foreach ($p in $all) { $byId[[int]$p.ProcessId] = $p }
    $me = [int]$PID
    while ($byId.ContainsKey($me)) {
        $ids.Remove($me)
        $parent = [int]$byId[$me].ParentProcessId
        if ($parent -eq $me) { break }
        $me = $parent
    }
    $all | Where-Object { $ids.ContainsKey([int]$_.ProcessId) }
}

# --------------------------------------------------------------------------
# 0. Sanity
# --------------------------------------------------------------------------
Write-Step 'Checking the installer folder'
foreach ($item in 'pyproject.toml', 'uv.lock', '.python-version', 'glasslinkxp', 'profiles') {
    if (-not (Test-Path (Join-Path $SourceRoot $item))) {
        Fail "$item is missing next to install.ps1. Re-extract the zip and run it from there."
    }
}
Write-Ok "installing from: $SourceRoot"

# --------------------------------------------------------------------------
# 1. Where it goes, and whether to replace what is already there
# --------------------------------------------------------------------------
#: Your files, not the app's: kept across a reinstall and put back afterwards.
#: config.toml is the calibration and tuning that setup earned; labels.txt is
#: the vocabulary, which the window lets you edit; labels.shipped.txt is what
#: this app last shipped, which is how the next update can tell a label you
#: added from one it has retired. gui.json is the window's own preferences,
#: which land in this folder on Windows because %APPDATA%\glasslinkxp and
#: %APPDATA%\GlassLinkXP are the same directory. profiles is a folder: one
#: file per aircraft, written by you, so it is kept whole -- the shipped
#: profiles of this version go beside it, in profiles.new, and migrate-config
#: (step 3a) brings the pages this app wrote in yours up to date from them.
#: profiles.shipped is the profiles as this app last shipped them, which is how
#: it tells one you deleted from one that is new.
$Keep = 'config.toml', 'config.toml.bak',
        'labels.txt', 'labels.txt.bak', 'labels.shipped.txt',
        'gui.json', 'profiles', 'profiles.shipped'
$kept = $null

if (Test-Path $Target) {
    if (-not $Force) {
        Write-Host "`nGlassLinkXP is already installed at:" -ForegroundColor Yellow
        Write-Host "    $Target"
        Write-Host 'Your configuration and calibration are kept, and brought up to date'
        Write-Host 'with any settings this version adds or no longer has.'
        $answer = Read-Host 'Replace the installed app? [y/N]'
        if ($answer -notmatch '^[Yy]') {
            Write-Host 'Cancelled. Nothing was changed.'
            exit 0
        }
    }
    # ----------------------------------------------------------------------
    # 1a. Nothing may be running from the installed copy
    # ----------------------------------------------------------------------
    # With start at login the app is normally running from here while it is
    # being updated -- pythonw.exe for the window, python.exe for the daemon,
    # both out of .venv\Scripts. Windows will not delete a file a process has
    # open, so Remove-Item would fail part way through and leave half an
    # install. The venv's python.exe is a launcher that starts the base
    # interpreter as its child, and that child (which holds the venv's .pyd
    # files open) runs from uv's Python folder, not from here -- so children of
    # what matches are taken too.
    Write-Step 'Checking that GlassLinkXP is not running'
    $running = @(Get-InstalledProcesses $Target)
    while ($running.Count -gt 0) {
        Write-Host "`nGlassLinkXP is running from the installed copy, so it cannot be replaced:" -ForegroundColor Yellow
        foreach ($p in $running) { Write-Host "    $($p.Name) (process $($p.ProcessId))" }
        if ($Force) {
            $answer = 's'
        } else {
            Write-Host 'Close it (the notification-area icon, then Quit) and press Enter,'
            $answer = Read-Host 'or type S to stop it now, or N to cancel [Enter/s/N]'
        }
        if ($answer -match '^[Nn]') {
            Write-Host 'Cancelled. Nothing was changed.'
            exit 0
        }
        if ($answer -match '^[Ss]') {
            foreach ($p in $running) {
                Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
            }
            # Windows releases a stopped process's files a moment after it ends.
            Start-Sleep -Seconds 2
        }
        $running = @(Get-InstalledProcesses $Target)
    }
    Write-Ok 'nothing is running from it'

    Write-Step 'Setting your configuration aside'
    $kept = Join-Path ([System.IO.Path]::GetTempPath()) ("glasslinkxp-keep-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Force -Path $kept | Out-Null
    foreach ($name in $Keep) {
        $from = Join-Path $Target $name
        # -Recurse for the profiles folder: without it Copy-Item copies a
        # folder as an empty folder.
        if (Test-Path $from) { Copy-Item $from (Join-Path $kept $name) -Recurse; Write-Ok "kept $name" }
    }

    Write-Step 'Removing the installed app'
    $removed = $false
    $lastError = $null
    # A few tries: an antivirus scanner or the search indexer can hold a file
    # for a moment, and so can a process that has only just been stopped.
    foreach ($attempt in 1..3) {
        try {
            Remove-Item -Recurse -Force $Target -ErrorAction Stop
            $removed = $true
            break
        } catch {
            $lastError = $_
            Start-Sleep -Seconds 2
        }
    }
    if (-not $removed) {
        # Some of the old copy is gone, so put the user's files back where
        # GlassLinkXP looks for them, and keep the set-aside copy as well.
        New-Item -ItemType Directory -Force -Path $Target | Out-Null
        Copy-Item (Join-Path $kept '*') $Target -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host "`nCould not remove the old copy: $lastError" -ForegroundColor Red
        Write-Host 'Your configuration, vocabulary and aircraft profiles have been copied back to:'
        Write-Host "    $Target"
        Write-Host 'and a copy of them is also kept at:'
        Write-Host "    $kept"
        Fail 'close anything using the GlassLinkXP folder (or restart Windows), then run the installer again.'
    }
}
New-Item -ItemType Directory -Force -Path $Target | Out-Null

# --------------------------------------------------------------------------
# 2. Copy the app in
# --------------------------------------------------------------------------
Write-Step "Copying GlassLinkXP to $Target"
# Everything, because everything here is the app: this folder is the zip that
# was downloaded, and nothing that is not needed at install time is in it.
Copy-Item (Join-Path $SourceRoot '*') $Target -Recurse -Force
# This version's profiles on their own, for step 3a to compare yours with.
Copy-Item (Join-Path $SourceRoot 'profiles') (Join-Path $Target 'profiles.new') -Recurse -Force
Write-Ok 'copied'

if ($kept) {
    Write-Step 'Putting your configuration back'
    # Your profiles folder goes back as it was, not mixed with this version's:
    # a profile you deleted would be back.
    if (Test-Path (Join-Path $kept 'profiles')) {
        Remove-Item -Recurse -Force (Join-Path $Target 'profiles')
    }
    Copy-Item (Join-Path $kept '*') $Target -Recurse -Force
    Remove-Item -Recurse -Force $kept -ErrorAction SilentlyContinue
    Write-Ok 'restored'
}

# --------------------------------------------------------------------------
# 3. uv, then the interpreter and dependencies from the lockfile
# --------------------------------------------------------------------------
Write-Step 'Checking uv'
if (-not (Test-Command uv)) {
    Write-Host '    installing uv...'
    try {
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    } catch {
        if (Test-Command winget) {
            winget install --id astral-sh.uv -e --source winget `
                --accept-package-agreements --accept-source-agreements
        }
    }
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
    if (-not (Test-Command uv)) {
        Fail 'could not install uv. See https://docs.astral.sh/uv/getting-started/installation/'
    }
}
Write-Ok "uv: $((uv --version) -join '')"

Push-Location $Target
try {
    Write-Step 'Installing the interpreter and dependencies from uv.lock'
    uv sync --locked --no-dev
    if ($LASTEXITCODE -ne 0) {
        Fail 'uv sync --locked failed. See the output above.'
    }
    $venvPython = Join-Path $Target '.venv\Scripts\python.exe'
    if (-not (Test-Path $venvPython)) { Fail 'uv sync did not produce .venv\Scripts\python.exe' }
    Write-Ok "interpreter: $((& $venvPython -V) -join '')"

    # ----------------------------------------------------------------------
    # 3a. Bring a config kept from an older install up to date
    # ----------------------------------------------------------------------
    # Settings this version has get added at their documented value, ones it
    # no longer has get dropped, and anything already set is left alone. Pages
    # this app shipped in your profiles are updated, or removed if they have
    # moved to default.toml; yours are not touched. A first install has nothing
    # to migrate and says so.
    Write-Step 'Checking your configuration against this version'
    & $venvPython -m glasslinkxp.main migrate-config -c (Join-Path $Target 'config.toml')
    if ($LASTEXITCODE -ne 0) {
        Write-Warn2 'the configuration could not be brought up to date -- see above.'
        Write-Warn2 "your previous file is untouched at $(Join-Path $Target 'config.toml')"
    }

    # ----------------------------------------------------------------------
    # 4. Language data for Tesseract
    # ----------------------------------------------------------------------
    Write-Step 'Fetching the OCR language data (eng.traineddata)'
    # Pinned to a tag, not a branch: every OCR measurement this app ships with
    # was taken against this exact file. tessdata_fast at 4.1.0 is what
    # Debian/Ubuntu ship as tesseract-ocr-eng.
    $TessdataUrl    = 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/eng.traineddata'
    $TessdataSha256 = '7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2'
    $tessdataDir  = Join-Path $Target 'tessdata'
    $tessdataFile = Join-Path $tessdataDir 'eng.traineddata'
    New-Item -ItemType Directory -Force -Path $tessdataDir | Out-Null

    $needFetch = $true
    if (Test-Path $tessdataFile) {
        $have = (Get-FileHash -Path $tessdataFile -Algorithm SHA256).Hash.ToLower()
        if ($have -eq $TessdataSha256) { $needFetch = $false }
    }
    if ($needFetch) {
        Invoke-WebRequest -UseBasicParsing -Uri $TessdataUrl -OutFile $tessdataFile
        $got = (Get-FileHash -Path $tessdataFile -Algorithm SHA256).Hash.ToLower()
        if ($got -ne $TessdataSha256) {
            Remove-Item $tessdataFile -Force -ErrorAction SilentlyContinue
            Fail "eng.traineddata did not match its recorded digest (expected $TessdataSha256, got $got)."
        }
    }
    Write-Ok "tessdata: $tessdataDir"
    [Environment]::SetEnvironmentVariable('TESSDATA_PREFIX', $tessdataDir, 'User')
    $env:TESSDATA_PREFIX = $tessdataDir
    # Broadcast the change so processes launched from the current Explorer
    # session (the desktop shortcut, right after this installer finishes)
    # see it without a sign-out -- Explorer otherwise keeps its own cached
    # copy of the environment until one of these arrives.
    try {
        Add-Type -Namespace GlassLinkXP -Name Env -MemberDefinition @'
[DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Auto)]
public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint Msg, UIntPtr wParam,
    string lParam, uint fuFlags, uint uTimeout, out UIntPtr lpdwResult);
'@
        [UIntPtr]$result = [UIntPtr]::Zero
        [GlassLinkXP.Env]::SendMessageTimeout([IntPtr]0xffff, 0x1A, [UIntPtr]::Zero, 'Environment', 2, 5000, [ref]$result) | Out-Null
    } catch {
        Write-Warn2 'could not notify running programs of the new environment variable.'
        Write-Warn2 'Sign out and back in if OCR reports a missing tessdata path.'
    }
    Write-Ok 'set TESSDATA_PREFIX for your account'

    # The GUI is Tk, part of the standard library but a separate build-time
    # component; uv's managed CPython ships it, but check anyway.
    & $venvPython -c "import tkinter" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Warn2 'this Python has no Tk support -- the window will not open. The command'
        Write-Warn2 'line still works: glasslinkxp.cmd --help'
    }
}
finally { Pop-Location }

# --------------------------------------------------------------------------
# 5. Desktop shortcut
# --------------------------------------------------------------------------
Write-Step 'Adding a desktop shortcut'
$desktop = [Environment]::GetFolderPath('Desktop')
$shortcutPath = Join-Path $desktop 'GlassLinkXP.lnk'
$wsh = New-Object -ComObject WScript.Shell
$shortcut = $wsh.CreateShortcut($shortcutPath)
$shortcut.TargetPath = Join-Path $Target 'glasslinkxp-gui.cmd'
$shortcut.WorkingDirectory = $Target
$shortcut.Description = 'GlassLinkXP -- live G1000 softkey labels on a Stream Deck'
# The window's own icon, so the desktop matches the window and the tray
# rather than showing the .cmd launcher's.
$iconPath = Join-Path $Target 'glasslinkxp\gui\glasslinkxp.ico'
if (Test-Path $iconPath) { $shortcut.IconLocation = "$iconPath,0" }
$shortcut.Save()
Write-Ok "shortcut: $shortcutPath"

# --------------------------------------------------------------------------
# 6. The X-Plane side (optional here -- the window can also do this)
# --------------------------------------------------------------------------
$pluginScript = Join-Path $Target 'scripts\install-xplane-plugin.ps1'
if (-not $SkipXPlanePlugin) {
    Write-Host "`nGlassLinkXP also needs a small plugin installed into X-Plane, so it has" -ForegroundColor Cyan
    Write-Host "somewhere to publish the labels to. If X-Plane has no XPPython3 yet -- the" -ForegroundColor Cyan
    Write-Host "add-on that runs Python plugins at all -- that is downloaded and installed" -ForegroundColor Cyan
    Write-Host "first; it brings its own Python and touches nothing else on your PC." -ForegroundColor Cyan
    $answer = Read-Host 'Install it now? [Y/n]'
    if ($answer -notmatch '^[Nn]') {
        # A separate powershell.exe, not `&`: install-xplane-plugin.ps1 calls
        # `exit` on failure, which would otherwise end this installer too.
        # -Yes: it asks about XPPython3 itself when run on its own, and the
        # question above is that same question -- asking it twice in one
        # install is how a yes starts looking like a trick.
        powershell -NoProfile -ExecutionPolicy Bypass -File $pluginScript -Yes
        if ($LASTEXITCODE -ne 0) {
            Write-Warn2 "the X-Plane side did not complete."
            Write-Warn2 "run it again later: $pluginScript"
        }
    } else {
        Write-Warn2 "run this before flying: $pluginScript"
    }
}

Write-Host @"

============================================================
 Done. GlassLinkXP is installed at:
   $Target

 Open it from the "GlassLinkXP" shortcut on your desktop.
 It starts reading by itself once X-Plane has a G1000 aircraft loaded.
============================================================
"@ -ForegroundColor Green
