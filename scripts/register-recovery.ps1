# Optional signed-in-user task. Separate from the existing backup task.
param([string]$Destination, [string]$KeyFile, [switch]$Preview)
$ErrorActionPreference = 'Stop'
$name = 'RAG-Backup-Health'
$root = Split-Path -Parent $PSScriptRoot
$watch = Join-Path $PSScriptRoot 'watch-backup.ps1'
$arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -File "' + $watch + '"'
if ($Destination -or $KeyFile) {
    if (!$Destination -or !$KeyFile) { throw 'Specify both destination and key' }
    $drive = (Get-Item -LiteralPath $Destination -ErrorAction Stop).FullName
    $key = (Get-Item -LiteralPath $KeyFile -ErrorAction Stop).FullName
    if (!(Test-Path -LiteralPath $drive -PathType Container) -or !(Test-Path -LiteralPath $key -PathType Leaf)) {
        throw 'Supply a directory and a private key file'
    }
    if ([IO.Path]::GetPathRoot($drive) -eq [IO.Path]::GetPathRoot($key)) { throw 'Keep the key on another drive' }
    if ($drive -eq [IO.Path]::GetPathRoot($drive)) { throw 'Select a dedicated directory on the drive' }
    $arguments += ' -Destination "' + $drive.TrimEnd('\') + '" -KeyFile "' + $key + '"'
}
if ($Preview) { Write-Output $arguments; return }
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { throw 'Task already exists' }
if (!(Test-Path -LiteralPath (Join-Path $root 'venv_audit\Scripts\python.exe'))) { throw 'Backup environment missing' }
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At '12:30'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings
