param(
    [string]$Python = "python",
    [string]$Venv = ".venv",
    [switch]$SkipModels,
    [switch]$WithInsightFace
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location $Root
try {
    if (-not (Test-Path $Venv)) {
        & $Python -m venv $Venv
    }
    $VenvPython = Join-Path $Root "$Venv\Scripts\python.exe"

    & $VenvPython -m pip install --upgrade pip
    $Extras = ".[gui,dev]"
    if ($WithInsightFace) {
        $Extras = ".[gui,dev,insightface]"
    }
    & $VenvPython -m pip install -e $Extras
    if ($LASTEXITCODE -ne 0) {
        throw "Dependency installation failed"
    }

    if (-not $SkipModels) {
        $Models = Join-Path $env:LOCALAPPDATA "Vigil\models"
        & $VenvPython scripts\fetch_models.py --dest $Models
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "Model download failed. Vigil will start in motion-only mode."
        }
        if ($WithInsightFace) {
            & $VenvPython scripts\fetch_insightface.py --dest $Models --pack buffalo_s
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "InsightFace model download failed. Select the dlib backend or fetch the pack manually."
            }
        }
    }

    Write-Host ""
    Write-Host "Environment ready in $Root\$Venv"
    Write-Host "Start Vigil with: $VenvPython -m vigil.app"
    Write-Host "Run the tests with: $VenvPython -m pytest -q"
}
finally {
    Pop-Location
}
