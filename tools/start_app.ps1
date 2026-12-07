param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$config = @{ port = 7871 }
$configPath = Join-Path $root 'app\config.json'
if (Test-Path -LiteralPath $configPath) { $config = Get-Content -Raw -LiteralPath $configPath | ConvertFrom-Json }
$port = if ($config.port) { $config.port } else { 7871 }
$url = "http://127.0.0.1:$port"
$running = $false
try {
    $status = Invoke-RestMethod -Uri "$url/api/status" -TimeoutSec 2
    if ($status.app -ne 'ai-storys') { throw "Port $port is used by another application" }
    $running = $true
} catch {
    if ($_.Exception.Message -like '*used by another*') { throw }
}
if (-not $running) {
    $python = Join-Path $root 'Irodori-TTS\.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) { throw "Missing runtime: $python" }
    if (-not (Test-Path -LiteralPath (Join-Path $root 'app\web\dist\index.html'))) {
        Push-Location (Join-Path $root 'app\web')
        try {
            & npm.cmd install --no-fund --no-audit
            if ($LASTEXITCODE) { throw 'npm install failed' }
            & npm.cmd run build
            if ($LASTEXITCODE) { throw 'Player build failed' }
        } finally { Pop-Location }
    }
    $env:PYTHONUTF8 = '1'
    $env:PYTHONIOENCODING = 'utf-8'
    $env:HF_HUB_OFFLINE = '1'
    $env:HF_HUB_DISABLE_XET = '1'
    $main = Join-Path $root 'app\server\main.py'
    Start-Process -FilePath $python -ArgumentList @('-u', ('"' + $main + '"')) -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput (Join-Path $root 'app\server\server.log') -RedirectStandardError (Join-Path $root 'app\server\server-error.log')
    for ($i = 0; $i -lt 60; $i++) {
        try { $status = Invoke-RestMethod -Uri "$url/api/status" -TimeoutSec 2; if ($status.app -eq 'ai-storys') { $running = $true; break } } catch {}
        Start-Sleep -Seconds 1
    }
    if (-not $running) { throw 'Server did not start; see app/server/server-error.log' }
}
Write-Output "AI Stories: $url"
if (-not $NoBrowser) {
    $edge = Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe'
    if (Test-Path -LiteralPath $edge) {
        Start-Process -FilePath $edge -ArgumentList "--app=$url", '--window-size=900,1000'
    } else { Start-Process $url }
}
