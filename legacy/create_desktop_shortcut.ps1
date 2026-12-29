# ED Shield Callout - Copyright (C) 2026 Porkenbeans
# SPDX-License-Identifier: GPL-3.0-or-later (additional terms: see NOTICE)
# Creates the shield icon (if missing) and a desktop shortcut "ED Shield Callout".
# The shortcut starts ED-Shield-Callout.exe (no console window) when present;
# otherwise it falls back to pythonw.exe running ed_shield_callout.py.
$ErrorActionPreference = 'Stop'
$proj = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe  = Join-Path $proj 'ED-Shield-Callout.exe'
$py   = Join-Path $proj 'ed_shield_callout.py'
$ico  = Join-Path $proj 'ed_shield_callout.ico'
$desktop = [Environment]::GetFolderPath('Desktop')

if (-not (Test-Path $py)) { throw "ed_shield_callout.py not found: $py" }

function Find-Pythonw {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\pythonw.exe'),
        (Join-Path $env:ProgramFiles 'Python312\pythonw.exe')
    )
    foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
    $where = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($where) { return $where.Source }
    return $null
}

if (-not (Test-Path $ico)) {
    Add-Type -AssemblyName System.Drawing
    $size = 256
    $bmp = New-Object System.Drawing.Bitmap($size, $size)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.Clear([System.Drawing.Color]::Transparent)

    # Shield outline path: flat top, straight upper sides, curved taper to the tip
    $p = New-Object System.Drawing.Drawing2D.GraphicsPath
    $p.AddLine(46, 34, 210, 34)
    $p.AddLine(210, 34, 210, 128)
    $p.AddBezier(210, 128, 210, 178, 164, 210, 128, 232)
    $p.AddBezier(128, 232, 92, 210, 46, 178, 46, 128)
    $p.CloseFigure()

    $rect = New-Object System.Drawing.RectangleF(0, 0, $size, $size)
    $grad = New-Object System.Drawing.Drawing2D.LinearGradientBrush(
        $rect,
        [System.Drawing.Color]::FromArgb(255, 10, 34, 68),
        [System.Drawing.Color]::FromArgb(255, 18, 104, 168),
        [System.Drawing.Drawing2D.LinearGradientMode]::Vertical)
    $g.FillPath($grad, $p)

    $outline = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(255, 80, 210, 255), 10)
    $outline.LineJoin = [System.Drawing.Drawing2D.LineJoin]::Round
    $g.DrawPath($outline, $p)

    # Subtle inner shine line
    $shine = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(90, 180, 235, 255), 4)
    $p2 = New-Object System.Drawing.Drawing2D.GraphicsPath
    $p2.AddLine(66, 56, 190, 56)
    $g.DrawPath($shine, $p2)

    # "ED" lettering
    $font = New-Object System.Drawing.Font('Segoe UI', 64, [System.Drawing.FontStyle]::Bold,
                                             [System.Drawing.GraphicsUnit]::Pixel)
    $fmt = New-Object System.Drawing.StringFormat
    $fmt.Alignment = [System.Drawing.StringAlignment]::Center
    $fmt.LineAlignment = [System.Drawing.StringAlignment]::Center
    $textRect = New-Object System.Drawing.RectangleF(0, 74, $size, 90)
    $shadow = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(150, 0, 0, 0))
    $g.DrawString('ED', $font, $shadow, (New-Object System.Drawing.RectangleF(2, 76, $size, 90)), $fmt)
    $white = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 240, 250, 255))
    $g.DrawString('ED', $font, $white, $textRect, $fmt)

    $pngStream = New-Object System.IO.MemoryStream
    $bmp.Save($pngStream, [System.Drawing.Imaging.ImageFormat]::Png)
    $png = $pngStream.ToArray()
    $g.Dispose(); $bmp.Dispose(); $pngStream.Dispose()

    # Wrap the 256x256 PNG in an ICO container (width/height 0 means 256)
    $ms = New-Object System.IO.MemoryStream
    $bw = New-Object System.IO.BinaryWriter($ms)
    $bw.Write([UInt16]0); $bw.Write([UInt16]1); $bw.Write([UInt16]1)   # ICONDIR
    $bw.Write([Byte]0); $bw.Write([Byte]0); $bw.Write([Byte]0); $bw.Write([Byte]0)
    $bw.Write([UInt16]1); $bw.Write([UInt16]32)                        # planes, bpp
    $bw.Write([UInt32]$png.Length); $bw.Write([UInt32]22)             # size, offset
    $bw.Write($png)
    $bw.Flush()
    [System.IO.File]::WriteAllBytes($ico, $ms.ToArray())
    $bw.Dispose(); $ms.Dispose()
    Write-Output "Icon created: $ico"
} else {
    Write-Output "Icon already exists: $ico"
}

$lnkPath = Join-Path $desktop 'ED Shield Callout.lnk'
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($lnkPath)
if (Test-Path $exe) {
    $sc.TargetPath = $exe
    $sc.Arguments = ''
} else {
    $pythonw = Find-Pythonw
    if (-not $pythonw) { throw 'pythonw.exe was not found. Install Python 3.12 or build ED-Shield-Callout.exe.' }
    $sc.TargetPath = $pythonw
    $sc.Arguments = '"' + $py + '"'
}
$sc.WorkingDirectory = $proj
$sc.IconLocation = "$ico,0"
$sc.Description = 'Elite Dangerous shield callouts - live voice warnings and recovery'
$sc.WindowStyle = 1
$sc.Save()

if (-not (Test-Path $lnkPath)) { throw "Shortcut was not created: $lnkPath" }
$check = $ws.CreateShortcut($lnkPath)
Write-Output "Shortcut created: $lnkPath"
Write-Output ("  target: " + $check.TargetPath)
Write-Output ("  workdir: " + $check.WorkingDirectory)
Write-Output ("  icon: " + $check.IconLocation)
