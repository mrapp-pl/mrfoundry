# Temporary (#3107): which Visual C++ runtime DLLs do the processes of the bundle load, from where?
param([string]$Out)
$seen = @{}
while ($true) {
  foreach ($p in Get-Process -Name mrf, mrfoundry -ErrorAction SilentlyContinue) {
    try {
      foreach ($m in $p.Modules) {
        if ($m.ModuleName -match '^(msvcp|vcruntime|vcomp|concrt|vccorlib)\d+') {
          $key = "$($p.ProcessName)|$($m.FileName)|$($m.FileVersionInfo.FileVersion)"
          if (-not $seen[$key]) { $seen[$key] = 1; Add-Content -Path $Out -Value $key }
        }
      }
    } catch { }  # the process ended while it was read
  }
  Start-Sleep -Milliseconds 50
}
