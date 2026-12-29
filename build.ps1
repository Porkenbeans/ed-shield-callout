$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    if (-not (Test-Path -LiteralPath 'ship-monitor.ico')) {
        & '.\.venv\Scripts\python.exe' 'tools\create_icon.py'
        if ($LASTEXITCODE -ne 0) { throw 'Icon generation failed. Install requirements-dev.txt to build.' }
    }
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    if (-not (Test-Path -LiteralPath $compiler)) {
        $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
    }
    & $compiler /nologo /target:winexe /optimize+ /platform:anycpu /win32icon:ship-monitor.ico /out:ED-Shield-Callout.exe launcher\EDShieldCalloutLauncher.cs
    if ($LASTEXITCODE -ne 0) { throw 'Launcher build failed.' }
    Copy-Item -LiteralPath 'ED-Shield-Callout.exe' -Destination 'ED-Ship-Monitor.exe'
    Write-Host 'Built ED-Shield-Callout.exe and its prototype-compatible launcher alias.'
} finally {
    Pop-Location
}
