param(
    [string]$Python = "python",
    [string]$Venv = ".venv",
    [switch]$SkipModels,
    [switch]$WithInsightFace,
    [switch]$AcceptInsightFaceLicense,
    [ValidateSet("buffalo_s", "buffalo_sc", "buffalo_l")]
    [string]$InsightFacePack = "buffalo_s"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Push-Location $Root
try {
    if ($WithInsightFace -and -not $AcceptInsightFaceLicense) {
        Write-Host ""
        Write-Host "InsightFace pretrained model weights are for non-commercial research use only."
        Write-Host "They are not covered by Vigil's MIT license. See docs/insightface.md."
        $answer = Read-Host "Type YES to accept and continue, or press Enter to cancel"
        if ($answer -ne "YES") {
            throw "InsightFace model license was not accepted. Re-run with -AcceptInsightFaceLicense after reviewing the terms."
        }
    }
    $PythonVersionOk = $false
    try {
        $PythonVersion = & $Python -c "import sys; print('%d.%d' % sys.version_info[:2])"
        if ($LASTEXITCODE -eq 0) {
            $parts = $PythonVersion.Trim().Split(".")
            $PythonVersionOk = ([int]$parts[0] -gt 3) -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 12)
        }
    } catch {
        $PythonVersionOk = $false
    }
    if (-not $PythonVersionOk) {
        throw "Vigil requires Python 3.12, 3.13, or 3.14. Install a supported Python and pass -Python <path>."
    }
    if (-not (Test-Path $Venv)) {
        & $Python -m venv $Venv
    }
    $VenvPython = Join-Path $Root "$Venv\Scripts\python.exe"

    & $VenvPython -m pip install --upgrade pip
    $Extras = ".[gui,dev,record,onnx,mqtt]"
    if ($WithInsightFace) {
        $Extras = ".[gui,dev,record,onnx,mqtt,insightface]"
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
            & $VenvPython scripts\fetch_insightface.py --dest $Models `
                --pack $InsightFacePack --accept-license
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "InsightFace model download failed. Select the dlib backend or fetch the pack manually."
            }
        }
    }

    Write-Host ""
    Write-Host "Environment ready in $Root\$Venv"
    Write-Host "Start Vigil with: $VenvPython -m vigil.app"
    Write-Host "Run the tests with: $VenvPython -m pytest -q"
    if ($WithInsightFace) {
        Write-Host ""
        Write-Host "Enable InsightFace in Settings or config.toml:"
        Write-Host "  [face]"
        Write-Host '  detector = "insightface"'
        Write-Host ('  insightface_model = "{0}"' -f $InsightFacePack)
    }
}
finally {
    Pop-Location
}
