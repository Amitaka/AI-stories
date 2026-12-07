$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent))
$main = Join-Path $root 'app\server\main.py'
$worker = Join-Path $root 'app\server\tts_worker.py'
# Matched by this project's script path: the interpreter may live in another uv cache.
$processes = @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -eq 'python.exe' -and $_.CommandLine -and
    ($_.CommandLine.IndexOf($main, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
     $_.CommandLine.IndexOf($worker, [StringComparison]::OrdinalIgnoreCase) -ge 0)
})
# Their children too (Claude CLI runs): a force-kill skips the server's own cleanup, and an
# orphaned run would keep writing the story alongside the next server's run.
$all = @(Get-CimInstance Win32_Process)
$tree = [Collections.Generic.List[int]]::new()
$queue = [Collections.Generic.Queue[int]]::new()
foreach ($process in $processes) { $queue.Enqueue([int]$process.ProcessId) }
while ($queue.Count) {
    $id = $queue.Dequeue()
    if ($tree.Contains($id)) { continue }
    $tree.Add($id)
    foreach ($child in $all) { if ($child.ParentProcessId -eq $id) { $queue.Enqueue([int]$child.ProcessId) } }
}
foreach ($id in $tree) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
$characters = [IO.Path]::GetFullPath((Join-Path $root 'characters'))
if (-not $characters.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid character directory' }
Get-ChildItem -LiteralPath $characters -Recurse -File | Where-Object { $_.Name -like '*.tmp.wav' -or $_.Name -like '*.tmp.ogg' } | ForEach-Object {
    $path = [IO.Path]::GetFullPath($_.FullName)
    if ($path.StartsWith($characters + '\', [StringComparison]::OrdinalIgnoreCase)) { Remove-Item -LiteralPath $path -Force }
}
Write-Output 'AI Stories stopped.'
