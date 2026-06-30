<#
.SYNOPSIS
    One-shot setup for the Live Slide Builder app.

.DESCRIPTION
    Installs everything needed to run live_slide_builder.py:
      1. Creates a Python virtual environment (.venv)
      2. Installs the Python dependencies from requirements.txt
      3. Installs Ollama (if missing) and pulls the slide model
      4. Pre-downloads the offline models (Vosk, punctuation, nltk) so the
         first real run is fast

    Safe to re-run: existing pieces are detected and skipped.

.PARAMETER OllamaModel
    Ollama model to pull. Must match OLLAMA_MODEL in slides.py.
    Default: qwen2.5:3b

.PARAMETER SkipOllama
    Don't install Ollama or pull the model (the app then uses the heuristic
    slide builder).

.PARAMETER SkipModelPrefetch
    Don't pre-download the speech/punctuation models (they download on first
    run instead).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup.ps1 -SkipOllama
#>
[CmdletBinding()]
param(
    [string]$OllamaModel = "qwen2.5:3b",
    [switch]$SkipOllama,
    [switch]$SkipModelPrefetch
)

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Write-Step($msg) { Write-Host "`n=== $msg ===" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "  [ok]  $msg" -ForegroundColor Green }
function Write-Note($msg) { Write-Host "  [!]   $msg" -ForegroundColor Yellow }

function Assert-LastExit($what) {
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)." }
}

function Get-OllamaPath {
    $cmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $exe = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
    if (Test-Path $exe) { return $exe }
    return $null
}

Write-Host "=====================================================" -ForegroundColor White
Write-Host "  Live Slide Builder - setup" -ForegroundColor White
Write-Host "=====================================================" -ForegroundColor White

# --------------------------------------------------------------------------- #
# 1. Python
# --------------------------------------------------------------------------- #
Write-Step "Checking for Python 3"
$python = $null
foreach ($cand in @("py", "python")) {
    $cmd = Get-Command $cand -ErrorAction SilentlyContinue
    if ($cmd) {
        try {
            $ver = (& $cand --version)
            if ($ver -match "Python 3") { $python = $cand; break }
        } catch { }
    }
}
if (-not $python) {
    Write-Host "Python 3 was not found." -ForegroundColor Red
    Write-Host "Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH')," -ForegroundColor Red
    Write-Host "then re-run this script." -ForegroundColor Red
    exit 1
}
Write-Ok "Using '$python' ($ver)"

# --------------------------------------------------------------------------- #
# 2. Virtual environment
# --------------------------------------------------------------------------- #
Write-Step "Setting up virtual environment (.venv)"
$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (Test-Path $venvPython) {
    Write-Ok ".venv already exists"
} else {
    & $python -m venv .venv
    Assert-LastExit "Creating .venv"
    if (-not (Test-Path $venvPython)) { throw "Creating .venv did not produce $venvPython" }
    Write-Ok "Created .venv"
}

# --------------------------------------------------------------------------- #
# 3. Python dependencies
# --------------------------------------------------------------------------- #
Write-Step "Installing Python dependencies (this can take a while; torch is large)"
& $venvPython -m pip install --upgrade pip
Assert-LastExit "Upgrading pip"
& $venvPython -m pip install -r requirements.txt
Assert-LastExit "Installing requirements.txt"
Write-Ok "Python dependencies installed"

# --------------------------------------------------------------------------- #
# 4. Ollama (slide-building model)
# --------------------------------------------------------------------------- #
if ($SkipOllama) {
    Write-Step "Ollama"
    Write-Note "Skipped (-SkipOllama). The app will use the heuristic slide builder."
} else {
    Write-Step "Installing Ollama"
    $ollama = Get-OllamaPath
    if ($ollama) {
        Write-Ok "Ollama already installed ($ollama)"
    } else {
        Write-Host "  Running the official Ollama installer (irm https://ollama.com/install.ps1 | iex)..."
        try {
            Invoke-RestMethod https://ollama.com/install.ps1 | Invoke-Expression
            Start-Sleep -Seconds 2
            $ollama = Get-OllamaPath
        } catch {
            Write-Note "Ollama install failed: $($_.Exception.Message)"
        }
    }

    if ($ollama) {
        Write-Step "Pulling Ollama model '$OllamaModel'"
        & $ollama pull $OllamaModel
        if ($LASTEXITCODE -ne 0) {
            Write-Host "  Ollama server may not be running yet; starting it and retrying..."
            Start-Process -FilePath $ollama -ArgumentList "serve" -WindowStyle Hidden
            Start-Sleep -Seconds 4
            & $ollama pull $OllamaModel
        }
        if ($LASTEXITCODE -eq 0) {
            Write-Ok "Model '$OllamaModel' ready"
        } else {
            Write-Note "Could not pull '$OllamaModel'. Once Ollama is running, run: ollama pull $OllamaModel"
        }
    } else {
        Write-Note "Ollama is not available; the app will use the heuristic slide builder until it is installed."
    }
}

# --------------------------------------------------------------------------- #
# 5. Pre-download offline models
# --------------------------------------------------------------------------- #
if ($SkipModelPrefetch) {
    Write-Step "Pre-downloading offline models"
    Write-Note "Skipped (-SkipModelPrefetch). They will download on first run."
} else {
    Write-Step "Pre-downloading offline models (Vosk EN+DE, punctuation, nltk)"
    Write-Host "  First time this fetches a couple of GB (much more if VOSK_QUALITY=quality)..."
    $prefetch = 'import live_slide_builder as lt, nltk; ' +
                'print("  - vosk speech models (EN+DE, quality=" + lt.VOSK_QUALITY + ")"); lt.ensure_all_vosk_models(); ' +
                'print("  - nltk punkt"); lt.ensure_nltk_data(nltk); ' +
                'print("  - punctuation model"); lt.load_punctuation_model(); ' +
                'print("  done")'
    & $venvPython -c $prefetch
    if ($LASTEXITCODE -eq 0) {
        Write-Ok "Offline models ready"
    } else {
        Write-Note "Model pre-download did not fully complete; the app will finish it on first run."
    }
}

# --------------------------------------------------------------------------- #
# Done
# --------------------------------------------------------------------------- #
Write-Step "Setup complete"
Write-Host ""
Write-Host "Run the app with:" -ForegroundColor White
Write-Host "    .\.venv\Scripts\python.exe live_slide_builder.py" -ForegroundColor Green
Write-Host ""
Write-Host "Then press SPACE to start, say `"go to the next slide`" to split parts," -ForegroundColor White
Write-Host "and press ESC to stop. Slides appear in a separate window." -ForegroundColor White
