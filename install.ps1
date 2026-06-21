# Forge + android-ai installer for Windows
# Run from PowerShell: .\install.ps1
# Safe for work machines: uses Ollama (100% local, no data leaves your machine)

param(
    [string]$ForgePath = "C:\Forge",
    [switch]$SkipOllama
)

$ErrorActionPreference = "Stop"

function Write-Step($msg) { Write-Host "`n>> $msg" -ForegroundColor Cyan }
function Write-OK($msg)   { Write-Host "   OK: $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "   WARN: $msg" -ForegroundColor Yellow }

Write-Host @"

  FORGE + android-ai installer
  All AI runs locally via Ollama. No code leaves your machine.

"@ -ForegroundColor White

# ---------------------------------------------------------------------------
# 1. Python
# ---------------------------------------------------------------------------
Write-Step "Checking Python..."
try {
    $pyver = python --version 2>&1
    Write-OK $pyver
} catch {
    Write-Host "Python not found. Install from https://python.org/downloads" -ForegroundColor Red
    exit 1
}

# ---------------------------------------------------------------------------
# 2. Python packages
# ---------------------------------------------------------------------------
Write-Step "Installing Python packages..."
python -m pip install openai typer rich --quiet
Write-OK "openai, typer, rich"

# ---------------------------------------------------------------------------
# 3. Forge itself
# ---------------------------------------------------------------------------
Write-Step "Installing Forge CLI..."
if (-not (Test-Path $ForgePath)) {
    Write-Host "Forge not found at $ForgePath" -ForegroundColor Red
    Write-Host "Clone it first: git clone https://github.com/your-repo/forge $ForgePath"
    exit 1
}
Push-Location $ForgePath
python -m pip install -e . --quiet
Pop-Location
Write-OK "forge CLI installed"

# ---------------------------------------------------------------------------
# 4. PATH
# ---------------------------------------------------------------------------
Write-Step "Updating PATH..."
$scriptsPath = python -c "import sys; from pathlib import Path; print(Path(sys.executable).parent / 'Scripts')"
$currentPath = [Environment]::GetEnvironmentVariable("PATH", "User")
$toAdd = @($scriptsPath, "C:\Users\$env:USERNAME\.local\bin")
$added = @()
foreach ($p in $toAdd) {
    if ($currentPath -notlike "*$p*" -and (Test-Path $p)) {
        $currentPath += ";$p"
        $added += $p
    }
}
if ($added) {
    [Environment]::SetEnvironmentVariable("PATH", $currentPath, "User")
    Write-OK "Added: $($added -join ', ')"
} else {
    Write-OK "PATH already configured"
}

# ---------------------------------------------------------------------------
# 5. OLLAMA_API_BASE env var
# ---------------------------------------------------------------------------
Write-Step "Configuring Ollama..."
[Environment]::SetEnvironmentVariable("OLLAMA_API_BASE", "http://localhost:11434", "User")
Write-OK "OLLAMA_API_BASE set"

if (-not $SkipOllama) {
    $ollamaRunning = $false
    try {
        $resp = Invoke-WebRequest "http://localhost:11434" -UseBasicParsing -TimeoutSec 2 -ErrorAction SilentlyContinue
        $ollamaRunning = $true
    } catch {}

    if ($ollamaRunning) {
        Write-OK "Ollama is running"
        # Pull model if not present
        Write-Step "Checking qwen2.5-coder:7b model..."
        $models = ollama list 2>&1
        if ($models -like "*qwen2.5-coder*") {
            Write-OK "qwen2.5-coder:7b already downloaded"
        } else {
            Write-Host "   Pulling qwen2.5-coder:7b (~4GB)..." -ForegroundColor Yellow
            ollama pull qwen2.5-coder:7b
            Write-OK "Model ready"
        }
    } else {
        Write-Warn "Ollama not running. Start it from: https://ollama.com/download"
        Write-Warn "Then run: ollama pull qwen2.5-coder:7b"
    }
}

# ---------------------------------------------------------------------------
# 6. android-ai launcher script
# ---------------------------------------------------------------------------
Write-Step "Creating android-ai launcher..."
$launcherDir = "C:\Users\$env:USERNAME\bin"
New-Item -ItemType Directory -Force -Path $launcherDir | Out-Null

$launcherContent = @"
@echo off
python "$ForgePath\android-ai.py" %*
"@
$launcherContent | Out-File "$launcherDir\android-ai.bat" -Encoding ASCII

# Add bin dir to PATH
$currentPath = [Environment]::GetEnvironmentVariable("PATH", "User")
if ($currentPath -notlike "*$launcherDir*") {
    [Environment]::SetEnvironmentVariable("PATH", "$currentPath;$launcherDir", "User")
    Write-OK "android-ai added to PATH ($launcherDir)"
} else {
    Write-OK "android-ai launcher at $launcherDir\android-ai.bat"
}

# ---------------------------------------------------------------------------
# 7. Android Studio External Tools config
# ---------------------------------------------------------------------------
Write-Step "Writing Android Studio External Tools config..."
$studioConfig = Join-Path $ForgePath "tools\android_ai\android-studio-tools.xml"

# Find Python path — forward slashes required by IntelliJ XML parser
$pythonPath  = (python -c "import sys; print(sys.executable)").Replace('\','/')
$forgePathFwd = $ForgePath.Replace('\','/')

$xml = @"
<toolSet name="Forge">
  <tool name="Forge: Review File" description="AI code review with reasoning trace (Forge)" showInMainMenu="true" showInEditor="true" showInProject="true" showInSearchPopup="false" disabled="false" useConsole="true" showConsoleOnStdOut="true" showConsoleOnStdErr="true" synchronizeAfterRun="false">
    <exec>
      <option name="COMMAND" value="$pythonPath" />
      <option name="PARAMETERS" value="$forgePathFwd/android-ai.py review `$FilePath`$" />
      <option name="WORKING_DIRECTORY" value="`$ProjectFileDir`$" />
    </exec>
  </tool>
  <tool name="Forge: Explain File" description="AI explanation with reasoning trace (Forge)" showInMainMenu="true" showInEditor="true" showInProject="true" showInSearchPopup="false" disabled="false" useConsole="true" showConsoleOnStdOut="true" showConsoleOnStdErr="true" synchronizeAfterRun="false">
    <exec>
      <option name="COMMAND" value="$pythonPath" />
      <option name="PARAMETERS" value="$forgePathFwd/android-ai.py explain `$FilePath`$" />
      <option name="WORKING_DIRECTORY" value="`$ProjectFileDir`$" />
    </exec>
  </tool>
  <tool name="Forge: Review PR (git diff)" description="AI review of staged changes (Forge)" showInMainMenu="true" showInEditor="true" showInProject="true" showInSearchPopup="false" disabled="false" useConsole="true" showConsoleOnStdOut="true" showConsoleOnStdErr="true" synchronizeAfterRun="false">
    <exec>
      <option name="COMMAND" value="$pythonPath" />
      <option name="PARAMETERS" value="$forgePathFwd/android-ai.py pr" />
      <option name="WORKING_DIRECTORY" value="`$ProjectFileDir`$" />
    </exec>
  </tool>
  <tool name="Forge: History" description="Show recent Forge sessions" showInMainMenu="true" showInEditor="false" showInProject="true" showInSearchPopup="false" disabled="false" useConsole="true" showConsoleOnStdOut="true" showConsoleOnStdErr="true" synchronizeAfterRun="false">
    <exec>
      <option name="COMMAND" value="$pythonPath" />
      <option name="PARAMETERS" value="$forgePathFwd/android-ai.py history" />
      <option name="WORKING_DIRECTORY" value="`$ProjectFileDir`$" />
    </exec>
  </tool>
</toolSet>
"@

$xml | Out-File $studioConfig -Encoding UTF8
Write-OK "Config written to: $studioConfig"

# Copy directly into Android Studio config dir (avoids broken import dialog)
Write-Step "Installing into Android Studio..."
$googleDir = Join-Path $env:APPDATA "Google"
$asDirs = Get-ChildItem $googleDir -Directory -ErrorAction SilentlyContinue |
          Where-Object { $_.Name -like "AndroidStudio[0-9]*" } |
          Sort-Object Name -Descending
if ($asDirs) {
    $latest = $asDirs[0].FullName
    $toolsTarget = Join-Path $latest "tools"
    New-Item -ItemType Directory -Force -Path $toolsTarget | Out-Null
    Copy-Item $studioConfig "$toolsTarget\Forge.xml" -Force
    Write-OK "Installed to: $toolsTarget\Forge.xml"
    Write-Host "   Restart Android Studio — tools appear automatically." -ForegroundColor Yellow
} else {
    Write-Warn "Android Studio config dir not found. Manual install:"
    Write-Warn "  Copy $studioConfig to %APPDATA%\Google\AndroidStudio<version>\tools\Forge.xml"
}

# ---------------------------------------------------------------------------
# Done
# ---------------------------------------------------------------------------
Write-Host @"

  Installation complete! Open a new terminal and try:

    android-ai review path\to\YourFile.kt
    android-ai crash  path\to\logcat.txt
    android-ai pr                            (review git diff)
    android-ai history                       (recent sessions)

  Android Studio integration:
    Settings -> Tools -> External Tools -> Import...
    Select: $studioConfig
    Then right-click any .kt file -> External Tools -> Forge: Review File

"@ -ForegroundColor Green
