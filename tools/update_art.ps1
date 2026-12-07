param([string]$Character = 'all', [switch]$Watch)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$characters = @('claude','deepseek','gemini','gpt','grok')
if ($Character -ne 'all' -and $Character -notin $characters) { throw 'Unknown character' }
function Build-Art([string]$Who) {
    & $python (Join-Path $PSScriptRoot 'character_art.py') $Who
    if ($LASTEXITCODE) { throw 'Art build failed' }
    Write-Output 'Art rebuilt. Refresh the player to load the new atlas.'
}
# Each character.json names the PSD that character is built from.
function Get-Psd([string]$Who) {
    $folder = Join-Path $root "characters\$Who"
    $manifest = Get-Content -LiteralPath (Join-Path $folder 'character.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    Join-Path $folder $manifest.psd
}
Build-Art $Character
if ($Watch) {
    $watched = if ($Character -eq 'all') { $characters } else { @($Character) }
    $stamp = @{}
    while ($true) {
        foreach ($who in $watched) {
            $psd = Get-Psd $who
            if (-not (Test-Path -LiteralPath $psd)) { continue }
            $time = (Get-Item -LiteralPath $psd).LastWriteTimeUtc
            if ($stamp.ContainsKey($psd) -and $stamp[$psd] -ne $time) {
                Start-Sleep -Seconds 3
                try { Build-Art $who } catch { Write-Warning $_ }
            }
            $stamp[$psd] = $time
        }
        Start-Sleep -Seconds 2
    }
}
