param(
    [string]$Python = "python",
    [string]$DistPath = "dist",
    [string]$WorkPath = "build",
    [switch]$Clean,
    [switch]$BundleCudaRuntime
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$CudaDlls = @("cudnn64_9.dll", "cudart64_12.dll", "cublasLt64_12.dll")

function Assert-NvidiaSigned([string]$Path) {
    $sig = Get-AuthenticodeSignature -LiteralPath $Path
    $subject = if ($sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { "" }
    if ($sig.Status -ne "Valid" -or $subject -notmatch "NVIDIA") {
        throw "Refusing CUDA DLL without a valid NVIDIA signature: $Path (status=$($sig.Status), signer=$subject)"
    }
}

$SourceDirs = @()
if ($env:CUDA_PATH) { $SourceDirs += (Join-Path $env:CUDA_PATH "bin") }
if ($env:CUDA_HOME) { $SourceDirs += (Join-Path $env:CUDA_HOME "bin") }
if ($env:CONDA_PREFIX) { $SourceDirs += (Join-Path $env:CONDA_PREFIX "Library\bin") }

& (Join-Path $PSScriptRoot "build_cpu.ps1") `
    -Python $Python -DistPath $DistPath -WorkPath $WorkPath -Clean:$Clean

$Target = Join-Path $Root "$DistPath\Vigil\_internal"
if (-not $BundleCudaRuntime) {
    Write-Host "CUDA: NVIDIA runtime DLLs are not bundled by default (verify redistribution terms; pass -BundleCudaRuntime to copy signed DLLs from this machine)."
    Write-Host "CUDA build ready at $Target (detects a user-installed CUDA/cuDNN runtime on PATH)."
    exit 0
}
foreach ($Dll in $CudaDlls) {
    $InBundle = Join-Path $Target $Dll
    if (Test-Path $InBundle) {
        Assert-NvidiaSigned $InBundle
        Write-Host "CUDA: $Dll already bundled and verified"
        continue
    }
    $Copied = $false
    foreach ($Dir in $SourceDirs) {
        $Candidate = Join-Path $Dir $Dll
        if (Test-Path $Candidate) {
            Assert-NvidiaSigned $Candidate
            Copy-Item $Candidate $Target -Force
            Write-Host "CUDA: copied $Dll from $Dir"
            $Copied = $true
            break
        }
    }
    if (-not $Copied) {
        Write-Warning "CUDA: $Dll not found; the bundle will fall back to CPU"
    }
}

$Manifest = Join-Path (Split-Path -Parent $Target) "cuda-dlls.sha256"
$Lines = @()
foreach ($Dll in $CudaDlls) {
    $Bundled = Join-Path $Target $Dll
    if (Test-Path $Bundled) {
        $Digest = (Get-FileHash -Algorithm SHA256 -Path $Bundled).Hash.ToLowerInvariant()
        $Lines += "$Digest  $Dll"
    }
}
if ($Lines.Count -gt 0) {
    Set-Content -Path $Manifest -Value $Lines -Encoding ascii
    Write-Host "CUDA: recorded hashes in $Manifest"
}

Write-Host "CUDA build ready at $Target"
Write-Host "Set inference.device = `"cuda:0`" in config.toml to require GPU inference."
