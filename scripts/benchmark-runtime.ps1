param([ValidateRange(5,300)][int]$Seconds = 10)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$runtime = Get-Content -Raw (Join-Path $root 'backend/data/launcher/runtime.json') | ConvertFrom-Json
$roots = @($runtime.roles.PSObject.Properties | ForEach-Object { [int]$_.Value.pid })
if ($roots.Count -ne 6) { throw 'Six managed roles are required' }
function Get-ManagedSamples {
    $rows = @(Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId,Name)
    $ids = [System.Collections.Generic.HashSet[int]]::new()
    foreach ($id in $roots) { [void]$ids.Add($id) }
    do {
        $changed = $false
        foreach ($row in $rows) {
            if ($ids.Contains([int]$row.ParentProcessId) -and $row.Name -ne 'terminal64.exe') {
                if ($ids.Add([int]$row.ProcessId)) { $changed = $true }
            }
        }
    } while ($changed)
    $samples = @{}
    foreach ($p in @(Get-Process -Id @($ids) -ErrorAction SilentlyContinue)) {
        $samples[$p.Id] = @{Cpu=[double]$p.CPU; Memory=[long]$p.WorkingSet64; Started=$p.StartTime.Ticks}
    }
    return $samples
}
$before = Get-ManagedSamples
$watch = [Diagnostics.Stopwatch]::StartNew()
Start-Sleep -Seconds $Seconds
$after = Get-ManagedSamples
$watch.Stop()
$cpu = 0.0
$memory = 0L
foreach ($id in $after.Keys) {
    $memory += $after[$id].Memory
    if ($before.ContainsKey($id) -and $before[$id].Started -eq $after[$id].Started) {
        $cpu += [Math]::Max(0.0, $after[$id].Cpu - $before[$id].Cpu)
    }
}
[pscustomobject]@{seconds=[Math]::Round($watch.Elapsed.TotalSeconds,2);processes=$after.Count;
    cpu_seconds=[Math]::Round($cpu,3);average_cores=[Math]::Round($cpu/$watch.Elapsed.TotalSeconds,3);
    working_set_mib=[Math]::Round($memory/1MB,1);scope='Managed API, web and workers with child processes'} |
    ConvertTo-Json
