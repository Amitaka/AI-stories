# Everything a new icon.png needs, in one run: the icons (make_icon.py), "AI 說故事.exe" at the
# project root (Launcher.cs, with the C# compiler that ships with Windows), and the player build
# that carries the favicon.
$ErrorActionPreference = 'Stop'
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$python = Join-Path $root 'Irodori-TTS\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw "Missing runtime: $python" }
& $python (Join-Path $PSScriptRoot 'make_icon.py')
if ($LASTEXITCODE) { throw 'Icon conversion failed' }
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $csc)) { throw "Missing C# compiler: $csc" }
$name = 'AI ' + [char]0x8AAA + [char]0x6545 + [char]0x4E8B + '.exe'
$out = Join-Path $root $name
& $csc /nologo /target:winexe /optimize+ /codepage:65001 /reference:System.Windows.Forms.dll `
    "/win32icon:$(Join-Path $PSScriptRoot 'app.ico')" "/out:$out" (Join-Path $PSScriptRoot 'Launcher.cs')
if ($LASTEXITCODE) { throw 'Launcher build failed' }
Write-Output "Built $out"
Push-Location (Join-Path $root 'app\web')
try {
    & npm.cmd run build
    if ($LASTEXITCODE) { throw 'Player build failed' }
} finally { Pop-Location }
