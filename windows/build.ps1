param([string]$Output = "dist", [string]$Python = "python")
$ErrorActionPreference = "Stop"
Push-Location (Join-Path $PSScriptRoot "..")
try {
    $Output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
    $work = Join-Path $Output "build"
    $app = Join-Path $Output "AIQuota"
    if (Test-Path $app) { throw "Choose a fresh output directory to avoid bundling user data." }
    New-Item -ItemType Directory -Force -Path $work | Out-Null
    $icon = (Resolve-Path "assets/quota.ico").Path
    $common = @("-m", "PyInstaller", "--noupx", "--icon", $icon,
                "--workpath", $work, "--specpath", $work, "--log-level", "WARN")
    $images = (Resolve-Path "assets/brands").Path
    & $Python @common --windowed --onedir --name AIQuota --distpath $Output --add-data "$images;assets/brands" --hidden-import zstandard.backend_c app.py
    if ($LASTEXITCODE) { throw "AIQuota build failed" }
    & $Python @common --onefile --console --name ClaudeStatus --distpath $app windows/claude_status.py
    if ($LASTEXITCODE) { throw "ClaudeStatus build failed" }
} finally {
    Pop-Location
}
