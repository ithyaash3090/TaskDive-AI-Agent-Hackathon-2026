<#
.SYNOPSIS
Start the TaskDive hybrid tray launcher or manage sign-in for this user.
#>
[CmdletBinding(DefaultParameterSetName = 'Start')]
param(
    [Parameter(ParameterSetName = 'Install')][switch]$Install,
    [Parameter(ParameterSetName = 'Remove')][switch]$Remove
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$launcher = Join-Path $PSScriptRoot 'spotlight_launcher.py'
if ($Remove) {
    & $python -I $launcher --remove
    if ($LASTEXITCODE -ne 0) { throw 'Could not remove sign-in shortcut.' }
    Write-Output 'Sign-in launch disabled. To stop a running instance, choose Quit TaskDive in the tray.'
    return
}

& $python -I (Join-Path $root 'scripts/build_spotlight_host.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not build the TaskDive desktop host.' }
& $python -I $launcher --worker bundled --check
if ($LASTEXITCODE -ne 0) { throw 'Run Setup-Spotlight.cmd to install hybrid mode.' }
if ($Install) {
    & $python -I $launcher --install
    if ($LASTEXITCODE -ne 0) { throw 'Could not install sign-in shortcut.' }
}

Start-Process -FilePath (Join-Path $root '.venv\Scripts\TaskDive.exe') -ArgumentList '-I scripts\spotlight_launcher.py' -WorkingDirectory $root -WindowStyle Hidden
