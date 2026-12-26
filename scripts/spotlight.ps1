<#
.SYNOPSIS
Start TaskDive in the Windows tray, optionally at each sign-in.
#>
[CmdletBinding(DefaultParameterSetName = 'Start')]
param(
    [Parameter(ParameterSetName = 'Install')][switch]$Install,
    [Parameter(ParameterSetName = 'Remove')][switch]$Remove
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\pythonw.exe'
$arguments = '-m taskdive.hud --background'
$startup = [Environment]::GetFolderPath('Startup')
$path = Join-Path $startup 'TaskDive Spotlight.lnk'

if ($Install -or $Remove) {
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($path)
    if ((Test-Path -LiteralPath $path) -and
        ($shortcut.TargetPath -ne $python -or $shortcut.Arguments -ne $arguments)) {
        throw "A different shortcut already exists at $path. Check it before continuing."
    }
}

if ($Remove) {
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path
    }
    Write-Output 'Sign-in launch disabled. To stop a running instance, choose Quit TaskDive in the tray.'
    return
}

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Missing .venv\Scripts\pythonw.exe. Follow SETUP.md to create the environment.'
}
if ($Install) {
    $shortcut.TargetPath = $python
    $shortcut.Arguments = $arguments
    $shortcut.WorkingDirectory = $root
    $shortcut.Description = 'Open TaskDive Spotlight with Ctrl+Space'
    $shortcut.Save()
    Write-Output "Sign-in shortcut saved at $path"
}

Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden
