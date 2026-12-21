<#
    Build the Book Narrator desktop installer.

        powershell -ExecutionPolicy Bypass -File packaging\windows\build-installer.ps1

    Does two things in order:
      1. flutter build windows --release   (skip with -SkipBuild)
      2. Inno Setup over book-narrator.iss

    Output: packaging\windows\out\BookNarrator-<version>-Setup.exe

    The installer carries the desktop app only. The engine runs from the
    repository - see start-engine.cmd and the notes in book-narrator.iss.
#>
[CmdletBinding()]
param(
    [switch]$SkipBuild,
    [switch]$Run
)

$ErrorActionPreference = 'Stop'

$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$app = Join-Path $repo 'app'
$iss = Join-Path $PSScriptRoot 'book-narrator.iss'
$releaseDir = Join-Path $app 'build\windows\x64\runner\Release'

function Find-Iscc {
    # winget puts Inno Setup under LOCALAPPDATA when installed per-user, which
    # is NOT where most instructions look for it.
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe')
    )
    foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
    $onPath = Get-Command iscc -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    throw "Inno Setup not found. Install it with:  winget install --id JRSoftware.InnoSetup"
}

if (-not $SkipBuild) {
    Write-Host '==> flutter build windows --release' -ForegroundColor Cyan
    Push-Location $app
    try {
        & flutter build windows --release
        if ($LASTEXITCODE -ne 0) { throw "flutter build failed with exit code $LASTEXITCODE" }
    }
    finally { Pop-Location }
}

if (-not (Test-Path (Join-Path $releaseDir 'book_narrator.exe'))) {
    throw "No build at $releaseDir. Run without -SkipBuild."
}

$iscc = Find-Iscc
Write-Host "==> $iscc" -ForegroundColor Cyan
& $iscc $iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed with exit code $LASTEXITCODE" }

$setup = Get-ChildItem (Join-Path $PSScriptRoot 'out') -Filter '*Setup.exe' |
         Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $setup) { throw 'Inno Setup reported success but produced no Setup.exe' }

$mb = [math]::Round($setup.Length / 1MB, 1)
Write-Host ''
Write-Host "Installer: $($setup.FullName)  ($mb MB)" -ForegroundColor Green
Write-Host 'Run it to install. Then start the engine with start-engine.cmd.'

if ($Run) { Start-Process $setup.FullName }
