$ErrorActionPreference = 'Stop'
$target = Join-Path $PSScriptRoot 'ED-Shield-Callout.exe'
if (-not (Test-Path -LiteralPath $target)) { throw 'Build the Callout launcher first with build.ps1.' }
$desktop = [Environment]::GetFolderPath('Desktop')
$path = Join-Path $desktop 'ED Shield Callout.lnk'
if (Test-Path -LiteralPath $path) {
    $backup = Join-Path $desktop ('ED Shield Callout - previous ' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '.lnk')
    Copy-Item -LiteralPath $path -Destination $backup -ErrorAction Stop
    Write-Host "Preserved previous shortcut at $backup"
}
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($path)
$link.TargetPath = $target
$link.WorkingDirectory = $PSScriptRoot
$link.IconLocation = (Join-Path $PSScriptRoot 'ship-monitor.ico') + ',0'
$link.Description = 'ED Shield Callout 2 - live shield/hull callouts and a standalone 3D ship window.'
$link.Save()
Write-Host "Created $path. Any previous shortcut and app files were preserved."
